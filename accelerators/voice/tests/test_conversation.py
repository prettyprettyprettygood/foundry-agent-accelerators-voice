"""Turn-taking and playback, with a scripted voice agent and a clock the test controls."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import pytest

from core.captions import Captions
from core.consent import Witness
from core.conversation import Conversation, Metrics
from core.links import LinkError
from core.turns import Floor


class Time:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


class Screen:
    """The caller's page."""

    def __init__(self) -> None:
        self.received: list[dict[str, Any]] = []
        self.sound = 0

    def send(self, kind: str, **fields: Any) -> None:
        self.received.append({"type": kind, **fields})

    def audio(self, pcm: bytes, live: bool = False) -> None:
        self.sound += len(pcm)


class Agent:
    """The voice agent. The test says what it does; `sent` is what we told it."""

    def __init__(self) -> None:
        self.events: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
        self.sent: list[dict[str, Any]] = []

    async def send(self, event: dict[str, Any]) -> None:
        self.sent.append(event)

    async def __aiter__(self) -> AsyncIterator[dict[str, Any]]:
        while (event := await self.events.get()) is not None:
            yield event


class Stage:
    def __init__(self) -> None:
        self.time, self.screen, self.agent = Time(), Screen(), Agent()
        self.captions, self.witness, self.metrics = Captions(), Witness(self.time), Metrics()
        self.captions.join(self.screen)
        self.tools_used: list[str] = []
        self.conversation = Conversation(self.agent, self.screen, self.captions, self.witness, self.metrics,
                                         on_tool=lambda item: self.tools_used.append(item["name"]), clock=self.time)
        self.running = asyncio.create_task(self.conversation.run())

    async def does(self, kind: str, **fields: Any) -> None:
        self.agent.events.put_nowait({"type": kind, **fields})
        await self.settles()

    async def settles(self) -> None:
        for _ in range(10):
            await asyncio.sleep(0)

    async def starts(self) -> None:
        await self.does("session.created", session={})
        await self.does("mcp_list_tools.completed", item_id="tools")

    async def speaks(self, response: str, item: str, text: str, seconds: float, *, done: bool = True) -> None:
        about = {"response_id": response, "item_id": item}
        await self.does("response.created", response={"id": response})
        await self.does("response.output_audio_transcript.delta", **about, delta=text)
        pcm = base64.b64encode(bytes(int(seconds * 48_000))).decode()
        await self.does("response.output_audio.delta", **about, delta=pcm)
        if done:
            await self.does("response.done", response={"id": response, "status": "completed"})

    async def hears(self, item: str, text: str | None) -> None:
        """What the caller says. None if the service can't make it out."""
        await self.does("input_audio_buffer.speech_started", item_id=item)
        await self.does("input_audio_buffer.speech_stopped", item_id=item)
        result = {"error": {"code": "audio_unintelligible"}} if text is None else {"transcript": text}
        await self.does(f"conversation.item.input_audio_transcription.{'failed' if text is None else 'completed'}",
                        item_id=item, **result)

    def told(self, kind: str) -> list[dict[str, Any]]:
        return [event for event in self.agent.sent if event["type"] == kind]


@asynccontextmanager
async def stage(ready: bool = True) -> AsyncIterator[Stage]:
    on = Stage()
    if ready:
        await on.starts()
    try:
        yield on
    finally:
        on.running.cancel()
        with contextlib.suppress(asyncio.CancelledError, LinkError):
            await on.running


async def test_typed_text_waits_for_the_tools():
    async with stage(ready=False) as on:
        await on.does("session.created", session={})
        on.conversation.read("Where is my order?")
        await on.settles()
        assert not on.agent.sent
        await on.does("mcp_list_tools.completed", item_id="tools")
        assert [event["type"] for event in on.agent.sent] == ["conversation.item.create", "response.create"]


async def test_interrupting_stops_playback_and_tells_the_agent_what_was_heard():
    async with stage() as on:
        await on.speaks("r1", "a1", "Your order ships on Friday from our warehouse.", seconds=3, done=False)
        on.time.now += 1.2
        await on.does("input_audio_buffer.speech_started", item_id="c1")
        [cut] = on.told("conversation.item.truncate")
        assert (cut["item_id"], cut["audio_end_ms"]) == ("a1", 1200)
        assert {"type": "flush"} in on.screen.received
        assert on.metrics.interruptions == 1
        before = on.screen.sound
        await on.does("response.output_audio.delta", response_id="r1", item_id="a1", delta="AAAA")
        assert on.screen.sound == before
        await on.does("response.done", response={"id": "r1", "status": "cancelled"})
        last = [m for m in on.screen.received if m["type"] == "caption" and m["id"] == "a1"][-1]
        assert last["final"] and last["cut"]


async def test_a_caller_without_sound_has_heard_what_is_on_the_screen():
    async with stage() as on:
        on.conversation.audible = False
        read_back = "I'll cancel order S O, 4 8 2 1 5. Should I go ahead?"
        on.witness.ask("P1", read_back)
        await on.speaks("r1", "a1", read_back, seconds=8)
        on.time.now += 3
        on.conversation.read("Yes, please.")
        await on.settles()
        assert not on.told("conversation.item.truncate") and not on.screen.sound
        assert not any(m.get("cut") for m in on.screen.received)
        assert on.witness.agreement("P1", 0).verdict == "yes"
        on.conversation.audible = True
        await on.speaks("r2", "a2", "Done.", seconds=1)
        assert on.screen.sound == 48_000


async def test_talking_after_the_answer_has_played_is_not_an_interruption():
    async with stage() as on:
        await on.speaks("r1", "a1", "It ships on Friday.", seconds=1)
        on.time.now += 1.5
        await on.hears("c1", "Thanks")
        assert not on.told("conversation.item.truncate") and on.metrics.interruptions == 0


@pytest.mark.parametrize(("first", "second"), [("output_audio_transcript", "output_text"),
                                               ("output_text", "output_audio_transcript")])
async def test_words_that_arrive_twice_are_written_down_once(first, second):
    async with stage() as on:
        about = {"response_id": "r1", "item_id": "a1"}
        await on.does("response.created", response={"id": "r1"})
        for piece in ("It ships ", "on Friday."):
            for source in (first, second):
                await on.does(f"response.{source}.delta", **about, delta=piece)
        for source in (first, second):
            words = {"transcript" if "transcript" in source else "text": "It ships on Friday."}
            await on.does(f"response.{source}.done", **about, **words)
        shown = [m["text"] for m in on.screen.received if m["type"] == "caption"]
        assert shown == ["It ships", "It ships on Friday.", "It ships on Friday."]


async def test_a_note_from_the_screen_silences_an_answer_that_is_out_of_date():
    async with stage() as on:
        await on.speaks("r1", "a1", "Please type the code on your keypad.", seconds=3, done=False)
        on.conversation.hush()
        on.conversation.note("keypad", {"status": "verified", "say": "Thanks, Casey."})
        await on.settles()
        assert on.told("response.cancel") and not on.told("response.create")
        await on.does("response.done", response={"id": "r1", "status": "cancelled"})
        assert len(on.told("response.create")) == 1
        note = json.loads(on.told("conversation.item.create")[0]["item"]["content"][0]["text"])
        assert note == {"event": "keypad", "status": "verified", "say": "Thanks, Casey."}


async def test_a_yes_counts_only_after_the_question_was_heard():
    question = "Order 4 8 2 1 5, the helmet. I'll cancel it and refund 89 dollars. Should I go ahead?"
    for wait, verdict in ((1.0, "early"), (6.0, "yes")):
        async with stage() as on:
            on.witness.ask("P1", question)
            await on.speaks("r1", "a1", question, seconds=6)
            on.time.now += wait
            await on.hears("c1", "Yes")
            assert on.witness.agreement("P1", timeout=0).verdict == verdict


async def test_a_no_that_was_said_out_loud_is_a_no():
    question = "Order 4 8 2 1 5, the helmet. I'll cancel it and refund 89 dollars. Should I go ahead?"
    async with stage() as on:
        on.witness.ask("P1", question)
        await on.speaks("r1", "a1", question, seconds=6)
        on.time.now += 7
        await on.hears("c1", "No, leave it as it is.")
        answer = on.witness.agreement("P1", timeout=0)
        assert (answer.verdict, answer.caller_said) == ("no", "No, leave it as it is.")


async def test_what_nobody_could_make_out_may_have_been_a_no():
    question = "Order 4 8 2 1 5, the helmet. I'll cancel it and refund 89 dollars. Should I go ahead?"
    for sound, verdict in ((" ", "yes"), (None, "unclear")):  # a cough, or words that the service couldn't transcribe
        async with stage() as on:
            on.witness.ask("P1", question)
            await on.speaks("r1", "a1", question, seconds=6)
            on.time.now += 7
            await on.hears("c1", "Yes")
            on.time.now += 1
            await on.hears("c2", sound)
            assert on.witness.agreement("P1", timeout=0).verdict == verdict
            assert on.screen.received[-1]["final"] and on.screen.received[-1]["text"] == ""


async def test_noise_leaves_no_line_and_is_not_a_turn():
    async with stage() as on:
        await on.hears("c1", "  ")
        assert on.screen.received[-1] == {"type": "caption", "id": "c1", "speaker": "caller", "text": "",
                                          "final": True, "cut": False}
        assert on.metrics.turns == 0 and on.captions.join(Screen()) == []


async def test_first_sound_is_timed_from_the_end_of_the_callers_turn():
    async with stage() as on:
        await on.speaks("r0", "a0", "Hello.", seconds=0.5)
        on.time.now += 2
        await on.hears("c1", "Where is my order?")
        on.time.now += 0.8
        await on.speaks("r1", "a1", "Let me look.", seconds=1)
        await on.speaks("r2", "a2", "It ships on Friday.", seconds=1)
        assert on.metrics.first_audio_ms == [800]


async def test_a_page_cannot_send_audio_faster_than_real_time():
    async with stage() as on:
        for _ in range(100):
            on.conversation.hear(bytes(9600))  # 0.2 seconds each
        await on.settles()
        assert len(on.told("input_audio_buffer.append")) == 25
        on.time.now += 1
        for _ in range(100):
            on.conversation.hear(bytes(9600))
        await on.settles()
        assert len(on.told("input_audio_buffer.append")) == 30


async def test_a_microphone_lost_in_the_middle_of_a_word_does_not_hold_up_the_call():
    async with stage() as on:
        on.conversation.hear(b"\1\0" * 100)
        await on.does("input_audio_buffer.speech_started", item_id="c1")
        on.time.now += 1
        await asyncio.sleep(0.3)
        assert len(on.told("input_audio_buffer.append")) == 1, "a slow network is no reason to end their sentence"
        on.time.now += 2
        await asyncio.sleep(0.3)
        silence = on.told("input_audio_buffer.append")[-1]["audio"]
        assert len(on.told("input_audio_buffer.append")) > 1 and not any(base64.b64decode(silence))
        on.conversation.read("Can you hear me?")
        await on.does("input_audio_buffer.speech_stopped", item_id="c1")
        sent = len(on.told("input_audio_buffer.append"))
        on.time.now += 3
        await asyncio.sleep(0.6)
        assert on.told("response.create") and len(on.told("input_audio_buffer.append")) == sent


async def test_quiet_starts_when_playback_ends_and_not_while_a_tool_runs():
    async with stage() as on:
        await on.speaks("r1", "a1", "What can I do for you?", seconds=4)
        on.time.now += 5
        assert on.conversation.quiet_for() == pytest.approx(1)
        await on.does("response.mcp_call.in_progress", item_id="t1")
        assert on.conversation.quiet_for() == 0


async def test_goodbye_plays_to_the_end_even_when_the_service_hangs_up_first():
    async with stage() as on:
        await on.speaks("r1", "a1", "Goodbye.", seconds=0.2, done=False)
        await on.does("response.system_tool_arguments.done", item_id="g1", response_id="r1", name="end_conversation",
                      arguments="{}")
        await on.does("response.done", response={"id": "r1", "status": "completed"})
        on.agent.events.put_nowait(None)
        await asyncio.wait_for(on.running, 5)
        assert on.conversation.said_goodbye


@pytest.mark.parametrize(("events", "why"), [
    ([None], "without a goodbye"),
    ([{"type": "mcp_list_tools.failed", "item_id": "tools"}], "couldn't load its tools"),
    ([{"type": "response.done", "response": {"id": f"r{n}", "status": "failed"}} for n in (1, 2)], "twice in a row"),
])
async def test_a_broken_session_is_reported(events, why):
    async with stage() as on:
        for event in events:
            on.agent.events.put_nowait(event)
        with pytest.raises(LinkError, match=why):
            await asyncio.wait_for(on.running, 5)


async def test_an_event_in_an_unknown_shape_does_not_end_the_call(caplog):
    async with stage() as on:
        await on.does("response.created")
        await on.does("something.new", detail=1)
        await on.speaks("r1", "a1", "Still here.", seconds=0.1)
        assert on.screen.sound and "expected shape" in caplog.text


async def test_token_use_adds_up():
    usage = {"input_token_details": {"audio_tokens": 5, "text_tokens": 7, "cached_tokens": 3},
             "output_token_details": {"audio_tokens": 11, "text_tokens": 0}}
    async with stage() as on:
        for response in ("r1", "r2"):
            await on.does("response.done", response={"id": response, "status": "completed", "usage": usage})
        assert on.metrics.as_dict()["tokens"] == {"input_audio_tokens": 10, "input_text_tokens": 14,
                                                  "input_cached_tokens": 6, "output_audio_tokens": 22}


# ---- when to ask -----------------------------------------------------------------------------------------------------

def test_the_floor_waits_for_talking_tools_and_answers():
    time = Time()
    floor = Floor(time)
    assert not floor.ask()  # nothing to answer
    floor.speech_started()
    floor.added("n1")
    assert not floor.ask()
    floor.speech_stopped()
    assert not floor.ask()  # the service may be about to answer by itself
    floor.tool_started("t1")
    time.now += 1.1
    assert not floor.ask()
    floor.tool_ended("t1")
    time.now += 1.0
    assert not floor.ask()
    time.now += 1.1
    assert floor.ask() and not floor.ask()  # asked once


def test_an_answer_the_service_started_itself_covers_what_it_had_confirmed():
    time = Time()
    floor = Floor(time)
    floor.added("n1")
    floor.confirmed("n1")
    floor.response_started()
    floor.response_ended()
    assert not floor.ask()
    floor.added("n2")
    floor.response_started()  # it hadn't seen n2 yet
    floor.response_ended()
    assert floor.ask()


def test_a_rejected_request_is_made_again():
    time = Time()
    floor = Floor(time)
    floor.added("n1")
    assert floor.ask()
    floor.rejected()
    assert not floor.ask()
    time.now += 1.1
    assert floor.ask()


def test_a_tool_that_never_ends_does_not_silence_the_assistant_forever():
    time = Time()
    floor = Floor(time)
    floor.tool_started("t1")
    floor.added("n1")
    assert not floor.ask()
    time.now += 31
    assert floor.ask()


async def test_the_page_knows_when_an_answer_is_on_its_way():
    def turns(on: Stage) -> list[bool]:
        return [m["on"] for m in on.screen.received if m["type"] == "working"]

    async with stage() as on:
        await on.speaks("r1", "a1", "Hello, how can I help?", seconds=1)
        assert turns(on) == [True, False]
        on.conversation.read("Where is my order?")
        await on.does("conversation.item.done", item={"id": "x", "type": "message"})
        assert turns(on) == [True, False, True]
        await on.does("response.created", response={"id": "r2"})
        await on.does("response.mcp_call_arguments.done", item_id="t1")
        await on.does("response.done", response={"id": "r2", "status": "completed"})
        assert turns(on)[-1], "a tool can start after the response that asked for it"
        await on.does("response.mcp_call.in_progress", item_id="t1")
        await on.does("response.mcp_call.completed", item_id="t1")
        assert turns(on)[-1], "the answer comes after the tool"
        await on.speaks("r3", "a2", "It arrives on Friday.", seconds=1)
        assert turns(on) == [True, False, True, False]
