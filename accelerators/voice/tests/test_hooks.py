"""What azd runs around a deployment. tests/test_agent_definition.py covers what the first of the hooks writes."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
from collections.abc import Iterator
from contextlib import suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from types import SimpleNamespace
from urllib.error import HTTPError

import pytest
import yaml
from conftest import ROOT
from running import running

sys.path[:0] = [str(ROOT / "scripts" / "hooks")]

import _common  # noqa: E402
import postdeploy  # noqa: E402
import predeploy  # noqa: E402
import predown  # noqa: E402
import voice_agent  # noqa: E402

DEPLOYED = {"API_URL": "https://api.example", "API_CONTAINER_APP_NAME": "ca-api", "AZURE_RESOURCE_GROUP": "rg-dev",
            "AZURE_SUBSCRIPTION_ID": "sub", "AZURE_TENANT_ID": "tenant"}


def test_azd_never_reads_a_definition_that_is_not_written_yet():
    project = yaml.safe_load((ROOT / "azure.yaml").read_text(encoding="utf-8"))
    assert ROOT / project["services"]["voice-agent"]["$ref"] == voice_agent.TARGET
    hooks = {name: ROOT / hook["run"] for name, hook in project["hooks"].items()}
    assert all(script.is_file() for script in hooks.values())
    # azd reads the definition before it runs a service's own hooks, so only these come early enough
    assert {"preup", "prepackage", "preprovision", "predeploy", "predown"} <= set(hooks)
    for name in ("preup", "prepackage", "preprovision", "predeploy", "predown"):
        source = hooks[name].read_text(encoding="utf-8")
        assert "write(" in source, f"{name} doesn't write the definition"


def test_azd_finds_nothing_to_install_for_the_hooks():
    """In a folder with one of these files, azd makes a virtual environment and runs pip before every Python hook. That
    needs a package index and leaves files behind, and the hooks don't need any packages."""
    for hook in (ROOT / "scripts" / "hooks").glob("*.py"):
        for folder in hook.parents[:len(hook.relative_to(ROOT).parts)]:
            for name in ("pyproject.toml", "requirements.txt", "package.json", "*.*proj"):
                assert not list(folder.glob(name)), f"azd would install {folder / name}"


@pytest.mark.parametrize(("name", "says"), [
    ("preup", "voice agent: retail-orders"), ("prepackage", "voice agent: retail-orders"),
    ("preprovision", "voice agent: retail-orders"), ("predeploy", "Run azd provision"),
    ("postdeploy", "Run azd provision"), ("predown", "to protect rg-shared"),
])
def test_a_hook_starts_on_its_own(tmp_path, name, says):
    """azd runs each of them as a process of its own, in which nobody has imported anything yet."""
    for part in ("azure.yaml", "scripts", "scenarios", "src"):
        (shutil.copytree if (ROOT / part).is_dir() else shutil.copy)(ROOT / part, tmp_path / part)
    script = yaml.safe_load((ROOT / "azure.yaml").read_text(encoding="utf-8"))["hooks"][name]["run"]
    outside = {key: value for key, value in os.environ.items() if key != "PYTHONPATH"}
    done = subprocess.run([sys.executable, tmp_path / script], cwd=tmp_path, capture_output=True, text=True, timeout=30,
                          env={**outside, "PATH": "", "EXISTING_RESOURCE_GROUP": "rg-shared"})  # and no azd to ask
    assert says in done.stdout + done.stderr


class Cloud:
    """The deployed API and Azure's view of it, both changing over time. Waiting takes no time."""

    def __init__(self, monkeypatch, revisions: list[tuple[str, str]], answers: list, runs=("retail-orders",)):
        self.revisions, self.answers, self.now = revisions, answers, 0.0
        clock = SimpleNamespace(monotonic=lambda: self.now, sleep=self.sleep)
        monkeypatch.setattr(postdeploy, "time", clock)
        monkeypatch.setattr(postdeploy, "fetch", self.fetch)
        monkeypatch.setattr(_common, "token", lambda scope, tenant: "a-token")
        monkeypatch.setattr(postdeploy, "env", lambda: dict(DEPLOYED))
        monkeypatch.setattr(voice_agent, "active_scenarios", lambda: list(runs))

    def sleep(self, seconds: float) -> None:
        self.now += seconds

    def fetch(self, url: str, headers=None):
        if url == f"https://api.example{voice_agent.path('retail-orders')}/api/desk":
            raise HTTPError(url, 401, "Sign in first.", {}, None)
        source = self.revisions if url.startswith(postdeploy.ARM) else self.answers
        found = source.pop(0) if len(source) > 1 else source[0]
        if isinstance(found, int):
            raise HTTPError(url, found, "not yet", {}, None)
        if source is self.revisions:
            return {"properties": {"latestRevisionName": found[0], "latestReadyRevisionName": found[1]}}
        return {"status": "ready", "scenarios": dict.fromkeys(found.split(), "/somewhere")}


@pytest.mark.parametrize("runs", ["retail-orders", "retail-orders card-services"])
def test_a_deployment_is_done_when_the_new_version_answers(monkeypatch, capsys, runs):
    Cloud(monkeypatch, [("v2", "v1"), 429, ("v2", "v2")], [503, "card-services", runs], runs.split())
    monkeypatch.setattr(postdeploy, "deploy_the_others", lambda _, scenarios: print("the others of", *scenarios))
    monkeypatch.setattr(postdeploy, "score_the_calls", lambda *_: print("scoring, which can take minutes"))
    postdeploy.main()
    said = capsys.readouterr().out
    assert "v2 hasn't started" in said
    assert 0 < said.find(f"the others of {runs}") < said.find("https://api.example/staff") < said.find("scoring")


@pytest.mark.parametrize(("revisions", "answers", "says"), [
    ([("v2", "v1")], ["retail-orders"], "v2 hasn't started. Until it does, v1 answers"),
    ([("v1", "")], [404], "nothing answers"),
    ([("v2", "v2")], ["card-services"], "still answers for card-services"),
    ([("v2", "v2")], [503], "503"),
])
def test_a_version_that_does_not_run_fails_the_deployment(monkeypatch, revisions, answers, says):
    Cloud(monkeypatch, revisions, answers)
    with pytest.raises(SystemExit, match=says):
        postdeploy.main()


async def test_a_deployment_that_believes_made_up_sign_ins_is_stopped():
    async with running() as center:  # signs people in by header, with nothing in front that would remove one
        with pytest.raises(SystemExit, match="Anyone can open the associate desk") as warning:
            await asyncio.to_thread(postdeploy.refuse_forged_sign_in, DEPLOYED, center.base)
    assert "azd provision --no-state" in str(warning.value)  # azd skips unchanged templates, however little is left


def test_without_a_token_the_page_still_has_to_answer(monkeypatch, capsys):
    cloud = Cloud(monkeypatch, [], ["retail-orders"])

    def no_token(scope, tenant):
        raise _common.NoToken("azd isn't signed in.")

    monkeypatch.setattr(_common, "token", no_token)
    postdeploy.main()
    assert "azd isn't signed in" in capsys.readouterr().out
    cloud.answers = [503]
    with pytest.raises(SystemExit):
        postdeploy.main()


@pytest.mark.parametrize(("phone", "says"), [
    ({}, "none that azd knows of"),
    ({"TELEPHONY_IDENTIFIER": "+14255550100"}, "+14255550100"),  # Twilio sends its calls to the API
    ({"TELEPHONY_PROVIDER": "twilio", "TELEPHONY_IDENTIFIER": "+14255550100"}, "+14255550100"),
    ({"TELEPHONY_PROVIDER": "acs",
      "TELEPHONY_IDENTIFIER": "28:orgid:aaaaaaaa-0000-0000-0000-000000000000"}, "Teams resource account"),
])
def test_the_last_message_says_what_the_phone_line_needs(phone, says):
    values = {**DEPLOYED, **phone, "TELEPHONY_CONNECTION": "phone"}
    assert says in postdeploy.next_steps(values, "https://api.example", ["retail-orders"])


@pytest.mark.parametrize(("flavor", "mine", "mentioned"), [("bicep", "", True), ("bicep", "app-1", False),
                                                          ("terraform", "", False)])
def test_down_says_when_the_app_registration_stays(monkeypatch, capsys, flavor, mine, mentioned):
    written = []
    monkeypatch.setattr(voice_agent, "write", lambda values, allow_missing: written.append(allow_missing))
    monkeypatch.setattr(predown, "infrastructure", lambda: flavor)
    monkeypatch.setattr(predown, "env", lambda: {"ENTRA_CLIENT_ID": "app-1", "EXISTING_ENTRA_CLIENT_ID": mine})
    predown.main()
    assert written == [True]
    assert ("az ad app delete --id app-1" in capsys.readouterr().out) == mentioned


PROJECT = "/subscriptions/sub/resourceGroups/rg/providers/Microsoft.CognitiveServices/accounts/ai-dev/projects/proj-dev"
AGENTS = "/api/projects/proj-dev/agents"
NUMBER = f"{AGENTS}/ava/telephony/bindings/b1"
ACCOUNT = "aaaaaaaa-0000-0000-0000-000000000000"
TWILIO = {"TELEPHONY_PROVIDER": "twilio", "TELEPHONY_IDENTIFIER": "+14255550100", "TELEPHONY_CONNECTION": "phone"}
TEAMS = {**TWILIO, "TELEPHONY_PROVIDER": "acs", "TELEPHONY_IDENTIFIER": f"28:orgid:{ACCOUNT.upper()}"}


FIRST = {"model": "gpt-first", "audio": {"input": {"turn_detection": {}, "transcription": {}}, "output": {}}}


class Answers(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        self.answer({
            f"{PROJECT}?api-version=2026-09-01": {"tags": {"azd-env-name": "dev"}},
            f"{AGENTS}?api-version=v1&limit=100&kind=voice": {"data": [{"name": "ava"}, {"name": "emma"}]},
            f"{AGENTS}/ava/telephony/bindings?api-version=v1&limit=100": {
                "data": [{"id": "b1", "phone_number": TWILIO["TELEPHONY_IDENTIFIER"]}]},
            f"{AGENTS}/emma/telephony/bindings?api-version=v1&limit=100": {
                "data": [{"id": "b2", "resource_account_object_id": ACCOUNT}]},
            f"{NUMBER}?api-version=v1": {"id": "b1"},
            f"{AGENTS}/emma/telephony/bindings/b2?api-version=v1": {"id": "b2"},
            f"{AGENTS}/adventure-works-voice?api-version=v1": {"versions": {"latest": {"definition": FIRST}}},
        }.get(self.path))

    def do_POST(self) -> None:
        name, last = self.path.removeprefix(f"{AGENTS}/").split("/")
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        assert last == "versions?api-version=v1" and list(body) == ["definition"]
        self.server.made[name] = body["definition"]
        self.answer({"version": "3"} if self.path not in self.server.refuses else None)

    def do_DELETE(self) -> None:
        path, version = self.path.split("?")[0], self.headers.get("If-Match")
        if path == NUMBER and version != '"7"' or path in self.server.refuses:
            return self.answer(None)
        self.server.deleted.append(path.removeprefix(f"{AGENTS}/"))
        self.answer({})

    def answer(self, body: dict | None) -> None:
        service = predown.ARM if self.path.startswith("/subscriptions") else predown.FOUNDRY
        known = self.headers["Authorization"] == f"Bearer for {service}/.default"
        self.send_response(401 if not known else 404 if body is None else 200)
        self.send_header("ETag", '"7"')
        self.end_headers()
        self.wfile.write(json.dumps(body).encode())

    def log_message(self, *_: object) -> None:
        pass


@pytest.fixture
def foundry(monkeypatch) -> Iterator[ThreadingHTTPServer]:
    """Azure and Foundry as azd finds them: a project with two voice agents, one with a number and one with Teams."""
    server = ThreadingHTTPServer(("127.0.0.1", 0), Answers)
    server.deleted, server.refuses, server.made = [], set(), {}
    real, base = _common.call, f"http://127.0.0.1:{server.server_port}"

    def call(url, headers=None, method="GET", body=None):
        for service in (predown.ARM, "https://ai-dev.services.ai.azure.com"):
            url = url.replace(service, base)
        return real(url, headers, method, body)

    for hook in (_common, predown, postdeploy):
        monkeypatch.setattr(hook, "call", call)
    monkeypatch.setattr(_common, "token", lambda scope, tenant: f"for {scope}")
    monkeypatch.setattr(voice_agent, "write", lambda values, allow_missing: None)
    monkeypatch.delenv("AZD_CONFIRM_FOUNDRY_CLEANUP", raising=False)
    Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


def down(monkeypatch, answer: str | None = None, flavor: str = "bicep", **values: str) -> None:
    """`answer` is what somebody types when the hook asks. Without one, nobody is there to ask."""
    asked = iter([] if answer is None else [answer])
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(isatty=lambda: answer is not None))
    monkeypatch.setattr("builtins.input", lambda question: next(asked))
    monkeypatch.setattr(predown, "infrastructure", lambda: flavor)
    monkeypatch.setattr(predown, "env", lambda: {"AZURE_ENV_NAME": "dev", "AZURE_AI_PROJECT_ID": PROJECT, **values})
    predown.main()


EVERYTHING = ["ava/telephony/bindings/b1", "ava", "emma/telephony/bindings/b2", "emma"]


@pytest.mark.parametrize("more", [{}, {"flavor": "terraform", "EXISTING_RESOURCE_GROUP": "rg-shared"}])
def test_down_takes_the_assistants_out_of_foundry_first(monkeypatch, capsys, foundry, more):
    down(monkeypatch, "y", **more)
    assert foundry.deleted == EVERYTHING
    assert "disconnected +14255550100" in (said := capsys.readouterr().out) and "disconnected the phone line" in said
    assert "Voice agents in this environment: ava, emma\n" in said


@pytest.mark.parametrize(("answer", "values"), [
    ("", {}), ("n", {}), (None, {}),
    ("y", {"AZURE_ENV_NAME": "another"}),  # the project's tag says it belongs to dev
    ("y", {"AZURE_AI_PROJECT_ID": ""}), ("y", {"AZURE_AI_PROJECT_ID": PROJECT + "2"}),
])
def test_down_leaves_the_assistants_alone(monkeypatch, capsys, foundry, answer, values):
    down(monkeypatch, answer, **values)
    assert foundry.deleted == []
    assert "couldn't" not in capsys.readouterr().out


@pytest.mark.parametrize(("answer", "deleted"), [("y", EVERYTHING), ("n", [])])
def test_down_never_touches_a_group_that_you_brought(monkeypatch, capsys, foundry, answer, deleted):
    with pytest.raises(SystemExit) as stopped:
        down(monkeypatch, answer, EXISTING_RESOURCE_GROUP="rg-shared", ENTRA_CLIENT_ID="app-1")
    assert "to protect rg-shared" in (why := str(stopped.value)) and "azd-env-name=dev" in why
    assert foundry.deleted == deleted
    assert "az ad app delete --id app-1" in capsys.readouterr().out


@pytest.mark.parametrize("flavor", ["bicep", "terraform"])
def test_down_says_how_to_free_the_name_in_a_group_that_you_brought(monkeypatch, capsys, foundry, flavor):
    where = {"AZURE_AI_ACCOUNT_NAME": "ai-dev", "AZURE_LOCATION": "eastus2"}
    with suppress(SystemExit):
        down(monkeypatch, "n", flavor, EXISTING_RESOURCE_GROUP="rg-shared", **where)
    assert "--name ai-dev --resource-group rg-shared --location eastus2" in capsys.readouterr().out
    down(monkeypatch, "n", flavor, **where)  # in a group of its own, azd or Terraform does it
    assert "purge" not in capsys.readouterr().out


def test_a_script_can_agree_beforehand(monkeypatch, foundry):
    monkeypatch.setenv("AZD_CONFIRM_FOUNDRY_CLEANUP", "another")
    down(monkeypatch)
    assert foundry.deleted == []
    monkeypatch.setenv("AZD_CONFIRM_FOUNDRY_CLEANUP", "dev")
    down(monkeypatch)
    assert foundry.deleted == EVERYTHING


def test_an_assistant_that_cannot_be_deleted_does_not_stop_azd_down(monkeypatch, capsys, foundry):
    foundry.refuses = {NUMBER}
    down(monkeypatch, "y")
    assert foundry.deleted == ["emma/telephony/bindings/b2", "emma"]
    assert "couldn't delete ava" in capsys.readouterr().out
    monkeypatch.setattr(_common, "token", lambda scope, tenant: "not valid")
    down(monkeypatch, "y")
    assert "couldn't look for assistants in Foundry: HTTP Error 401" in capsys.readouterr().out


ENDPOINT = {"AZURE_AI_PROJECT_ENDPOINT": "https://ai-dev.services.ai.azure.com/api/projects/proj-dev"}


@pytest.mark.parametrize(("deployed", "wanted", "says"), [
    ({}, "true", "created without private networking"),  # before the option existed
    ({"PRIVATE_NETWORKING": "false"}, "true", "azd env set ENABLE_PRIVATE_NETWORKING false"),
    ({"PRIVATE_NETWORKING": "true"}, "", "created with private networking"),
    ({"PRIVATE_NETWORKING": "true"}, "true", ""), ({"PRIVATE_NETWORKING": "false"}, "", ""), (None, "true", ""),
])
def test_a_call_center_that_runs_stays_in_its_network(monkeypatch, deployed, wanted, says):
    """Azure would refuse to move the API, but only after it had closed the storage that the API needs."""
    values = {**(DEPLOYED if deployed is not None else {}), **(deployed or {}), "ENABLE_PRIVATE_NETWORKING": wanted}
    written = []
    monkeypatch.setattr(sys, "argv", ["voice_agent.py"])
    monkeypatch.setattr(voice_agent, "env", lambda: values)
    monkeypatch.setattr(voice_agent, "write", lambda values, allow_missing: written.append(values))
    if says:
        with pytest.raises(SystemExit, match=says):
            voice_agent.main()
    else:
        voice_agent.main()
    assert bool(written) is not bool(says)


CALLS_NUMBERS = {"TWILIO_ACCOUNT_SID": f"AC{'0a' * 16}", "TWILIO_API_KEY_SID": f"SK{'1b' * 16}",
                 "TWILIO_API_KEY_SECRET": "akvs://a-subscription/a-vault/a-secret"}


@pytest.mark.parametrize(("settings", "says"), [
    ({"SIP_ACCOUNT": "callcenter"}, "SIP address looks like"),
    ({"SIP_ACCOUNT": "callcenter@sip.example.com", "SIP_RING_SECONDS": "90"}, "whole number from 5 to 60"),
    ({"SIP_ACCOUNT": "callcenter@sip.example.com", "SIP_PASSWORD": "akvs://a-subscription/a-vault/a-secret"}, ""),
    ({"TWILIO_API_KEY_SECRET": "akvs://a-subscription/a-vault/a-secret"}, "needs all three"),
    ({"TWILIO_ACCOUNT_SID": "AC1"}, ""),  # many people have that one on their PC, for other tools
    ({**CALLS_NUMBERS, "TWILIO_ACCOUNT_SID": "AC1"}, "TWILIO_ACCOUNT_SID isn't right"),
    (CALLS_NUMBERS, "TWILIO_NUMBER must be"), ({**CALLS_NUMBERS, "TELEPHONY_IDENTIFIER": "+14255550100"}, ""),
    ({"RETENTION_DAYS": "a lot"}, ""),  # the infrastructure checks the others
])
def test_a_mistake_in_the_phone_settings_shows_before_anything_is_deployed(monkeypatch, settings, says):
    written = []
    monkeypatch.setattr(sys, "argv", ["voice_agent.py"])
    monkeypatch.setattr(voice_agent, "env", lambda: settings)
    monkeypatch.setattr(voice_agent, "write", lambda values, allow_missing: written.append(values))
    if says:
        with pytest.raises(SystemExit, match=says):
            voice_agent.main()
    else:
        voice_agent.main()
    assert bool(written) is not bool(says)


@pytest.mark.parametrize(("line", "holder"), [(TWILIO, "ava"), (TEAMS, "emma")])
def test_a_new_assistant_does_not_leave_the_phone_line_with_the_old_one(monkeypatch, foundry, line, holder):
    for runs, way_out in ((["retail-orders"], f"azd env set VOICE_AGENT_NAME {holder}\n"),
                          (["retail-orders", "card-services"], f"put the scenario of {holder} first")):
        monkeypatch.setattr(voice_agent, "active_scenarios", lambda runs=runs: runs)
        with pytest.raises(SystemExit) as stopped:
            predeploy.keep_the_number({**ENDPOINT, **line})
        assert f"belongs to the agent {holder}, and azd can't give it to adventure-works-voice" in str(stopped.value)
        assert way_out in str(stopped.value)


def test_the_hook_deploys_the_assistants_that_azd_does_not(monkeypatch, foundry, capsys):
    runs = ["retail-orders", "card-services", "insurance-claims"]
    monkeypatch.setattr(voice_agent, "active_scenarios", lambda: runs)
    values = {**DEPLOYED, **ENDPOINT, "MCP_CONNECTION_NAME": "call-center"}
    postdeploy.deploy_the_others(values, runs)
    assert list(foundry.made) == ["woodgrove-cards-voice", "contoso-insurance-voice"]
    made = foundry.made["woodgrove-cards-voice"]
    assert (made["model"], made["tools"][0]["server_url"]) == ("gpt-first", "https://api.example/mcp/card-services")
    assert "card-services: woodgrove-cards-voice, version 3" in capsys.readouterr().out
    foundry.refuses = {f"{AGENTS}/contoso-insurance-voice/versions?api-version=v1"}
    with pytest.raises(SystemExit, match="aren't all deployed: HTTP Error 404"):
        postdeploy.deploy_the_others(values, runs)


@pytest.mark.parametrize("values", [
    {}, {**TWILIO, "VOICE_AGENT_NAME": "ava"}, {**TWILIO, "TELEPHONY_IDENTIFIER": "+14255550199"},
])
def test_other_deployments_go_ahead(foundry, capsys, values):
    predeploy.keep_the_number({**ENDPOINT, **values})
    assert capsys.readouterr().out == ""


def test_a_deployment_does_not_depend_on_the_check(monkeypatch, foundry, capsys):
    monkeypatch.setattr(_common, "token", lambda scope, tenant: "not valid")
    predeploy.keep_the_number({**ENDPOINT, **TWILIO})
    assert "couldn't check which agent has +14255550100: HTTP Error 401" in capsys.readouterr().out
