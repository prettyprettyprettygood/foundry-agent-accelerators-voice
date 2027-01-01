"""Whole calls through the real server: a caller's page, the desk, and the voice agent's stand-in."""

from __future__ import annotations

import asyncio
import json
import threading
from copy import copy
from functools import partial

import aiohttp
import pytest
from conftest import KIM, LEE, SAM
from running import SILENCE, eventually, running
from shaky import Shaky

from core import conversation, relay, switchboard, turns
from core.handoff import KEEP_TALKING
from core.line import CONNECT_AGAIN
from core.links import LinkError
from core.links.dialogue import Dialogue
from core.links.simulator import Simulator, SimulatorLink
from core.relay import Patience

DOT = "\u2022"


async def waiting_ticket(center) -> dict:
    return next(t for t in await center.ask(KIM, "GET", "/api/desk/queue") if t["status"] == "waiting")


async def claimed(center, user=KIM) -> dict:
    ticket = await waiting_ticket(center)
    return await center.ask(user, "POST", f"/api/desk/tickets/{ticket['id']}/claim")


async def audit(center, call_id: str) -> list[str]:
    detail = await center.ask(SAM, "GET", f"/api/supervisor/calls/{call_id}")
    return [entry["event"] for entry in detail["timeline"]]


async def ended_because(center, call_id: str) -> str:
    return (await center.ask(SAM, "GET", f"/api/supervisor/calls/{call_id}"))["call"]["ended_because"]


# ---- the assistant's part --------------------------------------------------------------------------------------------

async def test_a_caller_verifies_agrees_and_hangs_up():
    async with running() as center:
        caller = await center.call()
        call = await caller.until("call")
        assert "AI assistant" in await caller.hears()
        assert "verify you" in await caller.says("Cancel my helmet order")
        assert "Should I go ahead?" in await caller.verify()
        await caller.send("text", text="Yes, please.")
        await caller.until("proposal", proposal__status="executed")
        assert "cancelled" in await caller.hears()
        await caller.send("hang_up")
        assert (await caller.until("ended"))["call_back"] is False
        assert await caller.closed() == 1000
        assert await ended_because(center, call["id"]) == "caller hung up"


@pytest.mark.parametrize("seen", [None, {"id": "a1"}])
async def test_a_typed_yes_without_the_line_it_answers_is_asked_again(seen):
    async with running() as center:
        caller = await center.call()
        await caller.hears()
        await caller.says("Cancel my helmet order")
        question = await caller.verify()
        await caller.send("text", text="Yes, please.", seen=seen)
        assert question.endswith(await caller.hears())
        assert not any(message.get("proposal", {}).get("status") == "executed" for message in caller.seen)
        await caller.send("text", text="Yes, please.")
        await caller.until("proposal", proposal__status="executed")


async def test_a_wrong_code_can_be_corrected_and_never_shows_up():
    async with running(transcript_days=1) as center:
        caller = await center.call()
        call = await caller.until("call")
        await caller.hears()
        await caller.says("Cancel my helmet order")
        await caller.send("text", text="AW-10427")
        await caller.until("keypad", open=True)
        await caller.send("code", code="593017")
        assert (await caller.until("keypad", open=True, attempts_left=2))["error"]
        await caller.send("code", code="482915")
        await caller.until("keypad", open=False)
        await caller.hears()
        everything = json.dumps([caller.seen, await center.ask(SAM, "GET", f"/api/supervisor/calls/{call['id']}")])
        assert "593017" not in everything and "482915" not in everything


async def test_long_numbers_are_hidden_from_everybody_unless_we_gave_them_out():
    async with running() as center:
        caller = await center.call()
        call = await caller.until("call")
        await caller.hears()
        await caller.send("text", text="My order is SO-7339124 and my card is 4111 1111 1111 1111.")
        hidden = (await caller.until("caption", speaker="caller", final=True))["text"]
        assert hidden == "My order is SO-" + DOT * 7 + " and my card is " + DOT * 16 + "."
        center.engine.calls.log(call["id"], "ai", "records_read", records=["SO-7339124"])
        await caller.until("behind", event__event="records_read")
        await caller.send("text", text="My order is SO-7339124.")
        assert (await caller.until("caption", speaker="caller", final=True))["text"] == "My order is SO-7339124."


async def test_what_the_assistant_found_out_and_what_an_associate_types_stays_readable():
    async with running() as center:
        caller, desk = await center.call(), await center.desk(KIM)
        await caller.send("person")
        await caller.until("status", stage="waiting")
        await desk.send("join", ticket=(await claimed(center))["id"])
        await desk.until("joined")
        await desk.send("text", text="You can also call us at 425 555 0123.")
        assert (await caller.until("caption", speaker="associate"))["text"] == "You can also call us at 425 555 0123."
        caller = await center.call()
        call = await caller.until("call")
        await caller.hears()
        center.center.board.services.hub.publish({
            "type": "tool", "call_id": call["id"], "tool": "lookup_records", "status": "ok", "milliseconds": 1,
            "arguments": {}, "result": {"records": [{"facts": {"tracking number": "94001000 00000000"}}]}})
        await caller.until("behind", event__tool="lookup_records")
        await caller.send("text", text="Is that 9400100000000000, and my card 4111 1111 1111 1111?")
        shown = (await caller.until("caption", speaker="caller", final=True))["text"]
        assert shown == f"Is that 9400100000000000, and my card {DOT * 16}?"


async def test_the_number_of_an_earlier_request_stays_readable(monkeypatch):
    async with running() as center:
        before = [{"when": "yesterday at 5 AM", "requests": ["Cancel order, SO-7339124: done"]}]
        monkeypatch.setattr(center.engine.memory, "tell", lambda *_: before)
        caller = await center.call()
        await caller.hears()
        for shown in ("SO-" + DOT * 7, "SO-7339124"):  # before we knew who they are, and after
            await caller.send("text", text="It's about SO-7339124.")
            assert (await caller.until("caption", speaker="caller", final=True))["text"] == f"It's about {shown}."
            if DOT in shown:
                await caller.verify()


@pytest.mark.parametrize("on", [True, False])
async def test_the_assistant_knows_about_the_last_call_unless_that_is_off(on):
    async with running(remembers_callers=on) as center:
        answers = []
        for _ in range(2):
            caller = await center.call()
            await caller.hears()
            await caller.says("Where is order SO-48215?")
            answers.append(await caller.verify())
            await caller.send("hang_up")
            await caller.closed()
            if on:
                await eventually(lambda: center.engine.calls.of_customer("AW-10427"))
        assert ["you called about it" in answer for answer in answers] == [False, on]


async def test_the_buttons_on_the_card_agree_and_decline():
    async with running() as center:
        caller = await center.call()
        await caller.hears()
        await caller.says("Cancel my helmet order")
        await caller.verify()
        proposal = next(m["proposal"] for m in caller.seen if m["type"] == "proposal")
        await caller.send("decline", proposal_id=proposal["id"])
        await caller.until("proposal", proposal__status="declined")
        await caller.hears()
        await caller.says("Cancel my helmet order")
        second = [m["proposal"] for m in caller.seen if m["type"] == "proposal"][-1]
        assert second["id"] != proposal["id"]
        await caller.send("confirm", proposal_id=second["id"])
        await caller.until("proposal", proposal__status="executed")


async def test_a_page_hears_about_a_no_that_the_assistant_did_not_report(monkeypatch):
    async def leaves_it_at_that(*_):
        return "No problem."
    monkeypatch.setattr(Dialogue, "_take_decision", leaves_it_at_that)
    async with running() as center:
        caller = await center.call()
        await caller.hears()
        await caller.says("Cancel my helmet order")
        await caller.verify()
        await caller.says("No, I'll keep it.")
        await caller.send("hang_up")
        await caller.until("proposal", proposal__status="declined")
        await caller.until("ended")


class SlowToPickUp(Simulator):
    def __init__(self, picks_up, *rest, **options):
        super().__init__(*rest, **options)
        self._picks_up = picks_up

    async def connect(self, call_ref):
        await self._picks_up.wait()
        return await super().connect(call_ref)


async def test_a_caller_does_not_have_to_wait_for_the_assistant_to_pick_up():
    picks_up = asyncio.Event()
    async with running(backend=partial(SlowToPickUp, picks_up, pace=0)) as center:
        caller = await center.call()
        await caller.send("text", text="What's your return policy?")
        await caller.until("caption", speaker="caller")
        await caller.send("person")
        await caller.until("status", stage="waiting", assistant=False)
        picks_up.set()
        await caller.until("status", stage="waiting", assistant=True)
        assert "AI assistant" in await caller.hears(), "the greeting is played in full"
        answer = await caller.hears()
        assert "within 30 days" in answer and "An associate is on the way" in answer


async def test_the_assistant_hangs_up_after_goodbye():
    async with running() as center:
        caller = await center.call()
        call = await caller.until("call")
        await caller.hears()
        await caller.says("What's your return policy?")
        assert "Goodbye" in await caller.says("No, that's all")
        await caller.until("ended")
        assert await ended_because(center, call["id"]) == "finished"


@pytest.fixture
def waits_after_goodbye(monkeypatch):
    """What gpt-realtime-2.1 does: it doesn't speak and hang up in one answer."""
    monkeypatch.setattr(Dialogue, "over", property(lambda self: False, lambda self, over: None), raising=False)


async def test_we_hang_up_after_a_goodbye_unless_the_caller_goes_on(waits_after_goodbye):
    async with running(patience=Patience(wrapped_up=0.5)) as center:
        caller = await center.call()
        call = await caller.until("call")
        await caller.hears()
        await caller.says("What's your return policy?")
        assert "Goodbye" in await caller.says("No, that's all")
        assert "within 30 days" in await caller.says("Wait, what's your return policy again?")
        with pytest.raises(AssertionError):
            await caller.until("ended", seconds=1)
        assert "Goodbye" in await caller.says("No, that's all")
        await caller.until("ended", seconds=2)
        assert await ended_because(center, call["id"]) == "finished"


@pytest.mark.parametrize("goes_on", [False, True])
async def test_the_assistant_may_ask_whether_to_hang_up_right_after_its_goodbye(waits_after_goodbye, goes_on):
    """It only hears back when the caller has been silent for a while. We don't wait for that, and nor does a caller who
    has another question."""
    silence = threading.Event()
    async with running(patience=Patience(wrapped_up=0.5)) as center:
        center.engine._pause = lambda seconds: silence.wait(10)
        caller = await center.call()
        call = await caller.until("call")
        await caller.hears()
        await caller.says("What's your return policy?")
        assert "Goodbye" in await caller.says("No, that's all")
        assistant = center.center.board.calls[call["id"]]._conversation._link
        asking = asyncio.create_task(assistant._use_tool("wait_after_goodbye"))
        if goes_on:
            assert "within 30 days" in await caller.says("Wait, what's your return policy again?")
        else:
            await caller.until("ended", seconds=2)
            assert await ended_because(center, call["id"]) == "finished"
        assert not asking.done()
        silence.set()
        assert (await asking)["status"] == ("still_on" if goes_on else "waited")
        if goes_on:
            with pytest.raises(AssertionError):
                await caller.until("ended", seconds=1)
            assert "Goodbye" in await caller.says("No, that's all")
            await caller.until("ended", seconds=2)


@pytest.mark.parametrize("asks", [1, 2])
async def test_the_line_closes_when_the_caller_had_time_to_answer_the_goodbye(waits_after_goodbye, monkeypatch, asks):
    """Whatever the assistant makes of that. If it asks again and again, any of our answers will do."""
    monkeypatch.setattr(conversation, "PARTING_SECONDS", 0.2)
    async with running(patience=Patience(wrapped_up=60)) as center:
        center.engine._pause = lambda seconds: None
        caller = await center.call()
        call = await caller.until("call")
        await caller.hears()
        await caller.says("What's your return policy?")
        assert "Goodbye" in await caller.says("No, that's all")
        assistant = center.center.board.calls[call["id"]]._conversation._link
        if asks == 2:  # the relay didn't get to hear about the first time
            center.engine.wait_after_goodbye(assistant._ref)
        assert (await assistant._use_tool("wait_after_goodbye"))["status"] == ("waited", "already_waited")[asks - 1]
        await caller.until("ended", seconds=2)
        assert await ended_because(center, call["id"]) == "finished"


@pytest.mark.parametrize(("bye", "answered"), [("Thanks, bye", False), ("Until next time, my friend", True)])
async def test_a_caller_who_answers_the_goodbye_gets_to_hang_up_and_not_an_associate(
        waits_after_goodbye, monkeypatch, bye, answered):
    """The model asks for one to hang up. A goodbye that we don't recognize still gets that far, but no further."""
    async def confused(self, said):
        return (await self._tool("request_handoff", reason="caller_request", summary="Said goodbye."))["say"]
    monkeypatch.setattr(conversation, "PARTING_SECONDS", 0.2)
    async with running(patience=Patience(wrapped_up=0.5)) as center:
        caller = await center.call()
        call = await caller.until("call")
        await caller.hears()
        await caller.says("What's your return policy?")
        assert "Goodbye" in await caller.says("No, that's all")
        monkeypatch.setattr(Dialogue, "hear", confused)
        await caller.send("text", text=bye)
        await caller.until("ended", seconds=2)
        assert ("One moment." in [message.get("text") for message in caller.seen]) == answered
        assert await ended_because(center, call["id"]) == "finished"
        assert await center.ask(KIM, "GET", "/api/desk/queue") == []


async def test_a_second_record_of_a_browser_call_is_closed(monkeypatch):
    """The model has the call's reference from the start, and asks for one all the same."""
    async def forgetful(self, said):
        await self._tool("begin_call", call_ref="none")
        return "Sorry, where were we?"
    monkeypatch.setattr(Dialogue, "hear", forgetful)
    async with running() as center:
        caller = await center.call()
        call = await caller.until("call")
        await caller.hears()
        await caller.says("Cancel my helmet order")
        calls = center.engine.calls
        await eventually(lambda: "stray_call_closed" in [entry["event"] for entry in calls.audit(call["id"])])
        assert calls.get(call["id"])["status"] == "active"
        assert sorted(one["ended_because"] or "" for one in calls.recent(24)) == ["", "duplicate"]


async def test_a_goodbye_is_not_a_new_wish(waits_after_goodbye, monkeypatch):
    monkeypatch.setattr(conversation, "PARTING_SECONDS", 0.2)
    async with running(patience=Patience(wrapped_up=0.5)) as center:
        caller = await center.call()
        call = await caller.until("call")
        await caller.hears()
        await caller.says("What's your return policy?")
        assert "Goodbye" in await caller.says("No, that's all")
        assert "verify you" in await caller.says("Oh, and cancel my helmet order")
        await caller.says("Okay, thanks")
        with pytest.raises(AssertionError):
            await caller.until("ended", seconds=1)
        assert "Goodbye" in await caller.says("Never mind")
        await caller.send("text", text="Thanks, bye")
        await caller.until("ended", seconds=2)
        assert await ended_because(center, call["id"]) == "finished"


@pytest.mark.parametrize("insists", [False, True])
async def test_the_assistant_is_stopped_once_when_it_hangs_up_on_somebody(waits_after_goodbye, monkeypatch, insists):
    """About one caller in a hundred who thought of something after the goodbye lost the line."""
    monkeypatch.setattr(conversation, "GOODBYE_SECONDS", 1.0)
    answer, hung_up = SimulatorLink._answer, []

    async def hasty(self):
        if self._dialogue._answer or hung_up and not insists:  # nobody has said goodbye yet, or it has learned
            return await answer(self)
        hung_up.append(self._unread)
        self._unread = []
        self._emit("response.system_tool_arguments.done", item_id="g1", response_id=self._response,
                   name="end_conversation", arguments="{}")
        return ""

    async with running(patience=Patience(wrapped_up=0.5)) as center:
        caller = await center.call()
        call = await caller.until("call")
        await caller.hears()
        await caller.says("What's your return policy?")
        assert "Goodbye" in await caller.says("No, that's all")
        monkeypatch.setattr(SimulatorLink, "_answer", hasty)
        await caller.send("text", text="Wait, what's your return policy again?")
        if insists:
            await caller.until("ended")
            assert await ended_because(center, call["id"]) == "finished" and len(hung_up) == 2
        else:
            assert "within 30 days" in await caller.hears()
            with pytest.raises(AssertionError):
                await caller.until("ended", seconds=1.5)


@pytest.mark.parametrize("hasty", [False, True])
async def test_a_caller_who_did_not_catch_the_goodbye_hears_it_once_more(waits_after_goodbye, monkeypatch, hasty):
    """The assistant had said it again and hung up. We took that back, so it said it a third time and stayed."""
    async def says_it_again(self):
        heard.append(self._unread[-1]["content"][0]["text"])
        self._unread = []
        self._emit("response.system_tool_arguments.done", item_id="g1", response_id=self._response,
                   name="end_conversation", arguments="{}")
        return "" if hasty and len(heard) == 1 else "I said: thanks for calling. Goodbye."
    heard = []
    monkeypatch.setattr(conversation, "GOODBYE_SECONDS", 1.0)
    async with running(patience=Patience(wrapped_up=0.5)) as center:
        caller = await center.call()
        call = await caller.until("call")
        await caller.hears()
        await caller.says("What's your return policy?")
        assert "Goodbye" in await caller.says("No, that's all")
        monkeypatch.setattr(SimulatorLink, "_answer", says_it_again)
        assert "I said" in await caller.says("Sorry, what did you say?")
        await caller.until("ended", seconds=2)
        assert await ended_because(center, call["id"]) == "finished"
        assert heard == ["Sorry, what did you say?"] * (2 if hasty else 1)


async def test_a_goodbye_in_another_language_is_for_the_assistant_to_recognize(monkeypatch):
    """To us, "hasta luego" is something new. In an English call, we would stop the assistant from hanging up."""
    async def in_spanish(self):
        [said], self._unread = [item["content"][0]["text"] for item in self._unread], []
        name, arguments, reply = (("end_conversation", "{}", "") if "luego" in said
                                  else ("language_detection", '{"language": "es"}', "Claro, dígame."))
        self._emit("response.system_tool_arguments.done", item_id=said, response_id=self._response, name=name,
                   arguments=arguments)
        return reply
    monkeypatch.setattr(conversation, "GOODBYE_SECONDS", 1.0)
    async with running(patience=Patience(wrapped_up=0.5)) as center:
        caller = await center.call()
        call = await caller.until("call")
        await caller.hears()
        monkeypatch.setattr(SimulatorLink, "_answer", in_spanish)
        assert await caller.says("¿Habla español?") == "Claro, dígame."
        await caller.send("text", text="No, nada. Hasta luego")
        await caller.until("ended", seconds=3)
        assert await ended_because(center, call["id"]) == "finished"


async def test_a_caller_who_asks_for_a_person_after_the_goodbye_gets_one(waits_after_goodbye):
    async with running(patience=Patience(wrapped_up=0.5)) as center:
        caller = await center.call()
        await caller.hears()
        await caller.says("What's your return policy?")
        assert "Goodbye" in await caller.says("No, that's all")
        assert "associate" in await caller.says("Wait, can I talk to a person?")
        assert len(await center.ask(KIM, "GET", "/api/desk/queue")) == 1
        with pytest.raises(AssertionError):
            await caller.until("ended", seconds=1)


async def test_a_caller_who_accepts_a_person_after_the_goodbye_gets_one(waits_after_goodbye, monkeypatch):
    """We ask the model if they really want one, and it asks them. "Sure, thank you" is no goodbye then."""
    async def careful(self, said):
        result = await self._tool("request_handoff", reason="caller_request", summary="Wants somebody to look at it.")
        return "Would you like me to get an associate?" if result.get("code") else result["say"]
    monkeypatch.setattr(conversation, "PARTING_SECONDS", 0.2)
    async with running(patience=Patience(wrapped_up=0.5)) as center:
        caller = await center.call()
        await caller.hears()
        await caller.says("What's your return policy?")
        assert "Goodbye" in await caller.says("No, that's all")
        monkeypatch.setattr(Dialogue, "hear", careful)
        assert "Would you like" in await caller.says("Could somebody look at my account?")
        with pytest.raises(AssertionError):
            await caller.until("ended", seconds=1)
        assert "associate" in await caller.says("Sure, thank you.")
        assert len(await center.ask(KIM, "GET", "/api/desk/queue")) == 1


async def test_a_code_after_the_goodbye_keeps_the_line_open(waits_after_goodbye):
    async with running(patience=Patience(wrapped_up=0.5)) as center:
        caller, call = await on_a_call(center)
        await caller.says("Cancel my helmet order")
        await caller.send("text", text="AW-10427")
        await caller.until("keypad", open=True)
        await caller.hears()
        center.engine.calls.log(call.id, "ai", "wrapped_up", outcome="not_resolved")
        await caller.send("code", code="482915")
        await caller.until("keypad", open=False)
        await caller.hears()
        with pytest.raises(AssertionError):
            await caller.until("ended", seconds=1)


@pytest.mark.parametrize("saved", [True, False])
async def test_a_goodbye_does_not_cut_off_a_caller_who_has_just_asked_for_a_person(saved):
    go_on = threading.Event()
    async with running(patience=Patience(again=0.01)) as center:
        hand_off = center.engine.hand_off

        def slow(*rest):
            go_on.wait(5)
            if not saved:
                raise ConnectionError("storage is away")
            return hand_off(*rest)
        center.engine.hand_off = slow
        caller = await center.call()
        await caller.hears()
        await caller.send("person")
        assert "Goodbye" in await caller.says("No, that's all")
        await caller.until("status", assistant=False)
        go_on.set()
        if saved:
            await caller.until("status", stage="waiting")
            assert "I'm getting an associate" in (await caller.until("notice"))["text"]
            assert (await claimed(center))["status"] == "active"
            await caller.until("status", stage="associate")
        else:
            assert "went wrong on our side" in (await caller.until("ended"))["text"], "nobody is left to talk to"


async def test_a_caller_who_waits_for_a_person_stays_when_the_assistant_says_goodbye():
    async with running() as center:
        caller = await center.call()
        await caller.hears()
        assert "getting an associate" in await caller.says("I'd like to speak to a person")
        assert "Goodbye" in await caller.says("No, that's all")
        await caller.until("status", stage="waiting", assistant=False)
        await claimed(center)
        await caller.until("status", stage="associate")


async def test_a_quiet_caller_is_asked_once_and_then_the_call_ends():
    async with running(patience=Patience(quiet=0.3)) as center:
        caller = await center.call()
        call = await caller.until("call")
        await caller.hears()
        assert await caller.hears() == "Are you still there?"
        assert "couldn't hear you" in (await caller.until("ended"))["text"]
        assert await ended_because(center, call["id"]) == "no answer from the caller"


# ---- people ----------------------------------------------------------------------------------------------------------

async def test_a_caller_who_types_gets_more_time():
    async with running(patience=Patience(quiet=0.2, keypad=1)) as center:
        page = await center.call()
        await page.send("sound", on=False)
        await page.hears()
        with pytest.raises(AssertionError):
            await page.until("ended", seconds=0.7)
        assert "Are you still there?" not in [m.get("text") for m in page.seen]
        assert "still there" in await page.hears()


async def test_an_associate_takes_the_call_and_finishes_it():
    async with running(transcript_days=1) as center:
        caller, desk = await center.call(), await center.desk(KIM)
        await caller.hears()
        await caller.send("person")
        await caller.until("status", stage="waiting", assistant=True)
        assert (await desk.until("event", event__type="handoff"))["event"]["status"] == "waiting"
        ticket = await claimed(center)
        await caller.until("status", stage="associate", assistant=False)
        await desk.send("join", ticket=ticket["id"])
        assert (await desk.until("joined"))["captions"]
        await caller.until("status", on_the_line=True, associate="Kim Akers")
        await caller.connection.send_bytes(SILENCE)
        assert await desk.audio() == SILENCE
        await desk.connection.send_bytes(SILENCE)
        assert await caller.audio() == SILENCE
        await desk.send("text", text="Hi, this is Kim.")
        assert (await caller.until("caption", speaker="associate"))["name"] == "Kim Akers"
        await center.ask(KIM, "POST", f"/api/desk/tickets/{ticket['id']}/resolve", {"resolution": "completed"})
        await caller.until("ended")
        assert await ended_because(center, ticket["call_id"]) == "associate finished"
        last = center.engine.calls.transcript(ticket["call_id"])[-1]
        assert (last["speaker"], last["name"], last["text"]) == ("associate", "Kim Akers", "Hi, this is Kim.")


async def test_an_associate_knows_what_works_on_the_callers_side():
    async with running() as center:
        caller, desk = await center.call(), await center.desk(KIM)
        await caller.send("sound", on=False, hears=True, talks=False)
        await caller.send("person")
        await caller.until("status", stage="waiting")
        await desk.send("join", ticket=(await claimed(center))["id"])
        assert (await desk.until("joined"))["caller"] == {"hears": True, "talks": False}
        await caller.send("sound", on=False, hears=True, talks=False)
        await caller.send("sound", on=True, hears=True, talks=True)
        assert (await desk.until("caller_sound"))["talks"] is True, "and nothing about what stayed the same"


async def test_nobody_leaves_a_caller_for_another_one():
    async with running() as center:
        later, *waiting = [await center.call(address=f"198.51.100.{n}") for n in (7, 8, 9)]
        await later.hears()
        await later.verify()
        for caller in (later, *waiting):
            await caller.send("person")
            await caller.until("status", stage="waiting")
        await later.send("hang_up")
        await later.closed()
        await claimed(center, SAM)
        other = await waiting_ticket(center)
        for path in (f"/desk/tickets/{other['id']}/claim", f"/supervisor/calls/{other['call_id']}/take-over"):
            status, answer = await center.api(SAM, "POST", f"/api{path}")
            assert (status, answer["detail"]) == (409, "You're on a call. Finish it or put it back first.")
        assert (await waiting_ticket(center))["id"] == other["id"]
        callback = next(t for t in await center.ask(SAM, "GET", "/api/desk/queue") if t["status"] == "callback")
        await center.ask(SAM, "POST", f"/api/desk/tickets/{callback['id']}/claim")


async def test_a_lost_associate_puts_the_caller_back_in_the_queue():
    async with running(patience=Patience(associate=0.3)) as center:
        caller, desk = await center.call(), await center.desk(KIM)
        await caller.send("person")
        await caller.until("status", stage="waiting")
        await desk.send("join", ticket=(await claimed(center))["id"])
        await caller.until("status", on_the_line=True)
        await desk.connection.close()
        assert "had to leave" in (await caller.until("notice", aloud=True))["text"]
        await caller.until("status", stage="waiting", on_the_line=False)
        assert (await claimed(center, LEE))["claimed_by"]["name"] == "Lee Gu"


async def test_a_released_ticket_silences_the_associate_who_had_it():
    async with running() as center:
        caller, desk = await center.call(), await center.desk(KIM)
        await caller.send("person")
        await caller.until("status", stage="waiting")
        ticket = await claimed(center)
        await desk.send("join", ticket=ticket["id"])
        await desk.until("joined")
        await center.ask(KIM, "POST", f"/api/desk/tickets/{ticket['id']}/release")
        await desk.until("released", call_id=ticket["call_id"])
        await desk.send("text", text="You shouldn't see this.")
        await caller.send("text", text="Is anyone there?")
        await caller.until("caption", speaker="caller", text="Is anyone there?")
        await desk.send("join", ticket=ticket["id"])
        assert "Claim this ticket first" in (await desk.until("notice"))["text"]
        assert not [m for m in caller.seen if m["type"] == "caption" and m["speaker"] == "associate"]
        assert not [m for m in desk.seen if m["type"] == "caption" and m["text"] == "Is anyone there?"]


async def test_a_ticket_put_back_at_the_last_moment_is_not_joined(monkeypatch):
    async with running() as center:
        caller, desk = await center.call(), await center.desk(KIM)
        await caller.send("person")
        await caller.until("status", stage="waiting")
        ticket = await claimed(center)
        await desk.until("event", event__status="active")
        look_up, asked, answered = center.engine.handoffs.get, threading.Event(), threading.Event()

        def slowly(ticket_id: str) -> dict:
            found = look_up(ticket_id)
            asked.set()
            answered.wait(5)
            return found

        with monkeypatch.context() as patch:
            patch.setattr(center.engine.handoffs, "get", slowly)
            await desk.send("join", ticket=ticket["id"])
            await eventually(asked.is_set)
        await center.ask(KIM, "POST", f"/api/desk/tickets/{ticket['id']}/release")
        await desk.until("event", event__status="waiting")
        answered.set()
        assert "Claim this ticket first" in (await desk.until("notice"))["text"]
        assert not [message for message in desk.seen if message["type"] == "joined"]


@pytest.mark.parametrize("assistant", [True, False])
async def test_nobody_waits_in_silence(assistant):
    async with running(patience=Patience(reminder=0.3)) as center:
        await center.ask(SAM, "PATCH", "/api/supervisor/settings", {"ai_calls": assistant})
        caller = await center.call()
        if assistant:
            await caller.hears()
            await caller.send("person")
        await caller.until("status", stage="waiting", assistant=assistant)
        for _ in range(2):
            if assistant:
                await caller.until("caption", text=relay.STAY, speaker="assistant", final=True)
            else:
                await caller.until("notice", text=relay.STAY, aloud=True)
        await caller.send("sound", on=False)  # they type now, and can see that they're waiting
        await caller.send("text", text="Is it still on?")
        await caller.until("caption", speaker="caller", text="Is it still on?")
        with pytest.raises(AssertionError):
            await caller.until("caption" if assistant else "notice", text=relay.STAY, seconds=1)


async def test_nobody_free_becomes_a_callback_for_a_known_caller():
    async with running(patience=Patience(person=0.4)) as center:
        caller = await center.call()
        await caller.hears()
        await caller.says("Cancel my helmet order")
        await caller.verify()
        await caller.send("person")
        await caller.until("status", stage="waiting")
        await caller.send("hang_up")
        assert "call you back" in (await caller.until("ended", call_back=True))["text"]
        assert [t["status"] for t in await center.ask(KIM, "GET", "/api/desk/queue")] == ["callback"]


async def test_the_assistant_breaks_the_news_when_nobody_is_free():
    async with running(patience=Patience(person=0.3)) as center:
        caller = await center.call()
        await caller.hears()
        [call_id] = center.center.board.calls
        await caller.send("person")
        await caller.hears()
        assert "Nobody is free" in await caller.hears()
        assert (await caller.until("ended"))["aloud"] is False, "they've just heard it"
        assert await ended_because(center, call_id) == "nobody was free", "the alert counts these"


async def test_a_caller_hears_that_nobody_is_free_before_we_hang_up(waits_after_goodbye):
    async with running(patience=Patience(person=0.3, wrapped_up=0.3)) as center:
        caller = await center.call()
        await caller.hears()
        [call_id] = center.center.board.calls
        await caller.send("person")
        await caller.hears()
        assert (await caller.hears()).endswith("Goodbye.")
        assert (await caller.until("ended", seconds=2))["aloud"] is False, "they've just heard it"
        assert await ended_because(center, call_id) == "nobody was free"


async def test_an_associate_who_comes_at_the_last_moment_keeps_the_caller(monkeypatch):
    monkeypatch.setattr(relay, "FAREWELL_SECONDS", 0.6)
    async with running(patience=Patience(person=0.3)) as center:
        caller, desk = await center.call(), await center.desk(KIM)
        await caller.hears()
        [call] = center.center.board.calls.values()
        await caller.send("person")
        await caller.until("status", stage="waiting")
        await eventually(lambda: call._leaving_at)
        await desk.send("join", ticket=(await claimed(center))["id"])
        await desk.until("joined")
        await asyncio.sleep(0.8)
        await desk.send("text", text="Hi, this is Kim.")
        assert (await caller.until("caption", speaker="associate"))["text"] == "Hi, this is Kim."


async def test_an_associate_who_comes_while_we_give_up_keeps_the_caller(monkeypatch):
    async with running(patience=Patience(person=0.3)) as center:
        monkeypatch.setattr(center.engine, "can_call_back", lambda call: claim() and False)

        def claim() -> dict:  # they press the button at the very moment
            [ticket] = center.center.desk.queue()
            return center.center.desk.claim(ticket["id"], KIM)

        caller = await center.call()
        await caller.hears()
        await caller.send("person")
        await caller.until("status", stage="associate")
        with pytest.raises(AssertionError):
            await caller.until("ended", seconds=0.7)


async def test_only_an_open_desk_counts_as_someone_who_can_answer():
    async with running() as center:
        overview = await center.opened("desk?at_desk=false", center.headers(SAM))
        await overview.send_json({"type": "leave"})
        desks = [await center.desk(KIM), await center.desk(KIM), await center.desk(LEE)]
        await eventually(lambda: len(+center.center.board.associates) == 2)
        for desk in desks[:2]:
            await desk.connection.close()
        await eventually(lambda: len(+center.center.board.associates) == 1)
        assert (await center.ask(SAM, "GET", "/api/supervisor/live"))["associates"] == 1


async def test_a_supervisor_reads_along_and_steps_in():
    async with running() as center:
        caller = await center.call()
        call = await caller.until("call")
        await caller.hears()
        for user, page in ((SAM, await center.desk(SAM)), (KIM, await center.desk(KIM))):
            await page.send("watch", call_id=call["id"])
            if user is KIM:
                assert "Only supervisors" in (await page.until("notice"))["text"]
            else:
                assert (await page.until("watching"))["captions"]
                await caller.send("text", text="Where is my order?")
                await page.until("caption", speaker="caller", text="Where is my order?")
        assert "call_watched" in await audit(center, call["id"])
        assert (await center.api(KIM, "POST", f"/api/supervisor/calls/{call['id']}/take-over"))[0] == 403
        ticket = await center.ask(SAM, "POST", f"/api/supervisor/calls/{call['id']}/take-over")
        assert ticket["claimed_by"]["name"] == "Sam Centrell"
        await caller.until("status", stage="associate", assistant=False)


async def test_what_a_supervisor_notes_about_a_call_is_for_supervisors():
    """The associate still has it on their page, because they have to finish the ticket."""
    async with running() as center:
        caller, kim, sam = await center.call(), await center.desk(KIM), await center.desk(SAM)
        await caller.send("person")
        await caller.until("status", stage="waiting")
        ticket = await claimed(center)
        await kim.send("join", ticket=ticket["id"])
        await kim.until("joined")
        await caller.send("hang_up")
        await kim.until("event", event__event="call_ended")
        await center.ask(SAM, "POST", f"/api/supervisor/calls/{ticket['call_id']}/check",
                         {"completed": False, "note": "Kim should have known that."})
        checked = await sam.until("event", event__event="scores_checked")
        assert checked["event"]["detail"]["note"] == "Kim should have known that."
        await center.ask(KIM, "POST", f"/api/desk/tickets/{ticket['id']}/resolve", {"resolution": "caller_left"})
        await kim.until("event", event__type="handoff", event__status="resolved")
        assert "should have" not in repr(kim.seen) and "scores_checked" not in repr(kim.seen)


async def test_staff_prove_their_role_again_but_never_in_the_middle_of_a_call(monkeypatch):
    monkeypatch.setattr(switchboard, "RENEW", 0.4)
    async with running() as center:
        caller, kim, lee, sam = await center.call(), *[await center.desk(user) for user in (KIM, LEE, SAM)]
        call = await caller.until("call")
        await sam.send("watch", call_id=call["id"])
        await caller.send("person")
        await caller.until("status", stage="waiting")
        await kim.send("join", ticket=(await claimed(center))["id"])
        await kim.until("joined")
        assert [await page.closed() for page in (lee, sam)] == [CONNECT_AGAIN] * 2
        await kim.send("text", text="I'm still here.")
        await caller.until("caption", speaker="associate", text="I'm still here.")
        await caller.send("hang_up")
        assert await kim.closed() == CONNECT_AGAIN


async def test_calls_go_straight_to_people_when_the_assistant_is_off():
    async with running() as center:
        await center.ask(SAM, "PATCH", "/api/supervisor/settings", {"ai_calls": False})
        caller = await center.call()
        assert "isn't available" in (await caller.until("notice", aloud=True))["text"]
        await caller.until("status", stage="waiting", assistant=False)


async def test_callers_hear_a_limit_as_the_supervisor_typed_it():
    """Nobody says 3.0 days."""
    async with running(scenario="insurance-claims") as center:
        saved = await center.ask(SAM, "PATCH", "/api/supervisor/settings", {"limits": {"rental_days": 3}})
        assert repr(saved["limits"]["rental_days"]) == "3"


# ---- when things break -----------------------------------------------------------------------------------------------

class Unreachable:
    name = "unreachable"

    async def connect(self, call_ref):
        raise LinkError("The voice agent refused the session: HTTP 404.")

    async def close(self):
        pass


class Mute:
    """A voice agent that stays connected but never says a word, as when its model is overloaded."""

    name = "mute"

    async def connect(self, reference: str) -> Mute:
        return self

    async def send(self, event: dict) -> None:
        pass

    async def close(self) -> None:
        pass

    async def __aiter__(self):
        yield {"type": "session.created"}
        await asyncio.sleep(60)


async def test_a_caller_reaches_a_person_when_the_voice_agent_says_nothing(monkeypatch):
    monkeypatch.setattr(turns, "GREETING", 0.2)
    monkeypatch.setattr(turns, "NO_REPLY", 0.2)
    async with running(backend=lambda *_: Mute()) as center:
        caller = await center.call()
        assert "lost our assistant" in (await caller.until("notice", aloud=True))["text"]
        await caller.until("status", stage="waiting", assistant=False)
        ticket = await waiting_ticket(center)
        assert ticket["reason"] == "technical_problem" and "couldn't answer twice in a row" in ticket["summary"]
        assert [m["on"] for m in caller.seen if m["type"] == "working"][-1] is False


async def test_an_assistant_that_has_nothing_to_say_to_somebody_who_waits_is_not_lost(monkeypatch):
    """It had already said that a person is on the way."""
    hear = Dialogue.hear

    async def hear_only_requests(self, said):
        return " " if said == "Is somebody coming?" else await hear(self, said)
    monkeypatch.setattr(Dialogue, "hear", hear_only_requests)
    monkeypatch.setattr(conversation, "UNANSWERED_SECONDS", 0.1)
    async with running() as center:
        caller = await center.call()
        await caller.hears()
        assert "getting an associate" in await caller.says("Can I talk to a person?")
        assert await caller.says("Is somebody coming?") == KEEP_TALKING
        assert "30 days" in await caller.says("What's your return policy?")
        assert (await waiting_ticket(center))["reason"] == "caller_request"


class GoesAway(Simulator):
    """The connection to the voice agent breaks when the test says so."""

    async def connect(self, reference: str):
        self.link = await super().connect(reference)
        return self.link


async def test_a_caller_without_an_assistant_knows_who_reads_what_they_type():
    backends = []

    def backend(*arguments):
        backends.append(GoesAway(*arguments, pace=0))
        return backends[0]

    async with running(backend=backend) as center:
        caller, desk = await center.call(), await center.desk(KIM)
        await caller.hears()
        await caller.send("text", text="AW-10427")
        await caller.until("keypad", open=True)
        await backends[0].link.close()
        await caller.until("status", stage="waiting", assistant=False)
        await caller.send("keypad_cancel")
        assert (await caller.until("notice"))["text"] == "No problem. The associate can help you without the code."
        await caller.send("text", text="My helmet is broken")
        assert (await caller.until("notice"))["text"] == "The associate will read that when they join the call."
        await caller.send("text", text="It fell down the stairs")
        await caller.send("person")
        await caller.until("caption", text="It fell down the stairs")
        await desk.send("join", ticket=(await claimed(center))["id"])
        said = [line["text"] for line in (await desk.until("joined"))["captions"]]
        assert said[-2:] == ["My helmet is broken", "It fell down the stairs"]
        await caller.until("status", stage="associate")
        assert len([m for m in caller.seen if m["type"] == "notice" and "will read that" in m["text"]]) == 1
        await caller.until("status", on_the_line=True)
        await caller.send("person")
        assert (await caller.until("notice"))["aloud"] is False, "someone is talking to them"


async def test_a_caller_hears_that_nobody_is_free_even_if_the_assistant_breaks_meanwhile(waits_after_goodbye):
    backends = []

    def backend(*arguments):
        backends.append(GoesAway(*arguments, pace=0))
        return backends[0]

    async with running(backend=backend, patience=Patience(person=0.3)) as center:
        caller = await center.call()
        await caller.hears()
        [call] = center.center.board.calls.values()
        await caller.send("person")
        await eventually(lambda: call._leaving_at)
        await backends[0].link.close()
        assert "Nobody is free" in (await caller.until("ended", aloud=True, seconds=2))["text"]
        assert not [m for m in caller.seen if m["type"] == "notice"], "or they'd stay on the line for nothing"


async def test_a_caller_hears_that_nobody_is_free_even_if_the_assistant_never_says_it(monkeypatch):
    monkeypatch.setattr(relay, "FAREWELL_SECONDS", 1)
    async with running(backend=lambda *_: Mute(), patience=Patience(person=0.3, assistant=0.8)) as center:
        caller = await center.call()
        await caller.send("person")
        assert "Nobody is free" in (await caller.until("ended", aloud=True, seconds=3))["text"]
        assert not [m for m in caller.seen if m["type"] == "notice"], "at the end, nobody promises an associate"


async def test_a_caller_reaches_a_person_when_the_voice_agent_is_down():
    async with running(backend=lambda *_: Unreachable()) as center:
        caller = await center.call()
        assert "lost our assistant" in (await caller.until("notice"))["text"]
        await caller.until("status", stage="waiting", assistant=False)
        ticket = await waiting_ticket(center)
        assert ticket["reason"] == "technical_problem" and "HTTP 404" in ticket["summary"]


def out_for(store: Shaky, seconds: float) -> None:
    """Storage doesn't answer for a while."""
    store.away = True
    asyncio.get_running_loop().call_later(seconds, store.recover)


async def test_a_person_is_asked_for_until_storage_answers():
    store = Shaky()

    class Breaks(Unreachable):
        async def connect(self, call_ref):
            out_for(store, 0.15)
            return await super().connect(call_ref)

    async with running(store=store, backend=lambda *_: Breaks(), patience=Patience(again=0.1)) as center:
        caller = await center.call()
        await caller.until("status", stage="waiting")
        assert (await waiting_ticket(center))["reason"] == "technical_problem"


async def test_a_caller_whose_associate_is_gone_gets_another_once_storage_answers():
    store = Shaky()
    async with running(store=store, patience=Patience(associate=0.2, again=0.05)) as center:
        caller = await center.call()
        await caller.send("person")
        await caller.until("status", stage="waiting")
        ticket = await claimed(center)  # and their page never joins
        await caller.until("status", stage="associate")
        out_for(store, 0.5)
        assert "had to leave" in (await caller.until("notice"))["text"]
        await caller.until("status", stage="waiting")
        assert (await waiting_ticket(center))["id"] == ticket["id"]


async def test_a_wait_that_is_too_long_ends_even_if_storage_is_away():
    store = Shaky()
    async with running(store=store, patience=Patience(person=0.2, again=0.05)) as center:
        await center.ask(SAM, "PATCH", "/api/supervisor/settings", {"ai_calls": False})
        caller = await center.call()
        await caller.until("status", stage="waiting")
        store.away = True
        ended = await caller.until("ended", aloud=True)
        assert (ended["text"], ended["call_back"]) == ("Nobody is free right now. Please try again later.", False)
        assert await caller.closed() == 1000


@pytest.mark.parametrize("answer", ["Yes, please.", "the button"])
async def test_a_caller_sees_what_was_done_even_if_the_answer_got_lost(answer):
    async with running(patience=Patience(again=0.05)) as center:
        caller, actions = await center.call(), center.engine.actions
        await caller.hears()
        await caller.says("Cancel my helmet order")
        await caller.verify()
        proposal = next(m["proposal"] for m in caller.seen if m["type"] == "proposal")
        finish, actions._finish = actions._finish, None  # everything after the change fails
        if answer == "the button":
            await caller.send("confirm", proposal_id=proposal["id"])
            await caller.until("notice", text="That didn't work. Please try again.", aloud=False)
        else:
            await caller.send("text", text=answer)
            await caller.until("behind", event__type="tool", event__status="error")
        for _ in range(2):  # it looks, can't tell yet, and looks again
            await caller.until("proposal", proposal__status="awaiting_confirmation")
        actions._finish = finish
        done = (await caller.until("proposal", proposal__status="executed"))["proposal"]
        assert done["id"] == proposal["id"] and done["reference"]


async def test_a_restart_ends_calls_properly():
    async with running() as center:
        caller = await center.call()
        call = await caller.until("call")
        await caller.hears()
        await center.stop()
        assert await caller.closed() == 1012
        await eventually(lambda: center.engine.calls.get(call["id"])["status"] == "ended")
        assert center.engine.calls.get(call["id"])["ended_because"] == "service stopped"


async def test_an_associate_who_comes_back_too_late_hears_why():
    async with running() as center:
        caller, desk = await center.call(), await center.desk(KIM)
        await caller.send("person")
        await caller.until("status", stage="waiting")
        ticket = await claimed(center)
        await caller.send("hang_up")
        await caller.until("ended")
        await desk.send("join", ticket=ticket["id"])
        assert await desk.until("caller_left", call_id=ticket["call_id"], reason="caller hung up")


async def test_one_visitor_cannot_take_every_line():
    async with running(max_live_calls=3) as center:
        first, second = await center.call(), await center.call()
        await first.until("call")
        await second.until("call")
        assert "busy" in (await (await center.call()).until("ended"))["text"]
        await (await center.call(address="203.0.113.9")).until("call")
        assert "busy" in (await (await center.call(address="203.0.113.10")).until("ended"))["text"]
        await first.send("hang_up")
        await first.until("ended")
        await first.closed()
        await (await center.call(address="203.0.113.10")).until("call")


TOO_LONG = json.dumps({"type": "text", "text": "x" * 5000})


@pytest.mark.parametrize("message", ["not json", "[]", "{}", '{"type": 3}', TOO_LONG, "[" * 4000])
async def test_a_page_that_sends_nonsense_is_disconnected(message):
    async with running() as center:
        caller = await center.call()
        await caller.until("call")
        await caller.connection.send_str(message)
        assert await caller.closed() == 1003


async def test_half_an_emoji_disconnects_nobody():
    async with running(transcript_days=1) as center:
        caller, desk = await center.call(), await center.desk(KIM)
        await caller.send("person")
        await caller.until("status", stage="waiting")
        ticket = await claimed(center)
        await desk.send("join", ticket=ticket["id"])
        await desk.until("joined")
        await caller.connection.send_str('{"type": "text", "text": "Thanks \\ud83d\\ude00 bye \\ud83d"}')
        for page in (caller, desk):
            assert (await page.until("caption", speaker="caller"))["text"] == "Thanks \U0001f600 bye"
        detail = await center.ask(SAM, "GET", f"/api/supervisor/calls/{ticket['call_id']}")
        assert "bye" in str(detail["transcript"])


async def test_a_page_can_report_what_it_played_as_often_as_it_likes():
    async with running() as center:
        caller = await center.call()
        await caller.hears()
        for samples in range(100):
            await caller.send("played", samples=samples)
        assert "30 days" in await caller.says("What's your return policy?")


async def test_a_page_that_floods_us_is_disconnected():
    async with running() as center:
        caller = await center.call()
        await caller.until("call")
        for _ in range(60):
            try:
                await caller.send("keypad_cancel")
            except aiohttp.ClientConnectionResetError:
                break
        assert await caller.closed() == 1008


# ---- a caller's connection that breaks -------------------------------------------------------------------------------

LOST_YOU = "Sorry, I lost you for a moment."


async def on_a_call(center) -> tuple:
    """A caller's page, and the call as the server has it."""
    page = await center.call()
    call = center.center.board.calls[(await page.until("call"))["id"]]
    await page.hears()
    return page, call


async def cut_off(center, call) -> None:
    center.cut("/ws/call")
    await eventually(lambda: call.away)


async def answered(call, times: int) -> None:
    """The call has the answer, whether or not the page has got it."""
    lines = call.captions._lines
    await eventually(lambda: call.metrics.turns == times and "30 days" in [*lines.values()][-1]["text"])


def said(page) -> list[str]:
    return [m["text"] for m in page.seen if m["type"] == "caption" and m["speaker"] == "assistant" and m["final"]]


@pytest.mark.parametrize("noticed", [True, False])
async def test_a_caller_whose_connection_breaks_comes_back_to_the_same_call(noticed):
    """The old connection can look fine from our side for a while. Either way, they get what they missed, once."""
    async with running() as center:
        page, call = await on_a_call(center)
        old = page.connection
        for times in (1, 2):
            await page.send("text", text="What's your return policy?")
            await answered(call, times)
            if noticed:
                await cut_off(center, call)
            assert (await center.again(page))["got"] == times
            assert "30 days" in await page.hears()
        if not noticed:
            assert await type(page)(old).closed() == CONNECT_AGAIN
        assert "30 days" in await page.says("What's your return policy?")
        assert ["30 days" in text for text in said(page)] == [False, True, True, True], "the greeting, then each answer"
        assert (await audit(center, call.id)).count("reconnected") == 2


async def test_an_associate_knows_when_the_caller_is_away_and_what_they_type_waits_for_them():
    async with running() as center:
        (page, call), desk = await on_a_call(center), await center.desk(KIM)
        await page.send("person")
        await page.until("status", stage="waiting")
        await desk.send("join", ticket=(await claimed(center))["id"])
        assert (await desk.until("joined"))["away"] is False
        await page.until("status", on_the_line=True)
        for line in ("Hi, this is Kim.", "Take your time."):
            await desk.connection.send_bytes(SILENCE)
            await page.audio()
            await cut_off(center, call)
            await desk.until("caller_away", call_id=call.id, away=True)
            await desk.connection.send_bytes(SILENCE)  # nobody hears that, now or later
            await desk.send("text", text=line)
            await desk.until("caption", text=line)
            another = await center.desk(KIM)
            await another.send("join", ticket=call.ticket)
            assert (await another.until("joined"))["away"] is True
            samples, desk = page.samples, another
            await center.again(page)
            await page.until("caption", speaker="associate", text=line)
            await desk.until("caller_away", away=False)
            assert page.samples == samples


@pytest.mark.parametrize("changes", [
    {"key": "guessed"}, {"key": "schl\u00fcssel"}, {"key": None}, {"id": "260101-NOBODY"}, {"type": "hang_up"}])
async def test_nobody_else_gets_into_a_call(changes):
    async with running() as center:
        page, call = await on_a_call(center)
        stranger = copy(page)
        answer = await center.again(stranger, **changes)
        assert answer == {"type": "ended", "text": switchboard.LOST, "call_back": False}
        assert await stranger.closed() == 1000
        assert "30 days" in await page.says("What's your return policy?")
        assert "reconnected" not in await audit(center, call.id)


async def test_a_page_whose_first_message_gets_stuck_tries_again(monkeypatch):
    """Its call is still there, so it must not hear that it's over."""
    monkeypatch.setattr(switchboard, "WHO", 0.2)
    async with running() as center:
        page, call = await on_a_call(center)
        await cut_off(center, call)
        stuck = await center.opened("call/again", center.headers(None))
        message = await stuck.receive(5)
        assert (message.type, message.data) == (aiohttp.WSMsgType.CLOSE, CONNECT_AGAIN)
        assert (await center.again(page))["type"] == "back"
        assert "30 days" in await page.says("What's your return policy?")


@pytest.mark.parametrize(("missed", "answer"), [(1, "back"), (2, "ended"), (-1, "ended")])
async def test_a_caller_who_missed_too_much_does_not_get_half_a_call(monkeypatch, missed, answer):
    monkeypatch.setattr("core.line.KEEP", 1)
    async with running() as center:
        page, call = await on_a_call(center)
        assert (await center.again(page, got=call._line._sent - missed))["type"] == answer
        if answer == "ended":
            await eventually(lambda: center.engine.calls.get(call.id)["status"] == "ended")
            assert await ended_because(center, call.id) == "connection lost"


async def test_a_caller_who_does_not_come_back_has_hung_up():
    async with running(patience=Patience(away=0.3)) as center:
        page, call = await on_a_call(center)
        await cut_off(center, call)
        await eventually(lambda: center.engine.calls.get(call.id)["status"] == "ended")
        assert await ended_because(center, call.id) == "connection lost"
        assert (await center.again(page))["text"] == switchboard.LOST


@pytest.mark.parametrize("code", [1000, 1001])
async def test_a_caller_who_closes_the_page_is_not_waited_for(code):
    async with running() as center:
        page, call = await on_a_call(center)
        await page.connection.close(code=code)
        await eventually(lambda: center.engine.calls.get(call.id)["status"] == "ended", seconds=2)
        assert await ended_because(center, call.id) == "caller hung up"


async def test_a_quiet_line_still_shows_that_it_works(monkeypatch):
    monkeypatch.setattr("core.line.ALIVE", 0.1)
    async with running() as center:
        page, call = await on_a_call(center)
        for _ in range(3):
            await page.until("alive")
        await cut_off(center, call)
        assert (await center.again(page))["type"] == "back", "and those don't count"


@pytest.mark.parametrize(("what", "sorry"), [
    ("they talked", True), ("they talked, and go on", False), ("it was only a blink", False), ("they type", False)])
async def test_the_assistant_asks_again_for_what_a_caller_said_meanwhile(monkeypatch, what, sorry):
    monkeypatch.setattr(relay, "A_WORD", 60 if what == "it was only a blink" else 0.1)
    async with running(patience=Patience(hello=0.7)) as center:
        page, call = await on_a_call(center)
        await page.send("sound", on=what != "they type")
        await page.connection.send_bytes(SILENCE)
        await eventually(lambda: call._heard_at)
        await cut_off(center, call)
        await asyncio.sleep(0.2)
        await center.again(page)
        if sorry:
            assert await page.hears() == LOST_YOU
        else:
            await asyncio.sleep(0.4)
            if what == "they talked, and go on":
                await page.says("What's your return policy?")
            await asyncio.sleep(0.6)
        await page.says("Thanks")
        assert said(page).count(LOST_YOU) == int(sorry)


async def test_nobody_is_hung_up_on_for_being_silent_while_they_are_away():
    async with running(patience=Patience(quiet=0.4, keypad=0.4, hello=0.1)) as center:
        page, call = await on_a_call(center)
        still_there = await page.hears()
        await cut_off(center, call)
        await asyncio.sleep(1)
        assert (await center.again(page))["type"] == "back"
        assert await page.hears() == still_there, "they get as long as before to answer that"


async def test_a_restart_ends_a_call_whose_caller_is_away():
    async with running() as center:
        _, call = await on_a_call(center)
        await cut_off(center, call)
        center.server.config.timeout_graceful_shutdown = 0.2
        await center.stop()
        await eventually(lambda: center.engine.calls.get(call.id)["status"] == "ended")
        assert center.engine.calls.get(call.id)["ended_because"] == "service stopped"
