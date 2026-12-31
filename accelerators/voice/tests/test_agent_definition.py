"""The voice agent a deployment creates, for every scenario and every kind of phone line."""

from __future__ import annotations

import json
import re
import shutil
import sys
from base64 import b64decode
from xml.etree import ElementTree

import pytest
import yaml
from conftest import PACKS, ROOT

from config import TRANSFER_TARGET
from core.pack import load

sys.path.insert(0, str(ROOT / "scripts" / "hooks"))

import voice_agent  # noqa: E402

PERSON = "aaaaaaaa-0000-0000-0000-000000000000"
BROWSER = {"API_URL": "https://ca-api.example/", "MCP_CONNECTION_NAME": "call-center"}
TWILIO = {**BROWSER, "TELEPHONY_PROVIDER": "twilio", "TELEPHONY_IDENTIFIER": "+14255550100",
          "TELEPHONY_CONNECTION": "phone"}
TEAMS = {**BROWSER, "TELEPHONY_PROVIDER": "acs", "TELEPHONY_IDENTIFIER": f"28:orgid:{PERSON}",
         "TELEPHONY_CONNECTION": "phone"}
ALWAYS = ["call_center", "digit_recognition", "end_conversation", "language_detection"]


def built(values=BROWSER, scenario: str = "retail-orders", **options) -> dict:
    return yaml.safe_load(voice_agent.definition(scenario, values, **options))


def in_foundry(agent: dict) -> dict:
    """How Foundry returns what azd has deployed: with its own names, a flatter voice and the overlay merged in."""
    def renamed(part):
        if not isinstance(part, dict):
            return part
        return {re.sub("[A-Z]", lambda letter: f"_{letter[0].lower()}", key): renamed(one) for key, one in part.items()}

    made = renamed({key: part for key, part in agent.items() if key not in ("name", "telephony", "definitionOverlay")})
    more, voice = agent["definitionOverlay"]["audio"], made["audio"]["output"].pop("voice")
    made["audio"]["input"]["transcription"] |= more["input"]["transcription"]
    made["audio"]["output"] |= {**more["output"], "voice": voice["name"], "voice_type": voice["type"],
                                "voice_locale": voice["name"][:5]}
    return made


def tool_names(agent: dict) -> list[str]:
    return [tool.get("name") or tool["server_label"] for tool in agent["tools"]]


@pytest.mark.parametrize("scenario", PACKS)
def test_every_scenario_makes_a_complete_assistant(scenario):
    agent, pack = built(scenario=scenario), load(scenario)
    voice, heard = pack.meta["voice"], agent["audio"]["input"]
    others = voice.get("otherLanguages", {})
    assert (agent["name"], agent["greeting"]["text"]) == (pack.meta["agentName"], pack.meta["greeting"])
    assert agent["audio"]["output"]["voice"]["name"] == voice["name"]
    assert heard["turnDetection"]["languages"] == [voice["language"], *others]
    assert heard["transcription"]["language"] == ",".join([voice["language"], *others])
    assert agent["definitionOverlay"]["audio"]["input"]["transcription"]["phrase_list"] == voice["phrases"]
    assert agent["parallelToolCalls"] is False, "callers would hear a question twice"
    assert re.findall(r"^# (.+)$", agent["instructions"], re.MULTILINE) == list(voice_agent.PROMPT)
    assert tool_names(agent) == (ALWAYS if others else ALWAYS[:-1])
    assert ("You also speak " in agent["instructions"]) == bool(others)
    for locale, name in others.items():
        assert name in agent["instructions"] and f"{name} ({locale[:2]})" in agent["tools"][-1]["description"]
    assert "${" not in json.dumps(agent)


@pytest.mark.parametrize("scenario", PACKS)
def test_the_prompt_uses_only_names_that_exist(scenario, make_center):
    center, agent = make_center(scenario), built({**TEAMS, "TRANSFER_TO": PERSON}, scenario)
    pack = center.engine.pack
    exist = {*tool_names(agent), *pack.actions, *pack.reasons, "read_back"}
    for tool in center.tools.tools:
        exist |= {tool["name"], *tool["input_schema"]["properties"]}
    assert set(re.findall(r"\b[a-z]+(?:_[a-z]+)+\b", agent["instructions"])) <= exist
    declared = set(agent["structuredInputs"])
    assert set(re.findall(r"{{(\w+)}}", agent["instructions"])) == declared, "an undeclared one stops every call"


def test_the_assistant_gets_exactly_the_tools_the_api_has(center):
    call_center = built()["tools"][0]
    assert sorted(call_center["allowed_tools"]) == sorted(tool["name"] for tool in center.tools.tools)
    assert call_center["server_url"] == "https://ca-api.example/mcp"
    assert call_center["project_connection_id"] == "call-center"


@pytest.mark.parametrize(("values", "extra", "line"), [
    (BROWSER, [], None),
    ({**BROWSER, "TRANSFER_TO": PERSON}, [], None),
    (TWILIO, ["collect_dtmf"], {"provider": "twilio", "identifier": "+14255550100", "connection": "phone"}),
    (TEAMS, ["collect_dtmf"], {"provider": "acs", "identifier": f"28:orgid:{PERSON}", "connection": "phone"}),
    ({**TEAMS, "TRANSFER_TO": PERSON}, ["collect_dtmf", "transfer"],
     {"provider": "acs", "identifier": f"28:orgid:{PERSON}", "connection": "phone"}),
    ({**TWILIO, "TRANSFER_TO": "+14255550123"}, ["collect_dtmf", "transfer"],
     {"provider": "twilio", "identifier": "+14255550100", "connection": "phone"}),
])
def test_phone_tools_come_with_a_phone_line(values, extra, line):
    agent = built(values)
    assert tool_names(agent) == tool_names(built()) + extra
    assert agent.get("telephony") == ({"bindings": [line]} if line else None)


@pytest.mark.parametrize(("line", "to", "kind"), [
    (TEAMS, PERSON, "teams"), (TEAMS, "+14255550123", "phone_number"), (TWILIO, "+14255550123", "phone_number")])
def test_a_transfer_reaches_the_associates(line, to, kind):
    [target] = built({**line, "TRANSFER_TO": to})["tools"][-1]["targets"]
    assert target["name"] == TRANSFER_TARGET, "the API tells the assistant to transfer to this name"
    assert target["destinations"] == [{"type": kind, "value": to}]


@pytest.mark.parametrize(("values", "says"), [
    ({}, "azd provision"),
    ({"API_URL": "https://ca-api.example"}, "azd provision"),
    ({**BROWSER, "VOICE_MODEL": "gpt-5.4"}, "speech-to-speech"),
    ({**TWILIO, "TELEPHONY_PROVIDER": "sip"}, "Use acs for Teams Phone, or twilio"),
    ({**TWILIO, "TELEPHONY_IDENTIFIER": "425 555 0100"}, r"\+14255550100"),
    ({**TEAMS, "TELEPHONY_IDENTIFIER": "+14255550100"}, "28:orgid:"),
    ({**TEAMS, "TELEPHONY_CONNECTION": " "}, "TELEPHONY_CONNECTION"),
    ({**TEAMS, "TRANSFER_TO": "sip:desk@example.com"}, "TRANSFER_TO must be .* or the object ID"),
    ({**TWILIO, "TRANSFER_TO": PERSON}, r"TRANSFER_TO must be a phone number like \+14255550123\.$"),
    ({**TWILIO, "TRANSFER_TO": "sip:orders@sip.example.com"}, "TRANSFER_TO must be"),
])
def test_a_wrong_value_stops_the_deployment(values, says):
    with pytest.raises(SystemExit, match=says):
        built(values)


@pytest.mark.parametrize(("region", "model"), [("eastus2", "gpt-realtime-2.1"),
                                               ("westus3", "gpt-realtime-2.1-datazone")])
def test_the_model_is_one_that_the_region_offers(region, model):
    assert built({**BROWSER, "AZURE_LOCATION": region})["model"]["id"] == model


def test_an_environment_can_have_its_own_name_and_model():
    agent = built({**BROWSER, "VOICE_AGENT_NAME": "staging-voice", "VOICE_MODEL": "gpt-realtime-2.1-mini"})
    assert (agent["name"], agent["model"]["id"]) == ("staging-voice", "gpt-realtime-2.1-mini")


def test_the_scenario_says_how_names_are_pronounced():
    voice = {"name": "a voice", "language": "en-US", "phrases": [],
             "pronounce": {"Fjällräven": "fyell raven", "A&B": "ay and bee"}}

    def spoken(voice):
        return yaml.safe_load(voice_agent.settings(voice, "a model"))["definitionOverlay"]["audio"]["output"]

    kind, file = spoken(voice)["custom_lexicon_url"].split(",")
    names = {name.text: said.text for name, said in ElementTree.fromstring(b64decode(file))}
    assert (kind, names) == ("data:application/pls+xml;base64", voice["pronounce"])
    assert "custom_lexicon_url" not in spoken({**voice, "pronounce": {}}), "Foundry refuses an empty one"


@pytest.mark.parametrize("persona", [
    "# Personality\n\nYou are Ava.\n\n# What callers want\n\nHelp.\n",
    "# Personality\n\nYou are Ava.\n\n# What callers want\n\nHelp.\n\n# Good to know\n",
    "# Personality\n\nA\n\n# What callers want\n\nB\n\n# Good to know\n\nC\n\n# Goal\n\nMake a sale.\n",
    "# Personality\n\nA\n\n# Personality\n\nA\n\n# What callers want\n\nB\n\n# Good to know\n\nC\n",
    "Be nice.\n\n# Personality\n\nA\n\n# What callers want\n\nB\n\n# Good to know\n\nC\n",
], ids=["missing", "empty", "not the scenario's", "twice", "text before"])
def test_a_scenario_writes_its_own_parts_of_the_prompt_and_no_others(persona):
    base = (voice_agent.AGENT / "base_instructions.md").read_text(encoding="utf-8")
    with pytest.raises(SystemExit, match="scenarios/mine/instructions.md needs these headings"):
        voice_agent.instructions(base, persona, "mine")


def test_the_file_azd_reads(tmp_path, monkeypatch):
    monkeypatch.setattr(voice_agent, "TARGET", tmp_path / ".azure" / "voice-agent.yaml")
    voice_agent.write({}, allow_missing=True)
    written = yaml.safe_load(voice_agent.TARGET.read_bytes())
    assert written["tools"][0]["server_url"].startswith("https://not-provisioned.invalid/")
    with pytest.raises(SystemExit):
        voice_agent.write({})
    voice_agent.write(BROWSER)
    assert yaml.safe_load(voice_agent.TARGET.read_bytes()) == built(scenario=voice_agent.active_scenarios()[0])


@pytest.fixture
def two(tmp_path, monkeypatch):
    """A call center for two businesses that don't even speak the same language. Returns their folder."""
    folder = shutil.copytree(voice_agent.SCENARIOS, tmp_path / "scenarios")
    pack = json.loads((folder / "insurance-claims" / "pack.json").read_text(encoding="utf-8"))
    pack["voice"] = {"name": "de-DE-Seraphina:DragonHDLatestNeural", "language": "de-DE",
                     "phrases": ["Selbstbeteiligung"], "pronounce": {"Contoso": "Kontoso"}}
    (folder / "insurance-claims" / "pack.json").write_text(json.dumps(pack), encoding="utf-8")
    (folder / "ACTIVE").write_text("retail-orders\ninsurance-claims\n")
    monkeypatch.setattr(voice_agent, "SCENARIOS", folder)
    monkeypatch.setattr(voice_agent, "TARGET", tmp_path / ".azure" / "voice-agent.yaml")
    return folder


@pytest.mark.parametrize(("first", "further"), [("retail-orders", "insurance-claims"),
                                                ("insurance-claims", "retail-orders")])
def test_a_further_assistant_is_the_one_that_azd_would_have_deployed(two, first, further):
    """azd only deploys the first. The others come from what Foundry then has, and never answer the phone."""
    made = voice_agent.like(in_foundry(built(TEAMS, first)), further, TEAMS)
    assert made == in_foundry(built(scenario=further))
    assert made["tools"][0]["server_url"] == f"https://ca-api.example/mcp/{further}"


def test_an_assistant_with_one_language_cannot_change_it(two):
    agent = built(scenario="insurance-claims")
    assert "language_detection" not in tool_names(agent) + agent["instructions"].split()
    assert "another language, offer an associate" in agent["instructions"]
    heard = agent["audio"]["input"]
    assert (heard["turnDetection"]["languages"], heard["transcription"]["language"]) == (["de-DE"], "de-DE")


def test_a_mistake_in_a_further_scenario_stops_before_anything_is_deployed(two, capsys):
    voice_agent.write(TWILIO)
    said = capsys.readouterr().out
    assert "retail-orders, insurance-claims" in said and "a phone number in Foundry for retail-orders" in said
    with pytest.raises(SystemExit, match="VOICE_AGENT_NAME names one voice agent"):
        voice_agent.write({**BROWSER, "VOICE_AGENT_NAME": "staging-voice"})
    (two / "insurance-claims" / "instructions.md").write_text("# Personality\n\nYou are Emma.\n")
    with pytest.raises(SystemExit, match="insurance-claims/instructions.md needs these headings"):
        voice_agent.write(BROWSER)
