"""Things that have to agree with each other: both kinds of infrastructure, the API's settings, the alerts, the docs."""

from __future__ import annotations

import ast
import json
import re
import sys
from pathlib import Path

import pytest
import yaml
from conftest import PACKS, ROOT

from config import Config

sys.path[:0] = [str(ROOT / "scripts" / "hooks"), str(ROOT / "docs" / "diagrams")]

import draw  # noqa: E402
import voice_agent  # noqa: E402

BY_AZD = {"AZURE_CLIENT_ID", "AZURE_ENV_NAME", "AZURE_LOCATION", "AZURE_PRINCIPAL_ID", "AZURE_PRINCIPAL_TYPE",
          "SERVICE_API_RESOURCE_EXISTS"}  # the first only in a pipeline
BY_HOOKS = {"VOICE_MODEL", "TELEPHONY_CONNECTION"}  # used for the assistant only, so the infrastructure never sees them
REPOSITORY = ROOT.parents[1]  # what GitHub, coding agents and Codespaces look for is only found there
DEPLOY = REPOSITORY / ".github/workflows/voice-deploy.yml"
SKILLS = sorted(REPOSITORY.glob(".claude/skills/voice-*/SKILL.md"))
PAGES = SKILLS + sorted(path for path in ROOT.rglob("*.md") if not any(
    part.startswith((".", "venv", "node_modules")) for part in path.relative_to(ROOT).parts))


def text(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


def sources(*folders: str) -> list[Path]:
    kinds = (".py", ".yaml", ".json", ".js", ".html", ".md", ".bicep", ".tf")
    return [path for folder in folders for path in (ROOT / folder).rglob("*") if path.suffix in kinds]


def options() -> dict[str, str]:
    """The options azd passes on, by Terraform's name: {"caller_access": "${CALLER_ACCESS=authenticated}", ...}"""
    given = json.loads(text("infra/bicep/main.parameters.json"))["parameters"]
    return {re.sub(r"(?=[A-Z])", "_", name).lower(): value["value"] for name, value in given.items()}


# ---- infrastructure --------------------------------------------------------------------------------------------------

def test_bicep_and_terraform_take_the_same_options_with_the_same_defaults():
    terraform = json.loads(text("infra/terraform/main.tfvars.json"))
    assert options() == terraform | {"api_exists": "${SERVICE_API_RESOURCE_EXISTS=false}"}  # Terraform knows by itself
    bicep = set(re.findall(r"^param (\w+) ", text("infra/bicep/main.bicep"), re.M))
    assert {re.sub(r"(?=[A-Z])", "_", name).lower() for name in bicep} == set(options())
    assert set(re.findall(r'^variable "(\w+)"', text("infra/terraform/variables.tf"), re.M)) == set(terraform)


def test_bicep_and_terraform_report_the_same_things():
    bicep = re.findall(r"^output (\w+) ", text("infra/bicep/main.bicep"), re.M)
    assert bicep == re.findall(r'^output "(\w+)"', text("infra/terraform/outputs.tf"), re.M)
    used = set(re.findall(r"\$\{(\w+)\}", text("azure.yaml")))
    assert used and used <= set(bicep), "azd would quietly take an empty value"


def test_bicep_and_terraform_accept_the_same_regions():
    bicep = re.findall(r"^  '([a-z0-9]+)'$", text("infra/bicep/main.bicep"), re.M)
    assert bicep == re.findall(r'^      "([a-z0-9]+)",$', text("infra/terraform/variables.tf"), re.M)
    chosen = {region: voice_agent.model({"AZURE_LOCATION": region}) for region in bicep}
    table = re.findall(r"^\| `(gpt-\S+)` \| (.+) \|$", text("docs/deployment.md"), re.M)
    assert {region: model for model, regions in table for region in re.findall(r"`(\w+)`", regions)} == chosen


def test_the_api_gets_every_setting_it_reads():
    read = set()

    class Watched(dict):
        def __contains__(self, name):
            read.add(name)
            return super().__contains__(name)

        def get(self, name, default=None):
            read.add(name)
            return super().get(name, default)

    for provider in ("acs", "twilio"):
        Config.from_env(Watched(TELEPHONY_PROVIDER=provider))
    read -= {"VOICE_BACKEND", "CODESPACE_NAME", "GITHUB_CODESPACES_PORT_FORWARDING_DOMAIN"}  # only on your own machine
    read -= {"CONTAINER_APP_NAME", "CONTAINER_APP_ENV_DNS_SUFFIX"}  # set by Azure
    for name, pattern in (("bicep/modules/app.bicep", r"\{ name: '([A-Z_]+)', (?:value|secretRef)"),
                          ("terraform/app.tf", r'(?:^    |name += ")([A-Z][A-Z_]+)')):
        assert set(re.findall(pattern, text(f"infra/{name}"), re.M)) - {"OTEL_SERVICE_NAME"} == read, name


def test_no_keys_are_read_or_accepted():
    for folder, off in (("bicep", ("disableLocalAuth: true", "allowSharedKeyAccess: false", "adminUserEnabled: false")),
                        ("terraform", ("disableLocalAuth       = true", "shared_access_key_enabled       = false"))):
        written = "\n".join(path.read_text(encoding="utf-8") for path in (ROOT / "infra" / folder).rglob("*")
                            if path.suffix in (".bicep", ".tf"))
        keys = re.search(r"listKeys\(|primary_access_key|primary_shared_key|admin_password|['\"]ApiKey", written)
        assert not keys, folder
        assert all(line in written for line in off), folder


@pytest.mark.parametrize("name", ["SIP_PASSWORD", "TWILIO_API_KEY_SECRET"])
def test_the_two_secrets_are_only_passed_on_as_secrets(name):
    """They're for services that have no other way to sign in. Everything else uses an identity."""
    main, app = text("infra/bicep/main.bicep"), text("infra/bicep/modules/app.bicep")
    first, *others = name.lower().split("_")
    parameter = "".join((first, *map(str.capitalize, others)))
    secure = re.compile(rf"^@secure\(\)\n(@description.+\n)?param {parameter} string", re.MULTILINE)
    assert secure.search(main) and secure.search(app)
    assert not re.search(rf"name: '{name}', value", app)
    variables, app = text("infra/terraform/variables.tf"), text("infra/terraform/app.tf")
    assert re.search(rf'^variable "{name.lower()}" \{{[^}}]*^  sensitive   = true$', variables, re.M)
    given, settings = (re.search(rf"^  {block} = {{$(.+?)^  }}$", app, re.M | re.S)[1]
                       for block in ("given", "settings"))
    assert name in given and name not in settings
    pipeline = yaml.safe_load(text("azure.yaml"))["pipeline"]
    assert pipeline["secrets"] == ["SIP_PASSWORD", "TWILIO_API_KEY_SECRET"] and name not in pipeline["variables"]


def test_test_calls_get_past_sign_in():
    """Azure refuses the token of an application that isn't on the list. Terraform's own tests check the same for it."""
    listed = re.search(r"allowedApplications: filter\(\[ (.+?) \]", text("infra/bicep/modules/app.bicep"))
    assert listed and listed[1].split(", ") == ["clientId", "azureCli", "pipelineClientId"]


def test_terraform_keeps_its_state_where_azd_expects_it():
    """azd looks for this word followed by a quote, even in comments, and then wants a configuration for it."""
    assert not [path.name for path in (ROOT / "infra/terraform").glob("*.tf")
                if re.search(r'backend\s+"|cloud\s+\{', path.read_text(encoding="utf-8"))]


def test_a_pipeline_deploys_with_the_same_settings():
    """azd copies the ones that azure.yaml lists to the repository, and the workflow hands them back to azd."""
    settings = {re.match(r"\$\{(\w+)", value)[1] for value in options().values()} - BY_AZD | BY_HOOKS
    pipeline = yaml.safe_load(text("azure.yaml"))["pipeline"]
    given = yaml.safe_load(DEPLOY.read_text(encoding="utf-8"))["jobs"]["deploy"]["env"]
    assert pipeline["variables"] == sorted(pipeline["variables"])
    assert settings == {*pipeline["variables"], *pipeline["secrets"]}
    for kind, names in (("vars", pipeline["variables"]), ("secrets", pipeline["secrets"])):
        assert not [name for name in names if given.get(name) != f"${{{{ {kind}.{name} }}}}"]


# ---- docs ------------------------------------------------------------------------------------------------------------

def test_every_option_is_documented_with_its_default():
    page = text("docs/options.md")
    rows = {name: default for name, default in re.findall(r"^\| `([A-Z_]+)` \| (.+?) \|", page, re.M)}
    wanted = dict(re.fullmatch(r"\$\{(\w+)=?(.*)\}", value).groups() for value in options().values())
    assert not (set(wanted) | BY_HOOKS) - BY_AZD - set(rows), "add a row to docs/options.md"
    wrong = {name: rows[name] for name, default in wanted.items()
             if name not in BY_AZD and rows[name].strip("`") != (default or "none")}
    assert not wrong


def test_every_alert_says_what_to_do():
    headings = anchors(ROOT / "docs/operations.md")
    for alert in json.loads(text("infra/shared/alerts.json")):
        assert re.search(r"docs/operations\.md#([\w-]+)", alert["description"])[1] in headings, alert["name"]


def anchors(page: Path) -> set[str]:
    """The names GitHub gives the headings of a page."""
    prose = re.sub(r"^ *```.*?^ *```", "", page.read_text(encoding="utf-8"), flags=re.M | re.S)
    titles = [re.sub(r"\[([^]]*)\]\([^)]*\)", r"\1", title) for title in re.findall(r"^#{1,6} +(.+?) *$", prose, re.M)]
    return {re.sub(r"[^\w\- ]", "", title.lower()).replace(" ", "-") for title in titles}


@pytest.mark.parametrize("page", PAGES, ids=lambda page: str(page.relative_to(REPOSITORY)))
def test_links_lead_somewhere(page):
    prose = re.sub(r"^ *```.*?^ *```", "", page.read_text(encoding="utf-8"), flags=re.M | re.S)
    found = re.findall(r"\]\(([^)\s]+)\)", prose) + re.findall(r'(?:src|href|srcset)="([^"]+)"', prose)
    for link in found:
        if re.match(r"[a-z]+:", link):
            continue
        file, _, anchor = link.partition("#")
        target = (page.parent / file).resolve() if file else page
        assert target.exists() and target.is_relative_to(REPOSITORY), link
        assert not anchor or target.suffix != ".md" or anchor in anchors(target), link


QUOTES = [(page, *quote) for page in PAGES for quote in
          re.findall(r"^ *<!-- from (\S+) -->\n *```\w+\n(.*?)^ *```", page.read_text(encoding="utf-8"), re.M | re.S)]


@pytest.mark.parametrize(("page", "source", "code"), QUOTES,
                         ids=[f"{page.name}-{code.split()[0]}" for page, _, code in QUOTES])
def test_quoted_code_is_still_in_its_file(page, source, code):
    assert "".join(code.split()) in "".join(text(source).split()), f"{page.name} shows something else than {source}"


def names(file: Path) -> set[str]:
    """What a module defines: {"classify", "Witness", "Witness.agreement", ...}"""
    found, functions = set(), (ast.FunctionDef, ast.AsyncFunctionDef)
    for node in ast.parse(file.read_text(encoding="utf-8")).body:
        if isinstance(node, (*functions, ast.ClassDef)):
            found.add(node.name)
        if isinstance(node, ast.ClassDef):
            found |= {f"{node.name}.{method.name}" for method in node.body if isinstance(method, functions)}
    return found


def test_a_linked_name_is_in_the_file_behind_the_link():
    found = [(page, name, file) for page in PAGES for name, file in
             re.findall(r"\[`([\w.]+)`\]\(([^)#\s]+\.py)\)", page.read_text(encoding="utf-8"))]
    assert found
    assert not [(page.name, name, file) for page, name, file in found
                if name != Path(file).name and name not in names(page.parent / file)]


@pytest.mark.parametrize("theme", draw.THEMES)
@pytest.mark.parametrize("name", draw.PICTURES)
def test_pictures_show_what_the_script_draws(name, theme):
    assert text(f"docs/diagrams/{name}-{theme}.svg") == draw.PICTURES[name](theme), "run docs/diagrams/draw.py"


def test_code_mentions_pages_that_exist():
    for path in [*sources("src", "scripts", "infra", "evals", "scenarios"), ROOT / "azure.yaml", DEPLOY]:
        for name, _, anchor in re.findall(r"\b(docs/[\w-]+\.md)(#([\w-]+))?", path.read_text(encoding="utf-8")):
            assert (ROOT / name).exists(), f"{path} mentions {name}"
            assert not anchor or anchor in anchors(ROOT / name), f"{path} mentions {name}#{anchor}"


def test_coding_agents_find_every_skill():
    """They skip a skill without a word if they can't read its first lines, and choose one by its description."""
    assert sorted(re.findall(r"\| `([\w-]+)` \| \[", text("AGENTS.md"))) == [page.parent.name for page in SKILLS]
    for page in SKILLS:
        about = yaml.safe_load(page.read_text(encoding="utf-8").split("---\n")[1])
        assert about["name"] == page.parent.name and len(about["description"]) <= 1024
        assert "voice" in about["description"], "other accelerators have skills in the same folder"


@pytest.mark.parametrize("pack", PACKS)
def test_every_scenario_is_introduced(pack):
    assert f"`{pack}`" in text("scenarios/README.md"), "it needs a row in the first table"
    assert (ROOT / "scenarios" / pack / "README.md").exists(), "it needs a page like the other scenarios"


@pytest.mark.parametrize("pack", PACKS)
def test_only_the_scenario_knows_its_business(pack):
    """If the app or the infrastructure did too, another scenario would need changes there."""
    own = json.loads(text(f"scenarios/{pack}/pack.json"))
    names = [pack, own["company"], own["assistant"], own["agentName"], *own["actions"], *own["limits"]]
    for path in sources("src", "infra"):
        found = re.search(rf"\b({'|'.join(map(re.escape, names))})\b", path.read_text(encoding="utf-8"))
        assert not found, f"{path.relative_to(ROOT)} mentions {found[0]}"
