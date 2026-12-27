"""Startup configuration: a wrong value stops the app with a sentence that says what to fix."""

from __future__ import annotations

import pytest

from config import AUTHENTICATED, CONTAINER_APPS, FOUNDRY, SIMULATOR, Config, ConfigError

HOSTED = {"CONTAINER_APP_NAME": "ca-api", "FOUNDRY_PROJECT_ENDPOINT": "https://ai.services.ai.azure.com/api/projects/p",
          "AZURE_TENANT_ID": "t", "MCP_AUDIENCE": "a, api://a", "MCP_CALLER_OBJECT_IDS": "o",
          "STORAGE_TABLE_ENDPOINT": "https://st.table.core.windows.net/"}


def test_nothing_set_is_a_developers_machine():
    config = Config.from_env({})
    assert config.local and config.backend == SIMULATOR and config.demo and config.transcript_days == 0


def test_in_container_apps_everyone_signs_in():
    config = Config.from_env(HOSTED)
    assert (config.backend, config.sign_in, config.caller_access) == (FOUNDRY, CONTAINER_APPS, AUTHENTICATED)
    assert not config.local and config.mcp_audiences == ("a", "api://a") and config.mcp_callers == {"o"}
    assert config.table_endpoint == HOSTED["STORAGE_TABLE_ENDPOINT"]


def test_calls_are_transferred_only_where_there_is_a_phone():
    to = {"TRANSFER_TO": "+14255550123"}
    teams = Config.from_env({**to, "TELEPHONY_PROVIDER": "acs",
                             "TELEPHONY_IDENTIFIER": "28:orgid:aaaaaaaa-0000-0000-0000-000000000000"})
    assert teams.phone and teams.transfer_target
    assert not teams.phone_number, "an object id isn't a number people can call"
    twilio = Config.from_env({**to, "TELEPHONY_PROVIDER": "twilio", "TELEPHONY_IDENTIFIER": "+14255550100"})
    assert twilio.phone and twilio.phone_number == "+14255550100"
    assert not twilio.transfer_target, "Foundry's transfer tool works on Teams Phone only"
    assert not Config.from_env(to).transfer_target


@pytest.mark.parametrize(("changes", "says"), [
    ({**HOSTED, "AUTH_MODE": "none"}, "AUTH_MODE=none is for your own machine"),
    ({**HOSTED, "MCP_CALLER_OBJECT_IDS": " , "}, "MCP_CALLER_OBJECT_IDS"),
    ({**HOSTED, "MCP_AUDIENCE": ""}, "MCP_AUDIENCE"),
    ({**HOSTED, "AZURE_TENANT_ID": ""}, "AZURE_TENANT_ID"),
    ({"STORAGE_TABLE_ENDPOINT": HOSTED["STORAGE_TABLE_ENDPOINT"]}, "delete and change what it finds"),
    ({"VOICE_BACKEND": "foundry"}, "FOUNDRY_PROJECT_ENDPOINT"),
    ({"FOUNDRY_PROJECT_ENDPOINT": "http://somewhere"}, "https://"),
    ({"CALLER_ACCESS": "everyone"}, "authenticated, public, off"),
    ({"TELEPHONY_PROVIDER": "teams"}, "one of: acs, twilio"),
    ({"DEMO_MODE": "maybe"}, "true or false"),
    ({"MAX_AI_MINUTES": "90"}, "from 1 to 55"),
    ({"RETENTION_DAYS": "7", "TRANSCRIPT_RETENTION_DAYS": "30"}, "can't be longer than RETENTION_DAYS"),
    ({"APPLICATIONINSIGHTS_RESOURCE_ID": "InstrumentationKey=0"}, "providers/microsoft.insights/components"),
])
def test_a_wrong_value_is_explained(changes, says):
    with pytest.raises(ConfigError, match=says):
        Config.from_env(changes)
