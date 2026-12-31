"""The production path: our app, the official SDK, a TLS WebSocket, and tools called over MCP with a signed token."""

from __future__ import annotations

import asyncio
import base64
import json

import pytest
from conftest import KIM, SAM
from mcp.shared.exceptions import MCPError
from running import eventually, running
from stand_in import WITHOUT_TOOLS, WORD, gate, mcp_client, token, voice_service

from core import conversation, relay
from core.links import foundry


async def test_a_spoken_call_from_greeting_to_goodbye(tmp_path):
    async with voice_service(tmp_path) as (service, backend), running(backend=backend, gate=gate()) as center:
        service.tools_at = center.base
        caller = await center.call()
        call = await caller.until("call")
        assert "AI assistant" in await caller.hears()

        request = service.requests[0]
        assert request.headers["authorization"] == "Bearer token for https://ai.azure.com/.default"
        assert request.headers["sec-websocket-protocol"] == "realtime"

        await service.caller_says("Cancel my helmet order")
        assert "verify you" in await caller.hears()
        await service.caller_says("It's AW 1 0 4 2 7")
        await caller.until("keypad", open=True)
        await caller.send("code", code="482915")
        await caller.until("proposal", proposal__status="awaiting_confirmation")
        assert "Should I go ahead?" in await caller.hears()
        await service.caller_says("Yes, please.")
        done = await caller.until("proposal", proposal__status="executed")
        assert "cancelled" in await caller.hears()
        await service.caller_says("No, that's all, thanks")
        await caller.until("ended")

        detail = await center.ask(SAM, "GET", f"/api/supervisor/calls/{call['id']}")
        assert detail["call"]["ended_because"] == "finished"
        [action] = [entry for entry in detail["timeline"] if entry["event"] == "action_completed"]
        assert done["proposal"]["reference"] in str(action)
        assert "482915" not in str(service.received)


async def test_audio_reaches_the_other_side_unchanged(tmp_path):
    async with voice_service(tmp_path) as (service, backend), running(backend=backend, gate=gate()) as center:
        service.tools_at = center.base
        caller = await center.call()
        assert await caller.audio() == WORD
        await caller.connection.send_bytes(WORD)
        sent = await eventually(lambda: [e for e in service.received if e["type"] == "input_audio_buffer.append"])
        assert base64.b64decode(sent[0]["audio"]) == WORD


async def test_a_yes_does_not_count_while_the_question_is_stuck_on_a_slow_connection(tmp_path):
    """We sent it long ago, but the caller has only heard the start of it."""
    async with voice_service(tmp_path) as (service, backend), running(backend=backend, gate=gate()) as center:
        service.tools_at = center.base
        caller = await center.call()
        await caller.hears()
        await caller.verify()
        service.word = bytes(4800)  # a tenth of a second for each word from here on
        caller.plays = False
        await service.caller_says("Cancel my helmet order")
        question = await caller.hears()
        assert question.endswith("Should I go ahead?")
        await asyncio.sleep(len(question.split()) / 10)
        await service.caller_says("Yes, please.")
        rejected = await caller.until("behind", event__event="confirmation_rejected")
        assert rejected["event"]["detail"]["why"] == "early"
        assert await caller.hears() == question

        caller.plays = True
        await caller.send("played", samples=caller.samples)
        await service.caller_says("Yes, please.")
        await caller.until("proposal", proposal__status="executed")


async def test_an_associate_can_be_faster_than_the_voice_agent(tmp_path, monkeypatch):
    """The session is closed as soon as it opens. The service is slow to answer that, and the call goes on."""
    monkeypatch.setattr(relay, "CLOSING_SECONDS", 0.1)
    async with voice_service(tmp_path) as (service, backend), running(backend=backend, gate=gate()) as center:
        service.tools_at, service.goodbye_takes = center.base, 0.5
        service.picks_up.clear()
        caller, desk = await center.call(), await center.desk(KIM)
        await caller.send("person")
        await caller.until("status", stage="waiting")
        [ticket] = await center.ask(KIM, "GET", "/api/desk/queue")
        await center.ask(KIM, "POST", f"/api/desk/tickets/{ticket['id']}/claim")
        await desk.send("join", ticket=ticket["id"])
        await desk.until("joined")
        service.picks_up.set()
        await eventually(lambda: service.hung_up)
        await asyncio.sleep(0.1)
        await desk.send("text", text="Hi, this is Kim.")
        assert (await caller.until("caption", speaker="associate"))["text"] == "Hi, this is Kim."


async def test_a_refused_session_sends_the_caller_to_a_person_without_leaking_the_reference(tmp_path, caplog):
    async with voice_service(tmp_path) as (service, backend), running(backend=backend, gate=gate()) as center:
        service.tools_at, service.refuse_with = center.base, 403
        caller = await center.call()
        await caller.until("status", stage="waiting")
        [ticket] = await center.ask(KIM, "GET", "/api/desk/queue")
        assert ticket["reason"] == "technical_problem" and "HTTP 403" in ticket["summary"]
        reference = json.loads(service.requests[0].query["structured_inputs"])["call_ref"]
        assert reference and reference not in caplog.text + str(ticket)


async def test_a_session_without_our_tools_is_replaced_before_the_caller_hears_it(tmp_path, caplog):
    """For some hours in December 2026, Foundry started about half of all sessions like that."""
    async with voice_service(tmp_path) as (service, backend), running(backend=backend, gate=gate()) as center:
        service.tools_at, service.broken = center.base, [WITHOUT_TOOLS, WITHOUT_TOOLS]
        caller = await center.call()
        call = await caller.until("call")
        await caller.send("text", text="Cancel my helmet order")
        assert "AI assistant" in await caller.hears()
        assert "verify you" in await caller.hears(), "what they typed meanwhile isn't lost"
        assert len(service.requests) == 3 and await eventually(lambda: service.left == [1000, 1000])
        assert "I can't help" not in str(caller.seen) and not [m for m in caller.seen if m["type"] == "notice"]
        detail = await center.ask(SAM, "GET", f"/api/supervisor/calls/{call['id']}")
        assert detail["call"]["conversation_id"].startswith("sim_") and not detail["call"]["handoff"]
        reference = json.loads(service.requests[0].query["structured_inputs"])["call_ref"]
        assert "token that could not be resolved" in caplog.text and reference not in caplog.text


async def test_a_caller_does_not_wait_forever_for_a_session_with_our_tools(tmp_path):
    async with voice_service(tmp_path) as (service, backend), running(backend=backend, gate=gate()) as center:
        service.tools_at, service.broken = center.base, [WITHOUT_TOOLS] * 100
        caller = await center.call()
        assert "lost our assistant" in (await caller.until("notice", aloud=True))["text"]
        await caller.until("status", stage="waiting")
        [ticket] = await center.ask(KIM, "GET", "/api/desk/queue")
        assert ticket["reason"] == "technical_problem" and "couldn't load its tools" in ticket["summary"]
        assert len(service.requests) == foundry.SESSIONS


async def test_a_session_that_says_nothing_about_our_tools_gets_a_chance(tmp_path, monkeypatch):
    monkeypatch.setattr(foundry, "TOOLS_SECONDS", 0.3)
    monkeypatch.setattr(conversation, "TOOLS_SECONDS", 0.3)
    async with voice_service(tmp_path) as (service, backend), running(backend=backend, gate=gate()) as center:
        service.tools_at, service.broken = center.base, [[{"type": "session.created", "session": {}}]]
        caller = await center.call()
        await caller.send("text", text="Where is my order?")
        assert await eventually(lambda: "response.create" in [event["type"] for event in service.received])
        assert "Where is my order?" in str(service.received) and len(service.requests) == 1


async def test_a_caller_who_hangs_up_right_away_leaves_no_session_behind(tmp_path):
    """Its assistant would go on talking to nobody."""
    async with voice_service(tmp_path) as (service, backend), running(backend=backend, gate=gate()) as center:
        service.tools_at, service.broken = center.base, [[]]
        caller = await center.call()
        await eventually(lambda: service.requests)
        await caller.send("hang_up")
        assert await eventually(lambda: service.left == [1000])


async def test_only_the_foundry_project_can_call_the_tools():
    async with running(gate=gate()) as center:
        async with mcp_client(center.base, token()) as client:
            tools = {tool.name: tool for tool in (await client.list_tools()).tools}
            assert set(tools) >= {"begin_call", "verify_caller", "propose_action", "confirm_action"}
            assert tools["search_policy"].annotations.read_only_hint
            refused = await client.call_tool("lookup_records", {"call_ref": "not-a-call"})
            assert '"status": "refused"' in refused.content[0].text and not refused.is_error
        for bearer, status in ((None, 401), ("nonsense", 401), (token(oid="someone-else"), 403)):
            with pytest.raises((MCPError, ExceptionGroup)):
                async with mcp_client(center.base, bearer) as client:
                    await client.list_tools()
            headers = {"authorization": f"Bearer {bearer}"} if bearer else {}
            async with center.http.post(f"{center.base}/mcp", json={}, headers=headers) as response:
                assert response.status == status
