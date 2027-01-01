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
    assert twilio.phone and twilio.phone_number == "+14255550100" and twilio.transfer_target
    assert not Config.from_env(to).transfer_target


def test_a_number_that_only_the_api_answers_is_shown_too():
    config = Config.from_env({"TELEPHONY_IDENTIFIER": " +14255550100 "})
    assert config.phone_number == "+14255550100" and not config.phone


def test_the_password_of_the_sip_account_stays_out_of_logs():
    config = Config.from_env({"SIP_ACCOUNT": "center@sip.example.com", "SIP_PASSWORD": "a secret, isn't it",
                              "SIP_DOMAINS": "SIP.example.com, phones.example.com", "SIP_RING_CLOSES_TICKETS": "True"})
    assert config.sip_password == "a secret, isn't it" and "a secret" not in repr(config)
    assert config.sip_domains == ("sip.example.com", "phones.example.com") and config.sip_ring_closes_tickets


TWILIO = {"TWILIO_ACCOUNT_SID": f"AC{'0a' * 16}", "TWILIO_API_KEY_SID": f"SK{'1b' * 16}",
          "TWILIO_API_KEY_SECRET": "a secret, isn't it", "TWILIO_NUMBER": "+14255550199"}


def test_people_are_called_from_the_number_that_callers_know():
    """Unless there's another one for it. And Twilio gets the app's own address, never one that a caller sends."""
    for other in ({"TELEPHONY_IDENTIFIER": "+14255550100"}, {"TWILIO_ACCOUNT_SID": "AC of another tool on this PC"}):
        assert not Config.from_env(other).calls_numbers
    line = {**TWILIO, "TWILIO_NUMBER": " ", "TELEPHONY_IDENTIFIER": "+14255550100"}
    config = Config.from_env({**HOSTED, **line, "CONTAINER_APP_ENV_DNS_SUFFIX": "blue.eastus2.azurecontainerapps.io"})
    assert config.calls_numbers and "a secret" not in repr(config)
    assert (config.twilio_number, config.address) == ("+14255550100", "ca-api.blue.eastus2.azurecontainerapps.io")
    assert Config.from_env({**line, "TWILIO_NUMBER": "+14255550199"}).twilio_number == "+14255550199"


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
    ({"SIP_ACCOUNT": "center"}, "SIP_ACCOUNT is 'center'. A SIP address looks like"),
    ({"SIP_ACCOUNT": "center@sip.example.com;transport=udp"}, "A SIP address looks like"),
    ({"SIP_ACCOUNT": "center@sip.example.com", "SIP_RING_ADDRESS": "+14255550123"}, "SIP_RING_ADDRESS is"),
    ({"SIP_ACCOUNT": "center@sip.example.com", "SIP_DOMAINS": "https://sip.example.com"}, "SIP_DOMAINS has"),
    ({"SIP_ACCOUNT": "center@sip.example.com", "SIP_PASSWORD": 'one"two'}, "can't have quotation marks"),
    ({"SIP_ACCOUNT": "center@sip.example.com", "SIP_PASSWORD": "one\ntwo"}, "line breaks"),
    ({"SIP_RING_ADDRESS": "desk@sip.example.com"}, "need SIP_ACCOUNT"),
    ({"SIP_RING_SECONDS": "90"}, "from 5 to 60"),
    ({"SIP_EXTENSION_DIGITS": "3"}, "one of: 0, 4, 5, 6"),  # that would be long enough for 911
    ({**TWILIO, "TWILIO_API_KEY_SECRET": ""}, "needs all three"),
    ({**TWILIO, "TWILIO_ACCOUNT_SID": TWILIO["TWILIO_API_KEY_SID"]}, "TWILIO_ACCOUNT_SID isn't right. It's AC and 32"),
    ({**TWILIO, "TWILIO_API_KEY_SID": "my key"}, "TWILIO_API_KEY_SID isn't right. It's SK and 32"),
    ({**TWILIO, "TWILIO_NUMBER": ""}, "TWILIO_NUMBER must be"),
    ({**TWILIO, "TWILIO_NUMBER": "425 555 0199"}, "TWILIO_NUMBER must be"),
])
def test_a_wrong_value_is_explained(changes, says):
    with pytest.raises(ConfigError, match=says):
        Config.from_env(changes)
