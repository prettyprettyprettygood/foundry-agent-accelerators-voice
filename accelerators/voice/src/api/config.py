"""Everything the app reads from its environment, checked once at startup.

A wrong or missing value stops the process with a sentence that says what to fix. That is easier to deal with than a
call that fails halfway. Standard library only, because scripts/hooks/voice_agent.py checks some of it before a
deployment.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field

FOUNDRY, SIMULATOR = "foundry", "simulator"
CONTAINER_APPS, NO_SIGN_IN = "container-apps", "none"
AUTHENTICATED, PUBLIC, OFF = "authenticated", "public", "off"
TEAMS_PHONE, TWILIO = "acs", "twilio"  # azd's names
TRANSFER_TARGET = "associates"  # what scripts/hooks/voice_agent.py calls the place in TRANSFER_TO
_TRUE, _FALSE = {"1", "true", "yes", "on"}, {"", "0", "false", "no", "off"}
_DOMAIN = re.compile(r"[a-z0-9-]+(\.[a-z0-9-]+)*", re.IGNORECASE)
_SIP_ADDRESS = re.compile(rf"(sip:)?[\w.!~*'()&=+$/-]+@{_DOMAIN.pattern}(:\d{{1,5}})?", re.IGNORECASE | re.ASCII)
_TWILIO = {"TWILIO_ACCOUNT_SID": "AC", "TWILIO_API_KEY_SID": "SK"}  # what these start with. 32 characters follow
_PHONE_NUMBER = re.compile(r"\+[1-9][0-9]{6,14}")
_INSIGHTS = re.compile(r"/subscriptions/[\w-]+/resourceGroups/[^/?#]+/providers/microsoft\.insights/components/[^/?#]+",
                       re.IGNORECASE)


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class Config:
    backend: str = SIMULATOR          # who answers: the Foundry voice agent, or the local stand-in
    project_endpoint: str = ""
    agent_name: str = ""
    sign_in: str = NO_SIGN_IN         # how associates, supervisors and callers prove who they are
    caller_access: str = AUTHENTICATED
    hosted: bool = False
    client_id: str = ""               # the managed identity
    tenant_id: str = ""
    mcp_audiences: tuple[str, ...] = ()
    mcp_callers: frozenset[str] = frozenset()  # object ids allowed to call the tools: the Foundry project's identity
    table_endpoint: str = ""
    forwarded: str = ""               # the name that a GitHub codespace gives this app in the browser
    phone: bool = False
    phone_number: str = ""
    transfer_target: str = ""
    sip_account: str = ""             # the call center's own address at a SIP service, to ring associates' phones
    sip_password: str = field(default="", repr=False)
    sip_domains: tuple[str, ...] = ()  # where those phones may be. Without any, at the same domain as the account
    sip_extension_digits: int = 0     # of phones whose name is a number. 0: a number isn't accepted as a name
    sip_ring_address: str = ""        # a phone that rings for every caller who needs a person
    sip_ring_seconds: int = 20
    sip_ring_closes_tickets: bool = False  # only for a contact center that keeps its own record of every caller
    twilio_account: str = ""          # to call associates on their phone numbers
    twilio_key: str = ""
    twilio_secret: str = field(default="", repr=False)
    twilio_number: str = ""           # ours, which people see when their phone rings
    address: str = ""                 # where Twilio finds this app on the internet
    demo: bool = True                 # sample callers, and the panel that shows tools and decisions
    retention_days: int = 30
    transcript_days: int = 0
    remembers_callers: bool = True    # what customers called about before counts on their next call
    scores_calls: bool = False        # a model reads calls afterwards, so callers have to know
    max_live_calls: int = 20
    max_ai_minutes: int = 20
    telemetry: str = field(default="", repr=False)
    insights: str = ""                # the Application Insights resource that has the voice agent's traces
    project_id: str = ""              # and the project that wrote them, because several can share the resource

    @classmethod
    def from_env(cls, env: Mapping[str, str] = os.environ) -> Config:
        endpoint = env.get("FOUNDRY_PROJECT_ENDPOINT", "").rstrip("/")
        hosted = bool(env.get("CONTAINER_APP_NAME"))
        phone = _choice(env, "TELEPHONY_PROVIDER", ("", TEAMS_PHONE, TWILIO), "")
        line = env.get("TELEPHONY_IDENTIFIER", "").strip()
        config = cls(
            backend=_choice(env, "VOICE_BACKEND", (FOUNDRY, SIMULATOR), FOUNDRY if endpoint else SIMULATOR),
            project_endpoint=endpoint,
            agent_name=env.get("VOICE_AGENT_NAME", ""),
            sign_in=_choice(env, "AUTH_MODE", (CONTAINER_APPS, NO_SIGN_IN), CONTAINER_APPS if hosted else NO_SIGN_IN),
            caller_access=_choice(env, "CALLER_ACCESS", (AUTHENTICATED, PUBLIC, OFF), AUTHENTICATED),
            hosted=hosted,
            client_id=env.get("AZURE_CLIENT_ID", ""),
            tenant_id=env.get("AZURE_TENANT_ID", ""),
            mcp_audiences=_list(env, "MCP_AUDIENCE"),
            mcp_callers=frozenset(_list(env, "MCP_CALLER_OBJECT_IDS")),
            table_endpoint=env.get("STORAGE_TABLE_ENDPOINT", ""),
            forwarded="" if hosted else _codespace(env),
            phone=bool(phone),
            phone_number=line if line.startswith("+") else "",  # for Teams Phone, it's an object ID
            transfer_target=TRANSFER_TARGET if phone and env.get("TRANSFER_TO", "").strip() else "",
            sip_account=env.get("SIP_ACCOUNT", "").strip(),
            sip_password=env.get("SIP_PASSWORD", ""),
            sip_domains=tuple(domain.lower() for domain in _list(env, "SIP_DOMAINS")),
            # Not three: then somebody could make the call center ring 911 or 112.
            sip_extension_digits=int(_choice(env, "SIP_EXTENSION_DIGITS", ("0", "4", "5", "6"), "0")),
            sip_ring_address=env.get("SIP_RING_ADDRESS", "").strip(),
            sip_ring_seconds=_number(env, "SIP_RING_SECONDS", 20, 5, 60),
            sip_ring_closes_tickets=_flag(env, "SIP_RING_CLOSES_TICKETS", False),
            twilio_account=env.get("TWILIO_ACCOUNT_SID", "").strip(),
            twilio_key=env.get("TWILIO_API_KEY_SID", "").strip(),
            twilio_secret=env.get("TWILIO_API_KEY_SECRET", "").strip(),
            twilio_number=env.get("TWILIO_NUMBER", "").strip() or (line if line.startswith("+") else ""),
            address=f"{env['CONTAINER_APP_NAME']}.{env.get('CONTAINER_APP_ENV_DNS_SUFFIX', '')}" if hosted else "",
            demo=_flag(env, "DEMO_MODE", True),
            retention_days=_number(env, "RETENTION_DAYS", 30, 1, 365),
            transcript_days=_number(env, "TRANSCRIPT_RETENTION_DAYS", 0, 0, 365),
            remembers_callers=_flag(env, "REMEMBER_CALLERS", True),
            scores_calls=_flag(env, "SCORE_CALLS", False),
            max_live_calls=_number(env, "MAX_LIVE_CALLS", 20, 1, 200),
            max_ai_minutes=_number(env, "MAX_AI_MINUTES", 20, 1, 55),
            telemetry=env.get("APPLICATIONINSIGHTS_CONNECTION_STRING", ""),
            insights=env.get("APPLICATIONINSIGHTS_RESOURCE_ID", "").strip(),
            project_id=env.get("AZURE_AI_PROJECT_ID", "").strip(),
        )
        config.check()
        return config

    def check(self) -> None:
        if self.backend == FOUNDRY and not self.project_endpoint:
            raise ConfigError("VOICE_BACKEND=foundry needs FOUNDRY_PROJECT_ENDPOINT, your Foundry project's endpoint.")
        if self.backend == FOUNDRY and not self.project_endpoint.startswith("https://"):
            raise ConfigError("FOUNDRY_PROJECT_ENDPOINT must start with https://.")
        if self.insights and not _INSIGHTS.fullmatch(self.insights):
            raise ConfigError("APPLICATIONINSIGHTS_RESOURCE_ID must be the resource ID of your Application Insights: "
                              "/subscriptions/.../resourceGroups/.../providers/microsoft.insights/components/...")
        if self.transcript_days > self.retention_days:
            raise ConfigError("TRANSCRIPT_RETENTION_DAYS can't be longer than RETENTION_DAYS, because a transcript is "
                              "deleted with its call.")
        self._check_sip()
        self._check_twilio()
        if not self.hosted:
            if self.table_endpoint:
                raise ConfigError("STORAGE_TABLE_ENDPOINT is for the API in Azure. On your own machine everything "
                                  "stays in memory, because this app would delete and change what it finds in a "
                                  "storage account by its own settings.")
            return
        if self.sign_in == NO_SIGN_IN:
            raise ConfigError("AUTH_MODE=none is for your own machine. Container Apps needs AUTH_MODE=container-apps.")
        if not (self.mcp_audiences and self.mcp_callers and self.tenant_id):
            raise ConfigError("Container Apps needs AZURE_TENANT_ID, MCP_AUDIENCE and MCP_CALLER_OBJECT_IDS, so that "
                              "only your Foundry project can call the tools.")

    def _check_sip(self) -> None:
        for name, address in (("SIP_ACCOUNT", self.sip_account), ("SIP_RING_ADDRESS", self.sip_ring_address)):
            if address and not _SIP_ADDRESS.fullmatch(address):
                raise ConfigError(f"{name} is {address!r}. A SIP address looks like callcenter@sip.example.com.")
        for domain in self.sip_domains:
            if not _DOMAIN.fullmatch(domain):
                raise ConfigError(f"SIP_DOMAINS has {domain!r}. Use names such as sip.example.com, with commas between "
                                  "them.")
        if not self.sip_account and (self.sip_password or self.sip_domains or self.sip_ring_address):
            raise ConfigError("The SIP settings need SIP_ACCOUNT, the call center's own address at your SIP service.")
        if set(self.sip_password) & {'"', "\\"} or not self.sip_password.isprintable():
            raise ConfigError("SIP_PASSWORD can't have quotation marks, backslashes or line breaks.")

    def _check_twilio(self) -> None:
        if not self.calls_numbers:
            return
        if not (self.twilio_account and self.twilio_key and self.twilio_secret):
            raise ConfigError("To call associates on their phone numbers, the app needs all three: TWILIO_ACCOUNT_SID, "
                              "TWILIO_API_KEY_SID and TWILIO_API_KEY_SECRET.")
        for (name, start), value in zip(_TWILIO.items(), (self.twilio_account, self.twilio_key), strict=True):
            if not re.fullmatch(f"{start}[0-9a-f]{{32}}", value):
                raise ConfigError(f"{name} isn't right. It's {start} and 32 more characters, in the Twilio Console.")
        if not _PHONE_NUMBER.fullmatch(self.twilio_number):
            raise ConfigError("TWILIO_NUMBER must be the Twilio number that associates see when their phone rings, "
                              "like +14255550100.")

    @property
    def calls_numbers(self) -> bool:
        """Whether callers can be forwarded to people's phone numbers. TWILIO_ACCOUNT_SID alone doesn't say so: Twilio's
        own tools use that name, so it can be set on anybody's machine."""
        return bool(self.twilio_key or self.twilio_secret)

    @property
    def local(self) -> bool:
        return self.sign_in == NO_SIGN_IN


def _codespace(env: Mapping[str, str]) -> str:
    name, domain = env.get("CODESPACE_NAME"), env.get("GITHUB_CODESPACES_PORT_FORWARDING_DOMAIN")
    return f"{name}-{env.get('PORT', '8000')}.{domain}".lower() if name and domain else ""


def _choice(env: Mapping[str, str], name: str, allowed: tuple[str, ...], default: str) -> str:
    value = env.get(name, "").strip().lower() or default
    if value not in allowed:
        raise ConfigError(f"{name} is {value!r}. Use one of: {', '.join(filter(None, allowed))}.")
    return value


def _flag(env: Mapping[str, str], name: str, default: bool) -> bool:
    if name not in env:
        return default
    value = env[name].strip().lower()
    if value not in _TRUE | _FALSE:
        raise ConfigError(f"{name} is {value!r}. Use true or false.")
    return value in _TRUE


def _number(env: Mapping[str, str], name: str, default: int, low: int, high: int) -> int:
    raw = env.get(name, "").strip() or str(default)
    if not raw.isdigit() or not low <= int(raw) <= high:
        raise ConfigError(f"{name} is {raw!r}. Use a whole number from {low} to {high}.")
    return int(raw)


def _list(env: Mapping[str, str], name: str) -> tuple[str, ...]:
    return tuple(part.strip() for part in env.get(name, "").split(",") if part.strip())
