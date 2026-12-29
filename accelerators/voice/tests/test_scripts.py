"""The scripts people run by hand."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys

import pytest
import yaml
from conftest import PACKS, ROOT

sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "scripts" / "hooks")]

import azd_env  # noqa: E402
import select_iac  # noqa: E402
import select_scenario  # noqa: E402
import voice_agent  # noqa: E402


@pytest.fixture
def scenarios(tmp_path, monkeypatch):
    folder = shutil.copytree(ROOT / "scenarios", tmp_path / "scenarios")
    monkeypatch.setattr(select_scenario, "SCENARIOS", folder)
    monkeypatch.setattr(voice_agent, "SCENARIOS", folder)
    return folder


def run(monkeypatch, *arguments: str) -> int:
    monkeypatch.setattr(sys, "argv", ["select_scenario.py", *arguments])
    return select_scenario.main()


def test_switching_scenarios_changes_one_file(scenarios, monkeypatch, capsys):
    def marked() -> list[str]:
        capsys.readouterr()
        assert run(monkeypatch) == 0
        return [line.split()[1] for line in capsys.readouterr().out.splitlines() if line.startswith("*")]

    assert run(monkeypatch, "insurance-claims") == 0
    assert (scenarios / "ACTIVE").read_bytes() == b"insurance-claims\n"
    assert marked() == voice_agent.active_scenarios() == ["insurance-claims"]
    assert run(monkeypatch, "retail-orders", "insurance") == 2
    assert ", ".join(PACKS) in capsys.readouterr().err
    assert marked() == ["insurance-claims"]
    assert run(monkeypatch, "retail-orders", "card-services") == 0
    assert voice_agent.active_scenarios() == ["retail-orders", "card-services"], "the first one answers the phone"
    assert marked() == ["card-services", "retail-orders"]
    assert run(monkeypatch, "it-service-desk", "--all") == 0
    assert voice_agent.active_scenarios() == ["it-service-desk", "card-services", "insurance-claims", "retail-orders"]


def test_the_check_finds_mistakes_in_a_scenario(scenarios, monkeypatch, capsys):
    assert run(monkeypatch, "--check") == 0
    pack = json.loads((scenarios / "retail-orders" / "pack.json").read_text(encoding="utf-8"))
    (scenarios / "retail-orders" / "pack.json").write_text(json.dumps({**pack, "defaultQueue": "nobody"}))
    (scenarios / "card-services" / "instructions.md").write_text("# Persona\n\nBe kind.\n")
    capsys.readouterr()
    assert run(monkeypatch, "--check") == 1
    found = capsys.readouterr().out
    assert "retail-orders" in found and "defaultQueue" in found and "card-services/instructions.md" in found


def test_switching_the_infrastructure_changes_two_lines(tmp_path, monkeypatch, capsys):
    shutil.copy(ROOT / "azure.yaml", tmp_path)
    before = (tmp_path / "azure.yaml").read_text(encoding="utf-8")
    monkeypatch.setattr(select_iac, "PROJECT", tmp_path / "azure.yaml")
    known: dict[str, str] = {}
    monkeypatch.setattr(select_iac, "values", lambda: known)

    def choose(*arguments: str) -> str:
        monkeypatch.setattr(sys, "argv", ["select_iac.py", *arguments])
        assert select_iac.main() == 0
        return capsys.readouterr().out

    assert "uses bicep" in choose() and "Careful" not in choose("terraform")
    after = yaml.safe_load((tmp_path / "azure.yaml").read_text(encoding="utf-8"))["infra"]
    assert after == {"provider": "terraform", "path": "infra/terraform"} and (ROOT / after["path"]).is_dir()
    known.update(AZURE_ENV_NAME="dev", AZURE_RESOURCE_GROUP="rg-dev")
    assert "terraform created the environment dev" in choose("bicep")
    assert (tmp_path / "azure.yaml").read_text(encoding="utf-8") == before


class Azd:
    """Stands in for the azd command."""

    def __init__(self, monkeypatch, answer: dict | None):
        self.asked: list[list[str]] = []
        self.answer = answer
        monkeypatch.setattr(azd_env.shutil, "which", lambda name: name)
        monkeypatch.setattr(azd_env.subprocess, "run", self.run)
        monkeypatch.delenv("AZURE_ENV_NAME", raising=False)

    def run(self, command, **options):
        self.asked.append(command)
        if self.answer is None:
            return subprocess.CompletedProcess(command, 1, "", "environment does not exist")
        return subprocess.CompletedProcess(command, 0, json.dumps(self.answer), "")


def environment(folder, name: str):
    (folder / ".azure").mkdir()
    (folder / ".azure" / "config.json").write_text(json.dumps({"version": 1, "defaultEnvironment": name}))


def test_without_an_environment_azd_is_left_alone(tmp_path, monkeypatch):
    azd = Azd(monkeypatch, {})
    monkeypatch.setenv("API_URL", "http://mine")
    assert azd_env.values(tmp_path)["API_URL"] == "http://mine"
    assert not azd.asked, "asked without an environment, azd creates one"


def test_what_you_set_yourself_wins_over_azd(tmp_path, monkeypatch):
    environment(tmp_path, "dev")
    azd = Azd(monkeypatch, {"API_URL": "https://deployed", "MCP_CONNECTION_NAME": "call-center"})
    monkeypatch.setenv("API_URL", "http://mine")
    values = azd_env.values(tmp_path)
    assert (values["API_URL"], values["MCP_CONNECTION_NAME"]) == ("http://mine", "call-center")
    assert "dev" in azd.asked[0]


def test_an_unknown_environment_is_reported(tmp_path, monkeypatch, capsys):
    environment(tmp_path, "gone")
    Azd(monkeypatch, None)
    assert "API_URL" not in azd_env.values(tmp_path)
    assert "gone" in capsys.readouterr().err


def test_a_token_comes_from_whoever_is_signed_in_to_azd(monkeypatch):
    azd = Azd(monkeypatch, {"token": "a-token", "expiresOn": "2026-06-15T10:00:00Z"})
    assert azd_env.token("api://app/.default", "tenant") == "a-token"
    assert azd.asked[0][-2:] == ["--tenant-id", "tenant"] and "api://app/.default" in azd.asked[0]
    azd.answer = None
    with pytest.raises(azd_env.NoToken, match="api://app"):
        azd_env.token("api://app/.default")
