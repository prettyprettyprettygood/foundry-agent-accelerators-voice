"""Everything the app reads from its environment, checked once at startup.

A wrong or missing value stops the process with a sentence that says what to fix. That is easier to deal with than a
call that fails halfway.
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
    demo: bool = True                 # sample callers, and the panel that shows tools and decisions
    retention_days: int = 30
    transcript_days: int = 0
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
            phone_number=env.get("TELEPHONY_IDENTIFIER", "").strip() if phone == TWILIO else "",  # Teams: an object id
            # Foundry's transfer tool works on Teams Phone only. Elsewhere associates call people back.
            transfer_target=TRANSFER_TARGET if phone == TEAMS_PHONE and env.get("TRANSFER_TO", "").strip() else "",
            demo=_flag(env, "DEMO_MODE", True),
            retention_days=_number(env, "RETENTION_DAYS", 30, 1, 365),
            transcript_days=_number(env, "TRANSCRIPT_RETENTION_DAYS", 0, 0, 365),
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
