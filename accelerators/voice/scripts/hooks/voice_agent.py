"""Puts the voice agent's definition together and writes .azure/voice-agent.yaml, which azure.yaml points to.

    python scripts/hooks/voice_agent.py --show                    print the definition, with placeholders for what isn't
                                                                  deployed yet
    python scripts/hooks/voice_agent.py --show insurance-claims   the same for another scenario

It has three parts: how the assistant works (src/agent), the active scenario (voice, greeting and persona) and the azd
environment (where the tools are, the model, the phone line). azd reads the file before each of its steps and doesn't
replace variables in it, so azure.yaml runs this script first. Before the first deployment it writes placeholders, which
predeploy.py refuses to deploy.

azure.yaml can't have a service for each active scenario, so azd deploys the assistant of the first one. postdeploy.py
makes the others from it, with like().
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from base64 import b64encode
from collections.abc import Mapping
from copy import deepcopy
from string import Template
from textwrap import indent
from typing import Any
from xml.sax.saxutils import escape

from _common import ROOT, env, log, stop

sys.path.insert(0, str(ROOT / "src" / "api"))

from config import Config, ConfigError  # noqa: E402
from core.speech import listed  # noqa: E402

AGENT, SCENARIOS, TARGET = ROOT / "src" / "agent", ROOT / "scenarios", ROOT / ".azure" / "voice-agent.yaml"
MODEL = "gpt-realtime-2.1"
DATA_ZONE_ONLY = ("southcentralus", "westcentralus", "westus", "westus3")  # offer it as {MODEL}-datazone, and only so
PROMPT = ("Personality", "Environment", "Tone", "Goal", "What callers want", "Good to know", "Guardrails")
FROM_SCENARIO = ("Personality", "What callers want", "Good to know")
FROM_BASE = tuple(name for name in PROMPT if name not in FROM_SCENARIO)
TEAMS_PHONE, TWILIO = "acs", "twilio"  # azd's names
NUMBER = r"\+[1-9][0-9]{6,14}"
OBJECT_ID = r"[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}"
LOCALE = r"[a-z]{2,3}(-[A-Z][a-z]{3})?-([A-Z]{2,3}|[0-9]{3})(?=-)"  # at the start of an Azure voice's name
ONE_LANGUAGE = "If they would rather use another language, offer an associate."
MORE_LANGUAGES = (
    "You also speak {names}. When the caller speaks or asks for {it}, call language_detection without a word, then go "
    "on in that language and stay in it. Tools and system messages give you their sentences in English. Never say "
    "those, or \"Let me check.\", \"One moment.\" and \"Just a second.\", in English then. Translate them, with every "
    "amount, date and number: that's what \"word for word\" means in another language. For any other language, offer "
    "an associate. When you ask for one, say in the summary which language the caller speaks.")


def definition(scenario: str, values: Mapping[str, str], *, allow_missing: bool = False) -> str:
    """What azd deploys, as YAML with azd's names."""
    pack, line = _pack(scenario), phone_line(values)
    return "\n".join((
        f"# Written by scripts/hooks/voice_agent.py for {scenario}. Changes to this copy are lost.\n#",
        settings(pack["voice"], model(values)),
        f"name: {_json(agent_name(scenario, values))}\n",
        _block("greeting", greeting(pack)),
        _block("tools", tools(scenario, values, allow_missing=allow_missing)),
        *([_block("telephony", {"bindings": [line]})] if line else []),
        f"instructions: |-\n{indent(prompt(scenario), '  ')}\n"))


def like(first: Mapping[str, Any], scenario: str, values: Mapping[str, str]) -> dict[str, Any]:
    """The assistant of a further scenario: the first one as Foundry has it, with another voice, prompt and tools.

    It uses Foundry's names, which aren't always azd's. The phone line stays with the first one."""
    pack, made = _pack(scenario), deepcopy(dict(first))
    voice, hears, speaks = pack["voice"], made["audio"]["input"], made["audio"]["output"]
    made.update(greeting=greeting(pack), instructions=prompt(scenario),
                tools=tools(scenario, {**values, "TELEPHONY_PROVIDER": ""}))
    hears["turn_detection"]["languages"] = spoken(voice)
    hears["transcription"].update(language=",".join(spoken(voice)), phrase_list=voice["phrases"])
    locale = re.match(LOCALE, voice["name"])
    own = {"voice": voice["name"], "voice_locale": locale and locale[0],
           "custom_lexicon_url": lexicon(voice) if voice.get("pronounce") else None}
    made["audio"]["output"] = {key: value for key, value in {**speaks, **own}.items() if value is not None}
    return made


def agent_name(scenario: str, values: Mapping[str, str]) -> str:
    own = _value(values, "VOICE_AGENT_NAME")
    if own and len(active_scenarios()) > 1:
        stop("VOICE_AGENT_NAME names one voice agent, but every scenario needs its own. Clear it, or choose only one "
             "scenario: python scripts/select_scenario.py <name>")
    return own or _pack(scenario)["agentName"]


def _pack(scenario: str) -> dict[str, Any]:
    return json.loads((SCENARIOS / scenario / "pack.json").read_text(encoding="utf-8"))


def greeting(pack: Mapping[str, Any]) -> dict[str, str]:
    return {"type": "template", "text": pack["greeting"]}


def spoken(voice: Mapping[str, Any]) -> list[str]:
    """The languages to listen for. The first is the one the assistant starts in."""
    return [voice["language"], *voice.get("otherLanguages", {})]


def prompt(scenario: str) -> str:
    names = list(_pack(scenario)["voice"].get("otherLanguages", {}).values())
    others = (MORE_LANGUAGES.format(names=listed(names), it="one of them" if names[1:] else "it") if names
              else ONE_LANGUAGE)
    base = (AGENT / "base_instructions.md").read_text(encoding="utf-8").replace("${other_languages}", others)
    return instructions(base, (SCENARIOS / scenario / "instructions.md").read_text(encoding="utf-8"), scenario)


def settings(voice: Mapping[str, Any], model_name: str) -> str:
    text = (AGENT / "voice-agent.yaml").read_text(encoding="utf-8")
    if not voice.get("pronounce"):  # Foundry refuses an empty address
        text = re.sub(r"^.*\$\{lexicon\}.*\n", "", text, flags=re.MULTILINE)
    return Template(text).substitute(
        model=_json(model_name), voice=_json(voice["name"]), phrases=_json(voice["phrases"]),
        language=_json(",".join(spoken(voice))), languages=_json(spoken(voice)), lexicon=_json(lexicon(voice)))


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


def tools(scenario: str, values: Mapping[str, str], *, allow_missing: bool = False) -> list[dict[str, Any]]:
    url, connection = _value(values, "API_URL"), _value(values, "MCP_CONNECTION_NAME")
    if not (url and connection):
        if not allow_missing:
            stop("API_URL or MCP_CONNECTION_NAME isn't set, so the assistant would have no tools. Run azd provision.")
        url, connection = "https://not-provisioned.invalid", "not-provisioned"
    sets = json.loads((AGENT / "tools.json").read_text(encoding="utf-8"))
    chosen = sets["always"]
    chosen[0].update(server_url=f"{url.rstrip('/')}/mcp{path(scenario)}", project_connection_id=connection)
    main, *others = spoken(voice := _pack(scenario)["voice"])
    if others:
        switch = sets["languages"][0]
        switch["description"] = Template(switch["description"]).substitute(
            language=main.partition("-")[0], other_languages=listed(
                [f"{voice['otherLanguages'][locale]} ({locale.partition('-')[0]})" for locale in others], "or"))
        chosen += sets["languages"]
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
    if re.fullmatch(NUMBER, destination):
        return {"type": "phone_number", "value": destination}
    if provider == TEAMS_PHONE and re.fullmatch(OBJECT_ID, destination):
        return {"type": "teams", "value": destination}
    # Foundry takes a SIP address too, as a preview. But then it refuses every session without the preview's header, and
    # that's all calls from the browser.
    more = ", or the object ID of a Teams user or resource account" if provider == TEAMS_PHONE else ""
    stop(f"With TELEPHONY_PROVIDER={provider}, TRANSFER_TO must be a phone number like +14255550123{more}.")


def _value(values: Mapping[str, str], name: str) -> str:
    return values.get(name, "").strip()


def _json(value: Any, spaces: int | None = None) -> str:
    """JSON is valid YAML, so nothing in a value can break the file."""
    return json.dumps(value, ensure_ascii=False, indent=spaces)


def _block(key: str, value: Any) -> str:
    return f"{key}:\n{indent(_json(value, 2), '  ')}\n"


def keep_the_network(values: Mapping[str, str]) -> None:
    """Azure can't move the API into a virtual network later, or out of it, and would only say so after it closed the
    storage. The API would then run without its data."""
    there, wanted = (_value(values, f"{name}PRIVATE_NETWORKING").lower() == "true" for name in ("", "ENABLE_"))
    if _value(values, "API_URL") and there != wanted:
        how, back = ("with", "true") if there else ("without", "false")
        stop(f"This environment was created {how} private networking, and Azure can't change that later. Set it back "
             f"(azd env set ENABLE_PRIVATE_NETWORKING {back}), or start a new environment (azd env new <name>).")


def check_the_phones(values: Mapping[str, str]) -> None:
    """The API reads these settings when it starts. A mistake would only show after the deployment, as a new version
    that doesn't start. A password that's still a reference to a key vault is fine here."""
    try:
        Config.from_env({name: value for name, value in values.items()
                         if name.startswith(("SIP_", "TWILIO_")) or name == "TELEPHONY_IDENTIFIER"})
    except ConfigError as why:
        stop(str(why))


def active_scenarios() -> list[str]:
    """The scenarios that run, as src/api/core/pack.py reads them. The first one has the phone line."""
    return list(dict.fromkeys(re.split(r"[\s,]+", (SCENARIOS / "ACTIVE").read_text(encoding="utf-8").strip())))


def path(scenario: str) -> str:
    """Where a scenario is in the app: only several of them need a path of their own."""
    return f"/{scenario}" if len(active_scenarios()) > 1 else ""


def write(values: Mapping[str, str], *, allow_missing: bool = False) -> None:
    first, *others = active_scenarios()
    text = definition(first, values, allow_missing=allow_missing)
    for scenario in others:
        definition(scenario, values, allow_missing=True)  # only to find a mistake before anything is deployed
    TARGET.parent.mkdir(exist_ok=True)
    draft = TARGET.with_suffix(".new")
    draft.write_bytes(text.encode())
    draft.replace(TARGET)  # azd may be reading the file while it packages and provisions at the same time
    number = "no phone number in Foundry"
    if phone_line(values):
        number = "a phone number in Foundry" + (f" for {first}" if others else "")
    log(f"voice agent{'s' if others else ''}: {', '.join([first, *others])}, {model(values)}, {number}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--show", nargs="?", const=active_scenarios()[0], metavar="scenario",
                        choices=sorted(file.parent.name for file in SCENARIOS.glob("*/pack.json")),
                        help="print the definition instead of writing it, of the first active scenario or this one")
    show = parser.parse_args().show
    if show:
        sys.stdout.reconfigure(encoding="utf-8")
        print(definition(show, env(), allow_missing=True), end="")
    else:
        values = env()
        keep_the_network(values)
        check_the_phones(values)
        write(values, allow_missing=True)


if __name__ == "__main__":
    main()
