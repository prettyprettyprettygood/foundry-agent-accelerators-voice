"""What azd runs around a deployment. tests/test_agent_definition.py covers what the first of the hooks writes."""

from __future__ import annotations

import asyncio
import sys
from types import SimpleNamespace
from urllib.error import HTTPError

import pytest
import yaml
from conftest import ROOT
from running import running

sys.path[:0] = [str(ROOT / "scripts" / "hooks")]

import _common  # noqa: E402
import postdeploy  # noqa: E402
import predown  # noqa: E402
import select_iac  # noqa: E402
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


class Cloud:
    """The deployed API and Azure's view of it, both changing over time. Waiting takes no time."""

    def __init__(self, monkeypatch, revisions: list[tuple[str, str]], answers: list):
        self.revisions, self.answers, self.now = revisions, answers, 0.0
        clock = SimpleNamespace(monotonic=lambda: self.now, sleep=self.sleep)
        monkeypatch.setattr(postdeploy, "time", clock)
        monkeypatch.setattr(postdeploy, "fetch", self.fetch)
        monkeypatch.setattr(postdeploy, "token", lambda scope, tenant: "a-token")
        monkeypatch.setattr(postdeploy, "env", lambda: dict(DEPLOYED))
        monkeypatch.setattr(voice_agent, "active_scenario", lambda: "retail-orders")

    def sleep(self, seconds: float) -> None:
        self.now += seconds

    def fetch(self, url: str, headers=None):
        if url.endswith("/api/desk"):
            raise HTTPError(url, 401, "Sign in first.", {}, None)
        source = self.revisions if url.startswith(postdeploy.ARM) else self.answers
        found = source.pop(0) if len(source) > 1 else source[0]
        if isinstance(found, int):
            raise HTTPError(url, found, "not yet", {}, None)
        if source is self.revisions:
            return {"properties": {"latestRevisionName": found[0], "latestReadyRevisionName": found[1]}}
        return {"status": "ready", "scenario": found}


def test_a_deployment_is_done_when_the_new_version_answers(monkeypatch, capsys):
    Cloud(monkeypatch, [("v2", "v1"), 429, ("v2", "v2")], [503, "card-services", "retail-orders"])
    postdeploy.main()
    said = capsys.readouterr().out
    assert "v2 hasn't started" in said and "https://api.example/desk" in said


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
        with pytest.raises(SystemExit, match="Anyone can open the associate desk"):
            await asyncio.to_thread(postdeploy.refuse_forged_sign_in, DEPLOYED, center.base)


def test_without_a_token_the_page_still_has_to_answer(monkeypatch, capsys):
    cloud = Cloud(monkeypatch, [], ["retail-orders"])

    def no_token(scope, tenant):
        raise _common.NoToken("azd isn't signed in.")

    monkeypatch.setattr(postdeploy, "token", no_token)
    postdeploy.main()
    assert "azd isn't signed in" in capsys.readouterr().out
    cloud.answers = [503]
    with pytest.raises(SystemExit):
        postdeploy.main()


@pytest.mark.parametrize(("phone", "says"), [
    ({}, "none yet"),
    ({"TELEPHONY_PROVIDER": "twilio", "TELEPHONY_IDENTIFIER": "+14255550100"}, "+14255550100"),
    ({"TELEPHONY_PROVIDER": "acs",
      "TELEPHONY_IDENTIFIER": "28:orgid:aaaaaaaa-0000-0000-0000-000000000000"}, "one more step"),
])
def test_the_last_message_says_what_the_phone_line_needs(phone, says):
    values = {**DEPLOYED, **phone, "TELEPHONY_CONNECTION": "phone"}
    assert says in postdeploy.next_steps(values, "https://api.example", "retail-orders")


@pytest.mark.parametrize(("flavor", "mine", "mentioned"), [("bicep", "", True), ("bicep", "app-1", False),
                                                          ("terraform", "", False)])
def test_down_says_when_the_app_registration_stays(monkeypatch, capsys, flavor, mine, mentioned):
    written = []
    monkeypatch.setattr(voice_agent, "write", lambda values, allow_missing: written.append(allow_missing))
    monkeypatch.setattr(select_iac, "active", lambda: flavor)
    monkeypatch.setattr(predown, "env", lambda: {"ENTRA_CLIENT_ID": "app-1", "EXISTING_ENTRA_CLIENT_ID": mine})
    predown.main()
    assert written == [True]
    assert ("az ad app delete --id app-1" in capsys.readouterr().out) == mentioned


@pytest.mark.parametrize(("flavor", "group", "mentioned"), [("bicep", "rg-shared", True), ("bicep", "", False),
                                                            ("terraform", "rg-shared", False)])
def test_down_says_when_the_resources_stay(monkeypatch, capsys, flavor, group, mentioned):
    monkeypatch.setattr(voice_agent, "write", lambda values, allow_missing: None)
    monkeypatch.setattr(select_iac, "active", lambda: flavor)
    monkeypatch.setattr(predown, "env", lambda: {"AZURE_ENV_NAME": "dev", "EXISTING_RESOURCE_GROUP": group})
    predown.main()
    assert ("stays in rg-shared" in (said := capsys.readouterr().out)) == mentioned
    assert ("azd-env-name=dev" in said) == mentioned
