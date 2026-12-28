"""Puts the voice agent's definition together and writes .azure/voice-agent.yaml, which azure.yaml points to.

    python scripts/hooks/voice_agent.py --show    print the definition, with placeholders for what isn't deployed yet

It has three parts: how the assistant works (src/agent), the active scenario (voice, greeting and persona) and the azd
environment (where the tools are, the model, the phone line). azd reads the file before each of its steps and doesn't
replace variables in it, so azure.yaml runs this script first. Before the first deployment it writes placeholders, which
predeploy.py refuses to deploy.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from base64 import b64encode
from collections.abc import Mapping
from string import Template
from textwrap import indent
from typing import Any
from xml.sax.saxutils import escape

from _common import ROOT, env, log, stop

AGENT, SCENARIOS, TARGET = ROOT / "src" / "agent", ROOT / "scenarios", ROOT / ".azure" / "voice-agent.yaml"
MODEL = "gpt-realtime-2.1"
DATA_ZONE_ONLY = ("southcentralus", "westcentralus", "westus", "westus3")  # offer it as {MODEL}-datazone, and only so
PROMPT = ("Personality", "Environment", "Tone", "Goal", "What callers want", "Good to know", "Guardrails")
FROM_SCENARIO = ("Personality", "What callers want", "Good to know")
FROM_BASE = tuple(name for name in PROMPT if name not in FROM_SCENARIO)
TEAMS_PHONE, TWILIO = "acs", "twilio"  # azd's names
NUMBER = r"\+[1-9][0-9]{6,14}"
OBJECT_ID = r"[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}"


def definition(scenario: str, values: Mapping[str, str], *, allow_missing: bool = False) -> str:
    folder = SCENARIOS / scenario
    pack = json.loads((folder / "pack.json").read_text(encoding="utf-8"))
    prompt = instructions((AGENT / "base_instructions.md").read_text(encoding="utf-8"),
                          (folder / "instructions.md").read_text(encoding="utf-8"), scenario)
    greeting = {"type": "template", "text": pack["greeting"]}
    line = phone_line(values)
    return "\n".join((
        f"# Written by scripts/hooks/voice_agent.py for {scenario}. Changes to this copy are lost.\n#",
        settings(pack["voice"], model(values)),
        f"name: {_json(agent_name(scenario, values))}\n",
        _block("greeting", greeting),
        _block("tools", tools(values, allow_missing=allow_missing)),
        *([_block("telephony", {"bindings": [line]})] if line else []),
        f"instructions: |-\n{indent(prompt, '  ')}\n"))


def agent_name(scenario: str, values: Mapping[str, str]) -> str:
    pack = json.loads((SCENARIOS / scenario / "pack.json").read_text(encoding="utf-8"))
    return _value(values, "VOICE_AGENT_NAME") or pack["agentName"]


def settings(voice: Mapping[str, Any], model_name: str) -> str:
    text = (AGENT / "voice-agent.yaml").read_text(encoding="utf-8")
    if not voice.get("pronounce"):  # Foundry refuses an empty address
        text = re.sub(r"^.*\$\{lexicon\}.*\n", "", text, flags=re.MULTILINE)
    return Template(text).substitute(
        model=_json(model_name), voice=_json(voice["name"]), phrases=_json(voice["phrases"]),
        language=_json(voice["language"]), languages=_json([voice["language"]]), lexicon=_json(lexicon(voice)))


def lexicon(voice: Mapping[str, Any]) -> str:
    """A pronunciation list for Azure Speech, with the whole file in its address, so that nobody has to host it."""
    names = "".join(f"<lexeme><grapheme>{escape(name)}</grapheme><alias>{escape(said)}</alias></lexeme>"
                    for name, said in voice.get("pronounce", {}).items())
    file = ('<lexicon version="1.0" xmlns="http://www.w3.org/2005/01/pronunciation-lexicon" alphabet="ipa" '
            f'xml:lang="{voice["language"]}">{names}</lexicon>')
    return f"data:application/pls+xml;base64,{b64encode(file.encode()).decode()}"


def model(values: Mapping[str, str]) -> str:
    offered = f"{MODEL}-datazone" if _value(values, "AZURE_LOCATION") in DATA_ZONE_ONLY else MODEL
    name = _value(values, "VOICE_MODEL") or offered
    if "realtime" not in name:
        stop(f"VOICE_MODEL is {name}. The assistant needs a speech-to-speech model, such as {MODEL}. "
             "docs/customization.md explains how to use a text model instead.")
    return name


def instructions(base: str, persona: str, scenario: str) -> str:
    """One prompt, in the order Foundry recommends."""
    found = {**_sections(base, "src/agent/base_instructions.md", FROM_BASE),
             **_sections(persona, f"scenarios/{scenario}/instructions.md", FROM_SCENARIO)}
    return "\n\n".join(f"# {name}\n\n{found[name]}" for name in PROMPT)


def _sections(text: str, source: str, expected: tuple[str, ...]) -> dict[str, str]:
    before, *parts = re.split(r"^# (.+)$", text, flags=re.MULTILINE)
    names, bodies = parts[::2], [body.strip() for body in parts[1::2]]
    if before.strip() or sorted(names) != sorted(expected) or not all(bodies):
        stop(f"{source} needs these headings, each once and with text: {', '.join('# ' + name for name in expected)}")
    return dict(zip(names, bodies, strict=True))


def tools(values: Mapping[str, str], *, allow_missing: bool = False) -> list[dict[str, Any]]:
    url, connection = _value(values, "API_URL"), _value(values, "MCP_CONNECTION_NAME")
    if not (url and connection):
        if not allow_missing:
            stop("API_URL or MCP_CONNECTION_NAME isn't set, so the assistant would have no tools. Run azd provision.")
        url, connection = "https://not-provisioned.invalid", "not-provisioned"
    sets = json.loads((AGENT / "tools.json").read_text(encoding="utf-8"))
    chosen = sets["always"]
    chosen[0].update(server_url=f"{url.rstrip('/')}/mcp", project_connection_id=connection)
    if phone_line(values):
        chosen += sets["phone"]
    destination = transfer_destination(values)
    if destination:
        sets["transfer"][0]["targets"][0]["destinations"] = [destination]
        chosen += sets["transfer"]
    return chosen


def phone_line(values: Mapping[str, str]) -> dict[str, str] | None:
    """The number the assistant answers. None when it only takes calls in the browser."""
    provider = _value(values, "TELEPHONY_PROVIDER")
    if not provider:
        return None
    forms = {TEAMS_PHONE: (f"28:orgid:{OBJECT_ID}", "the Teams Phone resource account, like 28:orgid:<object ID>"),
             TWILIO: (NUMBER, "the phone number, like +14255550100")}
    if provider not in forms:
        stop(f"TELEPHONY_PROVIDER is {provider}. Use {TEAMS_PHONE} for Teams Phone, or {TWILIO}.")
    identifier, connection = _value(values, "TELEPHONY_IDENTIFIER"), _value(values, "TELEPHONY_CONNECTION")
    form, meaning = forms[provider]
    if not re.fullmatch(form, identifier):
        stop(f"With TELEPHONY_PROVIDER={provider}, TELEPHONY_IDENTIFIER must be {meaning}.")
    if not connection:
        stop("TELEPHONY_CONNECTION must be the name of the Foundry project's connection to your phone provider. "
             "See docs/telephony.md.")
    return {"provider": provider, "identifier": identifier, "connection": connection}


def transfer_destination(values: Mapping[str, str]) -> dict[str, str] | None:
    """Who takes over a phone call. Without one, the assistant promises a callback."""
    destination, provider = _value(values, "TRANSFER_TO"), _value(values, "TELEPHONY_PROVIDER")
    if not (destination and provider):
        return None
    if provider != TEAMS_PHONE:
        stop(f"TRANSFER_TO needs Teams Phone (TELEPHONY_PROVIDER={TEAMS_PHONE}): Foundry's transfer tool doesn't work "
             "with other providers. Clear it, and associates call people back instead.")
    if re.fullmatch(NUMBER, destination):
        return {"type": "phone_number", "value": destination}
    if re.fullmatch(OBJECT_ID, destination):
        return {"type": "teams", "value": destination}
    stop("TRANSFER_TO must be a phone number like +14255550123, or the object ID of a Teams user or resource account.")


def _value(values: Mapping[str, str], name: str) -> str:
    return values.get(name, "").strip()


def _json(value: Any, spaces: int | None = None) -> str:
    """JSON is valid YAML, so nothing in a value can break the file."""
    return json.dumps(value, ensure_ascii=False, indent=spaces)


def _block(key: str, value: Any) -> str:
    return f"{key}:\n{indent(_json(value, 2), '  ')}\n"


def active_scenario() -> str:
    return (SCENARIOS / "ACTIVE").read_text(encoding="utf-8").strip()


def write(values: Mapping[str, str], *, allow_missing: bool = False) -> None:
    scenario = active_scenario()
    text = definition(scenario, values, allow_missing=allow_missing)
    TARGET.parent.mkdir(exist_ok=True)
    draft = TARGET.with_suffix(".new")
    draft.write_bytes(text.encode())
    draft.replace(TARGET)  # azd may be reading the file while it packages and provisions at the same time
    log(f"voice agent: {scenario}, {model(values)}, {'browser and phone' if phone_line(values) else 'browser only'}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--show", action="store_true", help="print the definition instead of writing it")
    if parser.parse_args().show:
        sys.stdout.reconfigure(encoding="utf-8")
        print(definition(active_scenario(), env(), allow_missing=True), end="")
    else:
        write(env(), allow_missing=True)


if __name__ == "__main__":
    main()
