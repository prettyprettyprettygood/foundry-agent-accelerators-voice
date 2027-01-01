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

RATE = 24_000
TENTH = base64.b64encode(bytes(RATE // 10 * 2)).decode()  # of a second
QUESTION = "Order 4 8 2 1 5, the helmet. I'll cancel it and refund 89 dollars. Should I go ahead?"


class Time:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


class Screen:
    """The caller's page, counting samples."""

    def __init__(self) -> None:
        self.received: list[dict[str, Any]] = []
        self.sound = self.played = 0

    def send(self, kind: str, **fields: Any) -> None:
        self.received.append({"type": kind, **fields})
        if kind == "flush":
            self.played = self.sound

    def audio(self, pcm: bytes, live: bool = False) -> None:
        self.sound += len(pcm) // 2


class Agent:
    """The voice agent. The test says what it does; `sent` is what we told it."""

    def __init__(self) -> None:
        self.events: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
        self.sent: list[dict[str, Any]] = []
        self.when_asked: list[dict[str, Any]] = []  # what it does every time we ask for an answer

    async def send(self, event: dict[str, Any]) -> None:
        self.sent.append(event)
        if event["type"] == "response.create":
            for reaction in self.when_asked:
                self.events.put_nowait(reaction)

    async def __aiter__(self) -> AsyncIterator[dict[str, Any]]:
        while (event := await self.events.get()) is not None:
            yield event


class Stage:
    def __init__(self) -> None:
        self.time, self.screen, self.agent = Time(), Screen(), Agent()
        self.captions, self.witness, self.metrics = Captions(), Witness(self.time), Metrics()
        self.captions.join(self.screen)
        self.tools_used: list[str] = []
        self.languages: list[str] = []
        self.person_coming = False
        self.conversation = Conversation(self.agent, self.screen, self.captions, self.witness, self.metrics,
                                         on_tool=lambda item: self.tools_used.append(item["name"]),
                                         on_language=self.languages.append,
                                         person_coming=lambda: self.person_coming, clock=self.time)
        self.running = asyncio.create_task(self.conversation.run())

    async def does(self, kind: str, **fields: Any) -> None:
        self.agent.events.put_nowait({"type": kind, **fields})
        await self.settles()

    async def settles(self) -> None:
        for _ in range(10):
            await asyncio.sleep(0)

    async def passes(self, seconds: float, *, playing: bool = True) -> None:
        """Time goes by, and the page plays what it has and says so."""
        for _ in range(round(seconds * 10)):
            self.time.now += 0.1
            if playing:
                self.screen.played = min(self.screen.played + RATE // 10, self.screen.sound)
                self.conversation.played(self.screen.played)
            await asyncio.sleep(0.002)

    async def starts(self) -> None:
        await self.does("session.created", session={})
        await self.does("mcp_list_tools.completed", item_id="tools")

    async def speaks(self, response: str, item: str, text: str, seconds: float, *, done: bool = True) -> None:
        about = {"response_id": response, "item_id": item}
        await self.does("response.created", response={"id": response})
        await self.does("response.output_audio_transcript.delta", **about, delta=text)
        for _ in range(round(seconds * 10)):
            self.agent.events.put_nowait({"type": "response.output_audio.delta", **about, "delta": TENTH})
        await self.settles()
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


@pytest.fixture
def quick(monkeypatch):
    """For tests in which something has to happen because time goes by."""
    monkeypatch.setattr("core.conversation.TICK", 0.001)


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


@pytest.mark.parametrize("reports", [True, False])
async def test_interrupting_stops_playback_and_tells_the_agent_what_was_heard(reports):
    """A page that doesn't say how much it has played is taken to play in real time."""
    async with stage() as on:
        await on.speaks("r1", "a1", "Your order ships on Friday from our warehouse.", seconds=3, done=False)
        await on.passes(1.2, playing=reports)
        await on.does("input_audio_buffer.speech_started", item_id="c1")
        [cut] = on.told("conversation.item.truncate")
        assert (cut["item_id"], cut["audio_end_ms"]) == ("a1", pytest.approx(1200, abs=1))
        assert {"type": "flush"} in on.screen.received
        assert on.metrics.interruptions == 1
        before = on.screen.sound
        await on.does("response.output_audio.delta", response_id="r1", item_id="a1", delta="AAAA")
        assert on.screen.sound == before
        await on.does("response.done", response={"id": "r1", "status": "cancelled"})
        last = [m for m in on.screen.received if m["type"] == "caption" and m["id"] == "a1"][-1]
        assert last["final"] and last["cut"]


@pytest.mark.parametrize(("seen", "verdict"), [("a1", "yes"), (None, "early")])
async def test_a_caller_without_sound_has_heard_what_is_on_the_screen(seen, verdict):
    async with stage() as on:
        on.conversation.audible = False
        read_back = "I'll cancel order S O, 4 8 2 1 5. Should I go ahead?"
        on.witness.ask("P1", read_back)
        await on.speaks("r1", "a1", read_back, seconds=8)
        on.time.now += 3
        on.conversation.read("Yes, please.", seen)
        await on.settles()
        assert not on.told("conversation.item.truncate") and not on.screen.sound
        assert not any(m.get("cut") for m in on.screen.received)
        assert on.witness.agreement("P1", 0).verdict == verdict
        on.conversation.audible = True
        await on.speaks("r2", "a2", "Done.", seconds=1)
        assert on.screen.sound == RATE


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


async def test_a_note_from_the_screen_is_in_english_so_the_assistant_has_to_translate_it():
    async with stage() as on:
        on.conversation.language = "Spanish"
        on.conversation.note("quiet", {"status": "waiting", "say": "Are you still there?", "next": "Ask that."})
        await on.settles()
        note = json.loads(on.told("conversation.item.create")[0]["item"]["content"][0]["text"])
        assert note["next"] == "Say it in Spanish, not in English. Ask that."


@pytest.mark.parametrize(("played", "stalled", "verdict"), [(1, 0, "early"), (5, 0, "yes"), (2, 60, "early")])
async def test_a_yes_counts_only_after_the_question_was_heard(quick, played, stalled, verdict):
    """However long ago we sent it: the sound can be stuck on the way."""
    async with stage() as on:
        on.witness.ask("P1", QUESTION)
        await on.speaks("r1", "a1", QUESTION, seconds=6)
        await on.passes(played)
        await on.passes(stalled, playing=False)
        await on.hears("c1", "Yes")
        assert on.witness.agreement("P1", timeout=0).verdict == verdict
        assert [cut["audio_end_ms"] for cut in on.told("conversation.item.truncate")] == [played * 1000]


async def test_a_question_we_stopped_in_the_middle_was_not_heard():
    async with stage() as on:
        on.witness.ask("P1", QUESTION)
        await on.speaks("r1", "a1", QUESTION, seconds=6)
        await on.passes(3)
        on.conversation.hush()
        await on.passes(10)
        await on.hears("c1", "Yes")
        assert on.witness.agreement("P1", timeout=0).verdict == "early"


@pytest.mark.parametrize(("played", "verdict"), [(3, "early"), (6, "yes")])
async def test_after_an_interruption_the_question_is_heard_from_the_start(played, verdict):
    async with stage() as on:
        on.witness.ask("P1", QUESTION)
        await on.speaks("r1", "a1", QUESTION, seconds=6)
        await on.passes(1)
        before = on.screen.played
        await on.hears("c1", "Which helmet?")
        on.time.now += 1
        await on.speaks("r2", "a2", QUESTION, seconds=6)
        on.conversation.played(before)  # this report was on its way when the page stopped
        await on.passes(played)
        await on.hears("c2", "Yes")
        assert on.witness.agreement("P1", timeout=0).verdict == verdict


async def test_what_a_page_dropped_before_its_first_report_is_not_still_to_come():
    """They were quick, or their connection is slow."""
    async with stage() as on:
        await on.speaks("r1", "a1", "Hello, you're talking to an AI assistant.", seconds=3)
        on.time.now += 0.4
        await on.hears("c1", "Cancel my order, please.")
        on.conversation.played(RATE // 10)
        on.witness.ask("P1", QUESTION)
        await on.speaks("r2", "a2", QUESTION, seconds=6)
        await on.passes(1)
        await on.hears("c2", "Yes")
        assert on.witness.agreement("P1", timeout=0).verdict == "early"


async def test_a_page_gets_a_few_seconds_in_advance_and_the_rest_while_it_plays(quick):
    async with stage() as on:
        await on.speaks("r1", "a1", "This takes a while to explain.", seconds=10)
        assert on.screen.sound == pytest.approx(3 * RATE, abs=RATE / 10)
        await on.passes(4)
        assert on.screen.sound == pytest.approx(7 * RATE, abs=RATE / 10)
        before = on.screen.sound
        await on.passes(60, playing=False)
        assert on.screen.sound == before, "it's stuck, and what it can't play yet would only delay an interruption"
        await on.passes(6)
        assert on.screen.sound == 10 * RATE


async def test_a_page_that_reports_nothing_still_gets_everything(quick):
    async with stage() as on:
        await on.speaks("r1", "a1", "This takes a while to explain.", seconds=10)
        await on.passes(4, playing=False)
        assert on.screen.sound == pytest.approx(7 * RATE, abs=RATE / 10)
        await on.passes(4, playing=False)
        assert on.screen.sound == 10 * RATE


async def test_what_was_not_sent_yet_is_forgotten_after_an_interruption(quick):
    async with stage() as on:
        await on.speaks("r1", "a1", "This takes a while to explain.", seconds=10)
        await on.passes(1)
        await on.hears("c1", "Never mind.")
        before = on.screen.sound
        await on.passes(10)
        assert on.screen.sound == before


async def test_a_no_that_was_said_out_loud_is_a_no():
    async with stage() as on:
        on.witness.ask("P1", QUESTION)
        await on.speaks("r1", "a1", QUESTION, seconds=6)
        await on.passes(7)
        await on.hears("c1", "No, leave it as it is.")
        answer = on.witness.agreement("P1", timeout=0)
        assert (answer.verdict, answer.caller_said) == ("no", "No, leave it as it is.")


@pytest.mark.parametrize("goes_on,unknown,known", [(False, None, None), (True, "unclear", "not_read")])
async def test_words_that_led_to_a_question_are_no_answer_to_it(goes_on, unknown, known):
    """Only when they went on after it: "Send it to my office. No, wait". What they said is often known much later."""
    async with stage() as on:
        await on.does("input_audio_buffer.speech_started", item_id="c1")
        on.time.now += 1
        if goes_on:
            on.witness.ask("P1", QUESTION)
            assert on.witness.so_far("P1") is None
            on.time.now += 1
        await on.does("input_audio_buffer.speech_stopped", item_id="c1")
        on.time.now += 0.1
        on.witness.ask("P1", QUESTION)
        assert on.witness.so_far("P1") == unknown
        on.time.now += 1
        await on.does("conversation.item.input_audio_transcription.completed", item_id="c1", transcript="No, wait.")
        assert on.witness.so_far("P1") == known


async def test_what_nobody_could_make_out_may_have_been_a_no():
    for sound, verdict in ((" ", "yes"), (None, "unclear")):  # a cough, or words that the service couldn't transcribe
        async with stage() as on:
            on.witness.ask("P1", QUESTION)
            await on.speaks("r1", "a1", QUESTION, seconds=6)
            await on.passes(7)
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


async def test_first_sound_is_timed_from_the_end_of_what_a_caller_says():
    async with stage() as on:
        await on.speaks("r0", "a0", "Hello.", seconds=0.5)
        on.time.now += 2
        await on.hears("c1", "Where is my order?")
        on.time.now += 0.8
        await on.speaks("r1", "a1", "Let me look.", seconds=1)
        await on.speaks("r2", "a2", "It ships on Friday.", seconds=1)
        on.conversation.read("And the other one?")
        await on.speaks("r3", "a3", "On Monday.", seconds=1)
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


async def test_a_call_without_a_microphone_sends_a_little_silence_once_a_minute(quick):
    """Foundry ends a session that got nothing from us for six minutes. Waiting for a person can take longer."""
    async with stage() as on:
        await on.speaks("r1", "a1", "What can I do for you?", seconds=1)
        await on.passes(1)
        for minutes in (1, 2, 3):
            on.time.now += 60
            await on.passes(1)
            assert len(on.told("input_audio_buffer.append")) == minutes
        assert not any(base64.b64decode(on.told("input_audio_buffer.append")[-1]["audio"]))
        assert on.conversation.quiet_for() > 180, "a caller who has left still counts as quiet"


async def test_a_microphone_keeps_the_call_alive_by_itself(quick):
    async with stage() as on:
        await on.speaks("r1", "a1", "What can I do for you?", seconds=1)
        for _ in range(4):
            on.time.now += 30
            on.conversation.hear(b"\1\0" * 100)
            await on.passes(0.5)
        assert len(on.told("input_audio_buffer.append")) == 4


async def test_quiet_starts_when_playback_ends_and_not_while_a_tool_runs():
    async with stage() as on:
        await on.speaks("r1", "a1", "What can I do for you?", seconds=4)
        on.time.now += 5
        assert on.conversation.quiet_for() == pytest.approx(1)
        await on.does("response.mcp_call.in_progress", item_id="t1")
        assert on.conversation.quiet_for() == 0


async def goodbye(on: Stage, response: str = "r1", *, done: bool = True) -> None:
    await on.does("response.system_tool_arguments.done", item_id="g1", response_id=response, name="end_conversation",
                  arguments="{}")
    if done:
        await on.does("response.done", response={"id": response, "status": "completed"})


async def test_goodbye_plays_to_the_end_even_when_the_service_hangs_up_first(quick):
    async with stage() as on:
        await on.speaks("r1", "a1", "Goodbye, and thanks for calling.", seconds=4, done=False)
        await goodbye(on)
        on.agent.events.put_nowait(None)
        await on.passes(1)
        await on.passes(2, playing=False)  # a short stall
        await on.passes(2.5)
        assert not on.running.done()
        await on.passes(0.5)
        await asyncio.wait_for(on.running, 5)
        assert on.screen.played == 4 * RATE


async def test_nothing_is_asked_after_the_goodbye(quick):
    """The assistant can hang up without another word. That isn't an answer that came to nothing."""
    async with stage() as on:
        on.conversation.read("No, that's all. Bye.")
        await on.passes(0.1)
        await on.does("response.created", response={"id": "r1"})
        await goodbye(on)
        await on.passes(4)
        assert not on.running.done()  # the service needs about three seconds to hang up
        await on.passes(2)
        await asyncio.wait_for(on.running, 5)
        assert len(on.told("response.create")) == 1


async def test_hanging_up_without_a_word_is_not_the_first_of_two_failed_answers(quick):
    async with stage() as on:
        on.conversation.read("No, that's all. Bye.")
        await on.passes(0.1)
        await on.does("response.created", response={"id": "r1"})
        await goodbye(on)
        await on.does("session.end_conversation.cancelled")
        await on.hears("c1", "Wait, where is my order?")
        await on.passes(6)
        await on.speaks("r2", "a2", "It arrives on Friday.", seconds=1)
        await on.passes(3)
        assert on.metrics.failed_answers == 1 and not on.running.done()


@pytest.mark.parametrize("typed", [True, False])
async def test_a_caller_who_goes_on_after_the_goodbye_still_has_the_assistant(quick, typed):
    async with stage() as on:
        await on.speaks("r1", "a1", "Thanks for calling. Goodbye.", seconds=1)
        await on.passes(10)
        await goodbye(on, "r2")
        await on.passes(1)
        if typed:
            on.conversation.read("Wait, the battery of my bike is smoking!")
            await on.passes(0.1)
            assert len(on.told("response.create")) == 1
            await on.does("session.end_conversation.cancelled")
        else:
            await on.does("input_audio_buffer.speech_started", item_id="c1")
            await on.does("session.end_conversation.cancelled")
            await on.passes(7)  # it takes them longer to say it than we would have waited
            await on.does("input_audio_buffer.speech_stopped", item_id="c1")
        await on.speaks("r3", "a3", "Call your emergency number now.", seconds=1)
        await on.passes(10)
        assert not on.running.done()


async def test_the_assistant_hears_that_the_line_is_still_open(quick):
    """Otherwise it only knows that it closed it. It told a caller with another question to call again."""
    async with stage() as on:
        await wraps_up(on)
        await goodbye(on, "r2")
        await on.does("input_audio_buffer.speech_started", item_id="c1")
        await on.does("session.end_conversation.cancelled")
        [note] = on.told("conversation.item.create")
        assert note["item"]["role"] == "system" and "still open" in note["item"]["content"][0]["text"]
        await on.passes(3)
        await on.does("input_audio_buffer.speech_stopped", item_id="c1")
        await on.passes(1.5)
        await on.speaks("r3", "a3", "Shipping is $5.95.", seconds=1)
        await on.passes(5)
        assert not on.told("response.create"), "it answers them anyway"


async def test_words_that_come_too_late_for_the_assistant_go_to_a_person(quick):
    async with stage() as on:
        await on.speaks("r1", "a1", "Goodbye.", seconds=2, done=False)
        await goodbye(on)
        on.agent.events.put_nowait(None)
        await on.passes(1)
        on.conversation.read("Wait, the battery of my bike is smoking!")
        with pytest.raises(LinkError):
            await on.passes(3)
            await asyncio.wait_for(on.running, 5)


async def test_a_goodbye_typed_while_the_assistant_hangs_up_does_not_stop_it(quick):
    async with stage() as on:
        await on.speaks("r1", "a1", "Thanks for calling. Goodbye.", seconds=1)
        await on.passes(10)
        await on.does("response.created", response={"id": "r2"})
        await goodbye(on, "r2", done=False)
        on.conversation.read("Thank you, bye!")
        await on.passes(6)
        await asyncio.wait_for(on.running, 5)
        assert on.conversation.said_goodbye
        assert not on.told("conversation.item.create") and not on.told("response.cancel")


async def wraps_up(on: Stage, heard: float = 2.0) -> None:
    on.conversation.wrapped_up()
    await on.speaks("r1", "a1", "Thanks for calling. Goodbye.", seconds=2)
    await on.passes(heard)


@pytest.mark.parametrize(("they", "heard", "over"), [
    ("Thanks, bye!", 0.5, True), ("Thanks, bye!", 0, False), ("", 2, True), ("", 1, False), (None, 2, False),
    ("Wait, where is my order?", 2, False), ("5.", 2, True), ("Why?", 2, True), ("5 days?", 2, False)])
async def test_the_call_ends_when_both_have_said_goodbye(quick, they, heard, over):
    """Nobody has to say anything to a goodbye, so a cough is enough. But they have to know that the call is over."""
    async with stage() as on:
        await wraps_up(on, heard)
        await on.hears("c1", they)
        await on.passes(3)
        assert on.running.done() == over


async def test_only_a_spoken_word_after_the_goodbye_can_be_a_misheard_bye(quick):
    """Before the goodbye, "5" answers a question. And whoever types it means it."""
    async with stage() as on:
        await on.speaks("r1", "a1", "How many would you like to return?", seconds=1)
        await on.hears("c1", "5.")
        assert on.metrics.wishes == 1
        await wraps_up(on)
        assert on.conversation.finished
        on.conversation.read("5")
        assert not on.conversation.finished


@pytest.mark.parametrize("before", ["", "Thanks, bye!", "the assistant hangs up"])
@pytest.mark.parametrize("typed", [False, True])
async def test_a_caller_who_did_not_catch_the_goodbye_hears_it_again(quick, typed, before):
    """We took "Sorry, what did you say?" for a new wish, so we stopped the assistant from hanging up after that, and
    it said its goodbye three times."""
    async with stage() as on:
        await wraps_up(on)
        if before.startswith("Thanks"):
            await on.hears("c0", before)
        elif before:
            await goodbye(on, "r2")
            await on.does("session.end_conversation.cancelled")
        if typed:
            on.conversation.read("Sorry, what did you say?")
        else:
            await on.hears("c1", "Sorry, what did you say?")
        await on.passes(1.5)
        assert on.conversation.finished and not on.conversation.said_goodbye
        await on.speaks("r3", "a3", "I said: thanks for calling. Goodbye.", seconds=1)
        await on.passes(4)
        assert not on.running.done() and on.conversation.quiet_for() > 2
        await on.hears("c2", "Oh. Bye!")
        await on.passes(3)
        assert on.running.done()


async def test_nobody_is_cut_off_before_they_have_heard_the_goodbye_again(quick):
    async with stage() as on:
        await wraps_up(on)
        await on.hears("c1", "Pardon?")
        await goodbye(on, "r2")
        assert on.conversation.hasty
        on.conversation.stay_on()
        await on.passes(0.3)
        assert on.told("conversation.item.create")[-1]["item"]["content"][0]["text"] == "Pardon?"
        await on.does("session.end_conversation.cancelled")
        await on.speaks("r3", "a3", "Thanks for calling. Goodbye.", seconds=1)
        await goodbye(on, "r4")
        assert not on.conversation.hasty
        await on.passes(10)
        assert on.running.done()


async def test_a_question_instead_of_the_goodbye_leaves_the_line_open(quick):
    async with stage() as on:
        await wraps_up(on)
        await on.hears("c1", "Sorry, what was that?")
        await on.speaks("r2", "a2", "I asked if there's anything else. Is there?", seconds=1)
        await on.passes(2)
        assert not on.conversation.finished
        await on.hears("c2", "No, thanks.")
        await on.passes(3)
        assert not on.running.done()


async def asks_whether_to_hang_up(on: Stage, response: str = "r1") -> None:
    """The answer only comes after a silence. Until then, only the first of these events says which tool it is."""
    await on.does("response.output_item.added", response_id=response,
                  item={"id": "h1", "type": "mcp_call", "name": "wait_after_goodbye"})
    await on.does("response.mcp_call_arguments.done", response_id=response, item_id="h1")
    await on.does("response.mcp_call.in_progress", item_id="h1")


async def test_a_hang_up_that_waits_for_the_caller_does_not_count_as_work(quick):
    """The assistant asks in the same breath as its goodbye. The caller saw that it was working on something, and the
    line stayed open until the tool had answered."""
    async with stage() as on:
        on.conversation.wrapped_up()
        await on.speaks("r1", "a1", "Thanks for calling. Goodbye.", seconds=2, done=False)
        await asks_whether_to_hang_up(on)
        await on.does("response.done", response={"id": "r1", "status": "completed"})
        await on.passes(5)
        assert on.conversation.quiet_for() == pytest.approx(3, abs=0.2)
        assert [line for line in on.screen.received if line["type"] == "working"][-1]["on"] is False
        await on.does("response.mcp_call.completed", item_id="h1")
        await on.passes(7)
        assert on.conversation.quiet_for() == pytest.approx(10, abs=0.3) and not on.told("response.create")


async def test_a_hang_up_can_begin_to_wait_before_we_know_that_it_is_one(quick):
    """Foundry runs a tool at once, but only tells us about it, and about the goodbye before it, when the last answer is
    complete. So the hang-up waited for itself, and the line stayed open for 24 seconds."""
    async with stage() as on:
        await on.speaks("r1", "a1", "As I said, it's on its way.", seconds=2, done=False)
        on.conversation.wrapped_up()
        await on.does("response.mcp_call.in_progress", item_id="h1")
        assert on.witness.answering
        await on.does("response.done", response={"id": "r1", "status": "completed"})
        await on.speaks("r2", "a2", "Thanks for calling. Goodbye.", seconds=2, done=False)
        await on.does("response.output_item.added", response_id="r2",
                      item={"id": "h1", "type": "mcp_call", "name": "wait_after_goodbye"})
        await on.does("response.mcp_call_arguments.done", response_id="r2", item_id="h1")
        await on.does("response.done", response={"id": "r2", "status": "completed"})
        assert not on.witness.busy and not on.witness.answering


async def test_two_hang_ups_can_wait_at_once(quick):
    """The assistant asks again when the caller answers its goodbye. The first one is no reason to expect anything."""
    async with stage() as on:
        await wraps_up(on)
        for tool in ("h1", "h2"):
            await on.does("response.created", response={"id": f"r-{tool}"})
            await on.does("response.output_item.added", response_id=f"r-{tool}",
                          item={"id": tool, "type": "mcp_call", "name": "wait_after_goodbye"})
            await on.does("response.mcp_call_arguments.done", response_id=f"r-{tool}", item_id=tool)
            await on.does("response.mcp_call.in_progress", item_id=tool)
            await on.does("response.done", response={"id": f"r-{tool}", "status": "completed"})
        await on.does("response.mcp_call.completed", item_id="h1")
        assert not on.witness.busy


async def test_asking_whether_to_hang_up_is_an_answer_too(quick):
    """We told the assistant something, and it had nothing to say to that. So we don't ask again."""
    async with stage() as on:
        await wraps_up(on)
        on.conversation.note("call", {"status": "ok", "next": "Use this call_ref with every tool."})
        await on.passes(0.1)
        await on.does("response.created", response={"id": "r2"})
        await asks_whether_to_hang_up(on, "r2")
        await on.does("response.done", response={"id": "r2", "status": "completed"})
        await on.passes(3)
        assert not on.metrics.failed_answers and len(on.told("response.create")) == 1


async def test_a_question_after_the_goodbye_is_answered_while_the_hang_up_still_waits(quick):
    async with stage() as on:
        on.conversation.wrapped_up()
        await on.speaks("r1", "a1", "Thanks for calling. Goodbye.", seconds=2, done=False)
        await asks_whether_to_hang_up(on)
        await on.does("response.done", response={"id": "r1", "status": "completed"})
        await on.passes(3)
        on.conversation.read("Wait, where is my order?")
        await on.passes(0.3)
        assert len(on.told("response.create")) == 1
        await on.does("response.mcp_call.completed", item_id="h1")
        await on.passes(6)
        assert len(on.told("response.create")) == 2, "nothing had answered them, so we ask again"


async def test_a_hang_up_before_the_goodbye_is_a_tool_like_any_other(quick):
    """It's refused, and the caller waits for what the assistant says next."""
    async with stage() as on:
        await on.does("response.created", response={"id": "r1"})
        await asks_whether_to_hang_up(on)
        await on.does("response.mcp_call.completed", item_id="h1")
        await on.does("response.done", response={"id": "r1", "status": "completed"})
        await on.passes(4)
        assert on.conversation.quiet_for() == 0
        await on.passes(2)
        assert len(on.told("response.create")) == 1


async def test_whoever_asks_something_after_the_goodbye_is_busy_until_they_have_the_answer(quick):
    """The hang-up that waits for them isn't, or it would wait for itself."""
    async with stage() as on:
        def now():
            return on.witness.busy, on.witness.went_on
        await wraps_up(on)
        await asks_whether_to_hang_up(on)
        assert now() == (False, False)
        await on.does("input_audio_buffer.speech_started", item_id="c1")
        assert now() == (True, False)
        await on.does("input_audio_buffer.speech_stopped", item_id="c1")
        assert now() == (True, False), "nobody knows yet what they said"
        await on.does("conversation.item.input_audio_transcription.completed", item_id="c1", transcript="Any fees?")
        assert now() == (True, True)
        await on.does("response.created", response={"id": "r2"})
        await on.does("response.mcp_call_arguments.done", response_id="r2", item_id="t1")
        await on.does("response.done", response={"id": "r2", "status": "completed"})
        await on.does("response.mcp_call.in_progress", item_id="t1")
        await on.passes(3)
        await on.does("response.mcp_call.completed", item_id="t1")
        assert now() == (True, True)
        await on.speaks("r3", "a3", "No, none.", seconds=2)
        assert now() == (False, True)
        await asks_whether_to_hang_up(on)
        assert now() == (False, True)
        await on.does("input_audio_buffer.speech_started", item_id="c2")
        assert now() == (True, True)
        on.conversation.stop()  # a person takes over
        await on.running
        assert now() == (False, True)


async def test_in_another_language_only_the_assistant_knows_whether_they_went_on(quick):
    async with stage() as on:
        on.conversation.language = "Spanish"
        await wraps_up(on)
        await on.hears("c1", "Gracias, adiós")
        await on.does("response.created", response={"id": "r2"})
        await on.does("response.done", response={"id": "r2", "status": "completed"})
        await on.passes(1.5)
        assert (on.witness.busy, on.witness.went_on) == (False, False)
        on.conversation.waited()
        await on.passes(3)
        assert not on.running.done()


async def test_an_assistant_that_cannot_decide_does_not_keep_the_line_open(quick):
    """It asked 30 times whether it may hang up. The caller still has to hear its goodbye to the end, and may want to
    answer that."""
    async with stage() as on:
        await wraps_up(on, heard=1)
        on.conversation.waited()
        for response in ("r2", "r3"):
            await on.does("response.created", response={"id": response})
            await asks_whether_to_hang_up(on, response)
            await on.does("response.done", response={"id": response, "status": "cancelled"})
        assert len(on.told("response.cancel")) == 2
        await on.passes(4.5)
        assert not on.running.done() and "flush" not in [line["type"] for line in on.screen.received]
        await on.passes(1)
        assert on.running.done()


@pytest.mark.parametrize("they", ["Wait, where is my order?", "Sorry, what did you say?", "are still talking"])
async def test_a_caller_who_answers_the_goodbye_in_the_last_moment_is_not_cut_off(quick, they):
    async with stage() as on:
        await wraps_up(on)
        if they == "are still talking":
            await on.does("input_audio_buffer.speech_started", item_id="c1")
        else:
            await on.hears("c1", they)
        on.conversation.waited()
        await on.passes(3)
        assert not on.running.done()


async def test_a_goodbye_is_not_answered(quick):
    """The model asked for a person because the line was still open, and a caller who was done got one."""
    async with stage() as on:
        await wraps_up(on)
        await on.does("input_audio_buffer.speech_started", item_id="c1")
        await on.does("input_audio_buffer.speech_stopped", item_id="c1")
        await on.does("response.created", response={"id": "r2"})
        await on.does("conversation.item.input_audio_transcription.completed", item_id="c1", transcript="Thanks, bye!")
        assert len(on.told("response.cancel")) == 1
        await on.does("response.done", response={"id": "r2", "status": "cancelled"})
        await on.does("response.created", response={"id": "r3"})  # it had already used a tool
        assert len(on.told("response.cancel")) == 2
        await on.passes(1.5)
        assert not on.running.done()
        await on.passes(1)
        await asyncio.wait_for(on.running, 5)


@pytest.mark.parametrize(("then", "over"), [
    ("Bye.", True), ("", True), (None, False), ("Wait, where is my order?", False)])
async def test_a_goodbye_in_two_breaths_ends_the_call(quick, then, over):
    """At any sound the service takes the hang-up back. The model then said again and again that it was hanging up."""
    async with stage() as on:
        await on.speaks("r1", "a1", "Thanks for calling. Goodbye.", seconds=1)
        await on.passes(2)
        await on.hears("c1", "Thanks, that's all.")
        await goodbye(on, "r2")
        await on.does("session.end_conversation.cancelled")
        await on.hears("c2", then)
        await on.passes(3)
        assert on.running.done() == over


async def test_nobody_is_cut_off_while_they_are_still_talking(quick):
    async with stage() as on:
        await wraps_up(on)
        await on.does("input_audio_buffer.speech_started", item_id="c1")
        await on.does("input_audio_buffer.speech_stopped", item_id="c1")
        await on.does("input_audio_buffer.speech_started", item_id="c2")
        await on.does("conversation.item.input_audio_transcription.completed", item_id="c1", transcript="Bye.")
        await on.passes(3)
        assert not on.running.done()
        await on.does("input_audio_buffer.speech_stopped", item_id="c2")
        await on.does("conversation.item.input_audio_transcription.completed", item_id="c2", transcript="")
        await on.passes(3)
        assert on.running.done()


@pytest.mark.parametrize("what", ["says", "types", "presses"])
async def test_a_caller_can_go_on_after_both_have_said_goodbye(quick, what):
    async with stage() as on:
        await wraps_up(on)
        await on.hears("c1", "Thanks, bye!")
        await on.passes(1.5)
        match what:
            case "says":
                await on.does("input_audio_buffer.speech_started", item_id="c2")
            case "types":
                on.conversation.read("Wait, where is my order?")
            case "presses":
                on.conversation.note("handoff", {"status": "waiting"})
        await on.passes(4)
        await on.speaks("r2", "a2", "One moment.", seconds=1)
        assert not on.running.done() and not on.told("response.cancel")
        assert not on.metrics.first_audio_ms  # nobody waited for an answer to the goodbye


@pytest.mark.parametrize("who", ["we", "the assistant"])
async def test_a_line_that_ends_after_both_have_said_goodbye_is_not_a_failure(quick, who):
    async with stage() as on:
        await wraps_up(on)
        if who == "we":
            await on.hears("c1", "Thanks, bye!")
        else:
            await goodbye(on, "r2")
            on.conversation.note("handoff", {"status": "waiting"})  # the service hangs up all the same
        on.agent.events.put_nowait(None)
        await asyncio.wait_for(on.running, 5)


async def test_an_answer_to_the_goodbye_is_not_cut_off_once_it_has_begun(quick):
    """Now and then, the words of the caller come seconds late."""
    async with stage() as on:
        await wraps_up(on)
        await on.does("input_audio_buffer.speech_started", item_id="c1")
        await on.does("input_audio_buffer.speech_stopped", item_id="c1")
        on.conversation.wrapped_up()  # the model likes to do that again
        await on.speaks("r2", "a2", "Take care. Goodbye.", seconds=2, done=False)
        await on.does("conversation.item.input_audio_transcription.completed", item_id="c1", transcript="Thanks, bye!")
        await on.passes(3)
        assert on.screen.played == 4 * RATE and not on.running.done() and not on.told("response.cancel")
        await on.passes(1.5)
        await asyncio.wait_for(on.running, 5)


@pytest.mark.parametrize("they", ["", "Okay."])
async def test_a_caller_cannot_answer_a_goodbye_that_they_have_not_heard(quick, they):
    async with stage() as on:
        await wraps_up(on)
        await on.hears("c1", "Wait, where is my order?")
        await on.speaks("r2", "a2", "It arrives on Friday.", seconds=1)
        await on.passes(2)
        on.conversation.wrapped_up()
        if not they:
            await on.speaks("r3", "a3", "Thanks", seconds=0.3, done=False)
        await on.hears("c2", they)
        await on.passes(3)
        assert not on.running.done()


async def test_a_typed_goodbye_does_not_cut_off_the_assistants(quick):
    async with stage() as on:
        await wraps_up(on, heard=1)
        on.conversation.read("Thank you, bye!")
        await on.passes(2)
        assert on.screen.played == 2 * RATE and not on.running.done()
        await on.passes(2)
        await asyncio.wait_for(on.running, 5)
        assert not on.told("conversation.item.create")


async def test_only_the_words_of_the_caller_stop_the_assistant_from_hanging_up(quick):
    async with stage() as on:
        await on.speaks("r1", "a1", "Thanks for calling. Goodbye.", seconds=1)
        await on.passes(10)
        await on.hears("c1", "Wait, one more thing. How much is express delivery?")
        await goodbye(on, "r2")
        on.conversation.stay_on()
        await on.passes(0.3)
        note, words = (item["item"] for item in on.told("conversation.item.create"))
        assert "still open" in note["content"][0]["text"] and note["role"] == "system"
        assert (words["role"], words["content"][0]["text"]) == (
            "user", "Wait, one more thing. How much is express delivery?")
        await on.does("session.end_conversation.cancelled")
        await on.speaks("r3", "a3", "Express delivery is $15.", seconds=1)
        await on.passes(10)
        await on.hears("c2", "")
        await on.passes(3)
        assert not on.running.done()


@pytest.mark.parametrize(("asks", "time_to_think"), [("Would you like me to get an associate?", True),
                                                     ("One moment.", False)])
async def test_yes_to_the_offer_of_a_person_is_not_a_goodbye(quick, asks, time_to_think):
    """After the goodbye we ask the model if they really want one, so it may ask them. We hung up on their yes."""
    async with stage() as on:
        await wraps_up(on)
        await on.hears("c1", "Could somebody look into that?")
        on.conversation.wrapped_up(asked_back=True)
        await on.speaks("r2", "a2", asks, seconds=2)
        await on.passes(2.5)
        assert on.conversation.finished != time_to_think
        await on.hears("c2", "Sure, thank you.")
        await on.speaks("r3", "a3", "I'm getting an associate for you now.", seconds=1)
        await on.passes(3)
        assert not on.running.done() and not on.told("response.cancel")


@pytest.mark.parametrize("before", [True, False])
@pytest.mark.parametrize("what", ["types", "presses"])
async def test_what_a_caller_does_while_the_assistant_wraps_up_keeps_the_line_open(quick, what, before):
    async with stage() as on:
        await on.does("response.created", response={"id": "r1"})
        await on.does("response.mcp_call.in_progress", item_id="t1")
        if not before:
            on.conversation.wrapped_up()
        if what == "types":
            on.conversation.read("Wait, where is my order?")
        else:
            on.conversation.note("keypad", {"status": "verified"})
        if before:
            on.conversation.wrapped_up()
        await on.does("response.mcp_call.completed", item_id="t1")
        await on.does("response.done", response={"id": "r1", "status": "completed"})
        await on.speaks("r2", "a2", "Thanks for calling. Goodbye.", seconds=1)
        await on.passes(2)
        assert not on.conversation.finished
        await on.hears("c1", "Okay, thanks.")
        await on.passes(3)
        assert not on.running.done()


async def test_a_note_about_the_call_itself_does_not_keep_the_line_open(quick):
    async with stage() as on:
        await wraps_up(on)
        await on.hears("c1", "Thanks, bye!")
        on.conversation.note("call", {"status": "ok", "next": "Use this call_ref with every tool."})
        await on.passes(3)
        await asyncio.wait_for(on.running, 5)


async def test_a_thank_you_does_not_take_back_what_they_asked_before(quick):
    async with stage() as on:
        await on.speaks("r1", "a1", "Thanks for calling. Goodbye.", seconds=1)
        await on.passes(10)
        await on.hears("c1", "Wait, how much is express delivery?")
        await on.passes(0.5)
        await on.hears("c2", "Thanks.")
        await goodbye(on, "r2")
        on.conversation.stay_on()
        await on.passes(0.3)
        words = on.told("conversation.item.create")[-1]["item"]
        assert (words["role"], words["content"][0]["text"]) == ("user", "Wait, how much is express delivery?")
        await on.does("session.end_conversation.cancelled")
        await on.speaks("r3", "a3", "Express delivery is $15.", seconds=1)
        await on.passes(2)
        await on.hears("c3", "Thanks.")
        await goodbye(on, "r4")
        on.conversation.stay_on()
        assert on.conversation.said_goodbye  # they had their answer, so this time it's right


ANSWER = {"id": "r1", "output": []}
RATE_LIMIT = {"type": "error", "error": {"code": "rate_limit_exceeded", "message": "Try again in 20 seconds."}}


@pytest.mark.parametrize(("when_asked", "why"), [
    ([], "twice in a row"),
    ([RATE_LIMIT], "twice in a row"),
    ([{"type": "response.created", "response": ANSWER},
      {"type": "response.done", "response": {**ANSWER, "status": "incomplete"}}], "twice in a row"),
    ([{"type": "response.created", "response": ANSWER},
      {"type": "response.output_text.done", "response_id": "r1", "item_id": "a1", "text": ""},
      {"type": "response.done", "response": {**ANSWER, "status": "completed"}}], "twice in a row"),
    ([{"type": "response.created", "response": ANSWER}], "in the middle of an answer"),
])
async def test_a_silent_agent_is_a_broken_one(quick, when_asked, why):
    """It's still connected, but the caller would wait forever."""
    async with stage() as on:
        on.agent.when_asked = when_asked
        await on.hears("c1", "Where is my order?")
        assert on.conversation.quiet_for() == 0
        with pytest.raises(LinkError, match=why):
            await on.passes(25)
            await asyncio.wait_for(on.running, 5)


async def test_an_agent_that_never_says_hello_is_a_broken_one(quick):
    async with stage() as on:
        await on.passes(14)
        assert not on.told("response.create")
        with pytest.raises(LinkError, match="twice in a row"):
            await on.passes(10)
            await asyncio.wait_for(on.running, 5)


async def test_one_missed_answer_is_asked_for_again(quick):
    async with stage() as on:
        for turn in ("1", "2"):
            await on.hears(f"c{turn}", "Where is my order?")
            await on.passes(6)
            assert len(on.told("response.create")) == int(turn)
            await on.speaks(f"r{turn}", f"a{turn}", "It arrives on Friday.", seconds=2)
            await on.passes(3)
        assert on.metrics.failed_answers == 2 and not on.running.done()


@pytest.mark.parametrize(("then", "failed"), [("It arrives on Friday.", 0), ("", 1)])
async def test_an_empty_answer_has_only_failed_if_nothing_follows(quick, then, failed):
    """The service sometimes ends an answer before the first word, and begins the real one by itself right after."""
    async with stage() as on:
        on.conversation.read("Where is my order?")
        await on.passes(0.3)
        await on.does("response.created", response={"id": "r1"})
        await on.does("response.done", response={"id": "r1", "status": "completed"})
        if then:
            await on.speaks("r2", "a2", then, seconds=1)
        else:
            await on.does("response.created", response={"id": "r2"})
            await on.does("response.done", response={"id": "r2", "status": "completed"})
        await on.passes(3)
        assert on.metrics.failed_answers == failed and len(on.told("response.create")) == 1 + failed


@pytest.mark.parametrize(("said", "asked"), [(None, 1), ("I'll take the late fee off. Should I go ahead?", 0)])
async def test_a_caller_who_got_no_words_at_all_is_answered_after_all(quick, said, asked):
    """The service answers speech by itself. If it stops without a word, it may be right, but not when they wait."""
    async with stage() as on:
        await on.hears("c1", "Waive the fee, and dispute the charge.")
        if said:
            await on.speaks("r1", "a1", said, seconds=1)
        await on.does("response.created", response={"id": "r2"})
        await on.does("response.done", response={"id": "r2", "status": "completed"})
        await on.passes(1.5)
        assert not on.told("response.create")
        await on.passes(2.5)
        assert len(on.told("response.create")) == on.metrics.failed_answers == asked


async def test_an_assistant_without_words_goes_to_a_person_after_the_second_try(quick):
    async with stage() as on:
        on.agent.when_asked = [{"type": "response.created", "response": ANSWER},
                               {"type": "response.done", "response": {**ANSWER, "status": "completed"}}]
        await on.hears("c1", None)
        await on.does("response.created", response={"id": "r0"})
        await on.does("response.done", response={"id": "r0", "status": "completed"})
        with pytest.raises(LinkError, match="twice in a row"):
            await on.passes(6)
            await asyncio.wait_for(on.running, 5)


@pytest.mark.parametrize("typed", [False, True])
async def test_an_assistant_without_words_is_not_broken_while_a_person_is_on_the_way(quick, typed):
    """It said that it's getting somebody, and was told to leave it at that. Then they ask again."""
    async with stage() as on:
        on.person_coming = True
        empty = [{"type": "response.created", "response": ANSWER},
                 {"type": "response.done", "response": {**ANSWER, "status": "completed"}}]
        on.agent.when_asked = empty
        if typed:
            on.conversation.read("Connect me with an associate.")
        else:
            await on.hears("c1", "Connect me with an associate.")
            await on.does("response.created", response={"id": "r0"})
            await on.does("response.done", response={"id": "r0", "status": "completed"})
        await on.passes(1.5)
        assert not any(item["item"]["role"] == "system" for item in on.told("conversation.item.create"))
        on.agent.when_asked = []
        await on.passes(1)
        words = json.loads(on.told("conversation.item.create")[-1]["item"]["content"][0]["text"])
        assert words["say"] == "An associate is on the way. You can keep talking to me while you wait."
        await on.speaks("r2", "a2", words["say"], seconds=3)
        await on.passes(10)
        assert on.metrics.failed_answers == 0 and len(on.told("response.create")) == 1 + typed
        assert not on.running.done()


async def test_an_assistant_that_cannot_even_say_that_a_person_is_coming_is_broken(quick):
    async with stage() as on:
        on.person_coming = True
        on.agent.when_asked = [{"type": "response.created", "response": ANSWER},
                               {"type": "response.done", "response": {**ANSWER, "status": "completed"}}]
        await on.hears("c1", "Connect me with an associate.")
        await on.does("response.created", response={"id": "r0"})
        await on.does("response.done", response={"id": "r0", "status": "completed"})
        with pytest.raises(LinkError, match="twice in a row"):
            await on.passes(8)
            await asyncio.wait_for(on.running, 5)


async def test_words_that_come_after_their_answer_do_not_need_another(quick):
    """The transcript once took three seconds."""
    async with stage() as on:
        await on.does("input_audio_buffer.speech_started", item_id="c1")
        await on.passes(1)
        await on.does("input_audio_buffer.speech_stopped", item_id="c1")
        await on.passes(0.5)
        await on.speaks("r1", "a1", "It arrives on Friday.", seconds=1)
        await on.does("conversation.item.input_audio_transcription.completed", item_id="c1",
                      transcript="Where is my order?")
        await on.passes(6)
        assert not on.told("response.create")


FILTERED = {"status": "incomplete", "status_details": {"type": "incomplete", "reason": "content_filter"}}


@pytest.mark.parametrize("how", ["typed", "spoken"])
async def test_what_the_safety_filter_stopped_is_not_asked_again(quick, how):
    """The filter only checks what is new. Asking again would get an answer to the very words it had stopped."""
    async with stage() as on:
        for turn in ("1", "2"):
            if how == "typed":
                on.conversation.read("Something the filter doesn't like")
            else:
                await on.hears(f"c{turn}", "Something the filter doesn't like")
            await on.passes(0.3)
            asked = len(on.told("response.create"))
            said = on.told("conversation.item.create")[-1]["item"]["id"] if how == "typed" else f"c{turn}"
            await on.does("response.created", response={"id": f"r{turn}"})
            await on.does("response.done", response={"id": f"r{turn}", **FILTERED})
            assert on.told("conversation.item.delete")[-1]["item_id"] == said
            note = json.loads(on.told("conversation.item.create")[-1]["item"]["content"][0]["text"])
            assert note["event"] == "safety_filter" and ("request_handoff" in note["next"]) == (turn == "2")
            assert len(on.told("response.create")) == asked
            await on.passes(1.5)
            assert len(on.told("response.create")) == asked + 1
            await on.speaks(f"a{turn}", f"a{turn}", "Sorry, I didn't get that.", seconds=1)
            await on.passes(3)
        assert len(on.told("conversation.item.delete")) == 2 and not on.running.done()


async def test_the_rest_of_an_answer_the_safety_filter_stopped_is_not_played(quick):
    async with stage() as on:
        await on.hears("c1", "What does my claim say?")
        await on.does("response.created", response={"id": "r1"})
        await on.does("response.mcp_call.in_progress", item_id="t1")
        await on.does("response.mcp_call.completed", item_id="t1")
        await on.does("response.done", response={"id": "r1", "status": "completed"})
        await on.speaks("r2", "a2", "Your claim says that the dog", seconds=3, done=False)
        await on.passes(1)
        await on.does("response.done", response={"id": "r2", **FILTERED})
        assert {"type": "flush"} in on.screen.received
        assert [cut["audio_end_ms"] for cut in on.told("conversation.item.truncate")] == [1000]
        assert not on.told("conversation.item.delete")  # the filter had let the question through
        await on.passes(1.5)
        assert len(on.told("response.create")) == 1


VERIFIED = {"status": "verified", "say": "Thanks, Casey. You're verified."}


@pytest.mark.parametrize("before", [None, "completed", "cancelled"])
async def test_an_assistant_that_stops_after_the_code_is_asked_to_go_on(quick, before):
    async with stage() as on:
        if before:  # an answer from before the code, which doesn't count
            await on.speaks("r0", "a0", "Please type your code. Do you see the keypad?", seconds=2, done=False)
        on.conversation.note("keypad", VERIFIED)
        if before:
            await on.does("response.done", response={"id": "r0", "status": before})
        await on.passes(0.3)
        assert len(on.told("response.create")) == 1
        await on.speaks("r1", "a1", "Thanks, Casey. You're verified.", seconds=2)
        await on.passes(1)
        assert len(on.told("response.create")) == 2
        await on.speaks("r2", "a2", "One moment.", seconds=1)
        await on.passes(10)
        assert len(on.told("response.create")) == 2 and on.conversation.quiet_for() > 5  # once is enough


@pytest.mark.parametrize("how", ["with a question", "with a tool", "in a second answer"])
async def test_an_assistant_that_goes_on_after_the_code_is_left_alone(quick, how):
    async with stage() as on:
        on.conversation.note("keypad", VERIFIED)
        await on.passes(0.3)
        if how == "with a question":
            await on.speaks("r1", "a1", "Thanks, Casey. You're verified. Which jacket is it?", seconds=3)
        else:
            await on.speaks("r1", "a1", "Thanks, Casey. You're verified.", seconds=2, done=how != "with a tool")
            answer = "r1"
            if how == "in a second answer":  # the service starts that one by itself
                answer = "r2"
                await on.does("response.created", response={"id": answer})
            await on.does("response.mcp_call_arguments.done", item_id="t1")
            await on.does("response.done", response={"id": answer, "status": "completed"})
            await on.does("response.mcp_call.in_progress", item_id="t1")
            await on.does("response.mcp_call.completed", item_id="t1")
            await on.speaks("r3", "a3", "It arrives on Friday.", seconds=2)
        await on.passes(10)
        assert len(on.told("response.create")) == 1


async def test_noise_needs_no_answer(quick):
    async with stage() as on:
        await on.speaks("r1", "a1", "Hello. How can I help?", seconds=1)
        for turn in range(3):
            await on.hears(f"c{turn}", " ")
            await on.passes(6)
        await on.hears("c4", " ")  # a service that answers it anyway, with nothing
        await on.does("response.created", response={"id": "r2"})
        await on.does("response.done", response={"id": "r2", "status": "completed"})
        await on.passes(20)
        assert not on.told("response.create") and on.conversation.quiet_for() == pytest.approx(20, abs=0.2)


async def test_no_line_stays_open_when_the_agent_is_gone():
    async with stage() as on:
        await on.speaks("r1", "a1", "Your order ships", seconds=2, done=False)
        await on.does("input_audio_buffer.speech_started", item_id="c1")
        on.agent.events.put_nowait(None)
        with pytest.raises(LinkError):
            await asyncio.wait_for(on.running, 5)
        shown = {line["id"]: line for line in on.screen.received if line["type"] == "caption"}
        assert (shown["a1"]["text"], shown["a1"]["final"], shown["a1"]["cut"]) == ("Your order ships", True, True)
        assert (shown["c1"]["text"], shown["c1"]["final"]) == ("", True)
        assert [line for line in on.screen.received if line["type"] == "working"][-1]["on"] is False


@pytest.mark.parametrize(("events", "why"), [
    ([None], "without a goodbye"),
    ([{"type": "mcp_list_tools.failed", "item_id": "tools"}], "couldn't load its tools"),
    ([{"type": "error", "error": {"code": "tool_credential_unresolved", "param": "tools", "message": "Dropped."}}],
     "couldn't load its tools"),
    ([{"type": "response.done", "response": {"id": f"r{n}", "status": "failed"}} for n in (1, 2)], "twice in a row"),
])
async def test_a_broken_session_is_reported(events, why):
    async with stage() as on:
        for event in events:
            on.agent.events.put_nowait(event)
        with pytest.raises(LinkError, match=why):
            await asyncio.wait_for(on.running, 5)


async def test_a_tool_that_only_works_on_the_phone_is_not_missed(caplog):
    """Foundry says this at the start of each of these calls when the assistant also answers a phone number."""
    async with stage() as on:
        await on.does("error", error={
            "type": "invalid_request_error", "code": "tool_unsupported", "param": "tools", "tool_type": "system",
            "message": "The declared phone tool exceeds the selected provider's capabilities."})
        await on.speaks("r1", "a1", "Hi, this is Ava.", seconds=0.1)
        assert on.screen.sound and not on.running.done() and not caplog.text


@pytest.mark.parametrize(("arguments", "language"), [
    ('{"language": "es", "reason": "They asked for it."}', ["es"]), ('{"language": "ES-mx"}', ["es"]),
    ('{"language": "Spanish"}', []), ('{"language": null}', []), ('{"reason": "They asked for it."}', []),
    ('{"langu', [])])
async def test_the_assistant_goes_on_in_another_language(arguments, language):
    async with stage() as on:
        await on.does("response.created", response={"id": "r1"})
        await on.does("response.system_tool_arguments.done", response_id="r1", item_id="s1", name="language_detection",
                      arguments=arguments)
        await on.does("response.done", response={"id": "r1", "status": "completed"})
        assert on.languages == language and not on.running.done()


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
    floor.response_started()  # to something the caller said, at the same moment
    floor.rejected()
    time.now += 1.1
    assert not floor.ask()
    floor.acts()
    floor.response_ended()
    assert floor.ask()


def test_an_answer_that_was_only_slow_is_not_asked_for_again():
    time = Time()
    floor = Floor(time)
    floor.added("n1")
    assert floor.ask()
    time.now += 5
    assert floor.ask()
    floor.response_started()  # to the first request
    floor.rejected()          # the second one
    floor.acts()
    floor.response_ended()
    time.now += 2
    assert not floor.ask() and not floor.taken


def test_an_answer_that_goes_on_after_a_tool_has_time_to_begin():
    time = Time()
    floor = Floor(time)
    floor.response_started()
    floor.tool_started("t1")
    floor.tool_ended("t1")
    for _ in range(3):  # it's still talking
        time.now += 3
        floor.goes_on()
    floor.response_ended()
    assert not floor.ask()
    time.now += 5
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
