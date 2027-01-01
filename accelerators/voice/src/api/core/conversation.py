"""The assistant's half of a call: the voice agent's events in; the caller's audio, text and screen events out.

Everything runs on the event loop, and no handler waits. They update state and queue messages, so nobody's audio is held
up by a slow page or a slow tool.

Audio arrives faster than it plays, so this module keeps track of what the caller has heard, which their page reports
(`playback.py`). That matters twice: when they interrupt, the model has to know where it stopped, and a yes only counts
after the question was heard. A caller who reads instead of listening has heard a line as soon as their page has shown
all of it.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import math
import re
import time
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

import anyio

from .calls import random_id
from .captions import ASSISTANT, CALLER, Captions
from .consent import Turn, Witness
from .handoff import KEEP_TALKING
from .line import Line
from .links import Link, LinkError, check_tools
from .playback import RATE, Playback
from .replies import asks_again, says_goodbye
from .speech import translated
from .turns import Floor

log = logging.getLogger("voice.conversation")

BYTES_PER_SECOND = 2 * RATE
STARTUP_SECONDS = 15.0
TOOLS_SECONDS = 8.0        # after this, talk even if the service never said that its tools are ready
GOODBYE_SECONDS = 5.0      # the service hangs up after end_conversation; if it doesn't, we do
PARTING_SECONDS = 2.0      # after both have said goodbye, in case they think of something else
UNANSWERED_SECONDS = 2.0   # after an answer without words. Often it still goes on by itself, so we don't ask at once
AUDIO_BACKLOG = 500        # messages waiting for the voice agent, about ten seconds
AUDIO_HEAD_START = 5.0     # seconds of audio a page may send ahead of real time
TICK = 0.25                # seconds
SILENCE = base64.b64encode(bytes(int(TICK * BYTES_PER_SECOND))).decode()
CUT_OFF = 2.0              # seconds without any audio, not even silence, in the middle of the caller's turn
KEEP_ALIVE = 60.0          # and in any call: Foundry ends a session that got nothing from us for six minutes
SAMPLES = 200
HARMLESS = ("response_cancel_not_active",
            "tool_unsupported")  # an assistant that Foundry also puts on the phone has tools that only work there
_LANGUAGE = re.compile(r"[a-z]{2,3}(?![a-z])")  # the code of a language, without the country
_MISHEARD = re.compile(r"\W*(5|five|by|buy|why)\W*", re.I)  # how a short "Bye." is sometimes written down
STILL_OPEN = {"status": "open", "next": (
    "You didn't hang up: the line is still open, and the caller isn't done. Help them with what they say next, as in "
    "any call. If it's only a goodbye, call wait_after_goodbye.")}
STOPPED = ("The safety filter stopped what the caller just said, or your answer to it, so you can't read it. Say "
           "that you didn't get that, that they should call their emergency number if anyone is in danger, and that "
           "they can say it in other words.")
STOPPED_AGAIN = ("The safety filter stopped something again, so the caller can't get on with you. Call request_handoff "
                 "with the reason technical_problem, and say in the summary that it was the safety filter.")


@dataclass
class Spoken:
    """Something the assistant is saying, and how much of it has been heard."""

    response: str | None
    turn: Turn
    begins: int = 0   # its place in everything that is played on this call
    samples: int = 0  # and its length so far
    text: str = ""
    source: str = ""  # which events carry the words
    dropped: bool = False

    def heard(self, position: int) -> int:
        return min(max(position - self.begins, 0), self.samples)


@dataclass
class Metrics:
    turns: int = 0
    wishes: int = 0  # turns with more in them than a goodbye
    interruptions: int = 0
    failed_answers: int = 0  # never came, or broke off. We asked again, so the caller waited longer
    first_audio_ms: list[int] = field(default_factory=list)  # from the end of the caller's turn to the first sound
    tokens: Counter = field(default_factory=Counter)

    def as_dict(self) -> dict[str, Any]:
        return {"turns": self.turns, "interruptions": self.interruptions, "failed_answers": self.failed_answers,
                "first_audio_ms": self.first_audio_ms, "tokens": dict(self.tokens)}


class Conversation:
    def __init__(self, link: Link, line: Line, captions: Captions, witness: Witness, metrics: Metrics, *,
                 on_session: Callable[[str], None] = lambda conversation_id: None,
                 on_tool: Callable[[Mapping[str, Any]], None] = lambda item: None,
                 on_language: Callable[[str], None] = lambda language: None,
                 person_coming: Callable[[], bool] = lambda: False,
                 audible: bool = True, clock: Callable[[], float] = time.monotonic):
        self._link, self._line, self._captions, self._witness, self.metrics = link, line, captions, witness, metrics
        self._on_session, self._on_tool, self._on_language = on_session, on_tool, on_language
        self._person_coming, self._clock, self.audible = person_coming, clock, audible
        self.language: str | None = None            # the one it speaks, if that isn't the scenario's
        self.floor, self._playback = Floor(clock), Playback(line, clock)
        self._outbox: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self._held: list[dict[str, Any]] = []       # text that waits until the tools are ready
        self._spoken: dict[str, Spoken] = {}
        self._caller: dict[str, Turn] = {}
        self._said: list[str] = []                  # by the caller, since the last answer began
        self._about: list[str] = []                 # and what that answer is about
        self._stopped = False                       # by the safety filter, before
        self._response: str | None = None
        self._started_at = self._last = self._heard_at = self._fed_at = clock()
        self._session = self._tools_ready = self._working = False
        self._wrapped_up_at: int | None = None      # how many wishes they'd had when the assistant wrapped up the call
        self._farewell: Turn | None = None          # and what it said then
        self._asked_back = False                    # it asked for a person after that, and we asked if they want one
        self._over_at: int | None = None            # how many when there was nothing left to say
        self._listening: set[str] = set()           # tools that wait for them to answer the goodbye
        self._goodbye_at: float | None = None       # when the assistant decided to hang up, or we did
        self._parted = False                        # we did, because both had said goodbye
        self._wish: str | None = None               # what the caller has just said, if it was more than a goodbye
        self._unanswered = False                    # and the assistant hasn't said a word since
        self._spoke_at = -math.inf                  # when it last began to say something
        self._answered_at: float | None = None      # when the caller's turn ended, until we hear the reply
        self._audio_seconds = 0.0
        self._scope = anyio.CancelScope()
        self._problem: str | None = None

    # ---- running ---------------------------------------------------------------------------------------------------

    async def run(self) -> None:
        """Until the assistant says goodbye or `stop` is called. Raises `LinkError` when the session breaks."""
        try:
            with self._scope:
                async with anyio.create_task_group() as tasks:
                    for part in (self._read, self._write, self._keep_time):
                        tasks.start_soon(self._guard, part)
        finally:
            self._tidy_up()
        if self._problem:
            raise LinkError(self._problem)

    @property
    def said_goodbye(self) -> bool:
        return self._goodbye_at is not None

    def stop(self) -> None:
        """A person takes over. Whatever the assistant was saying stops here."""
        self._interrupt()
        self._scope.cancel()

    def _tidy_up(self) -> None:
        """Nobody goes on with what was being said, so no page should wait for the rest of it."""
        for item_id, spoken in self._spoken.items():
            if spoken.turn.settled is None:
                self._settle(item_id, spoken, finished=False)
        for item_id in self._caller:
            self._captions.write(item_id, CALLER, "", final=True)
        if self._working:
            self._line.send("working", on=False)
        self._witness.busy = self._witness.answering = False

    async def _guard(self, part: Callable) -> None:
        try:
            await part()
        except LinkError as error:
            if self.said_goodbye:
                return  # the service hung up first, as it should: let the goodbye play to the end
            self._problem = str(error)
        self._scope.cancel()

    async def _read(self) -> None:
        async for event in self._link:
            try:
                self._on(event)
            except (AttributeError, KeyError, TypeError, ValueError):
                log.exception("ignored an event that wasn't in the expected shape: %s", event.get("type"))
            self._move_on()
        while self.said_goodbye and (left := self._playback.until - self._clock()) > 0:
            await anyio.sleep(min(left, TICK))
        if self.said_goodbye:
            await anyio.sleep(0.3)
        if not self.said_goodbye:  # it broke, or they typed something after the service had hung up
            raise LinkError("The session ended without a goodbye.")

    async def _write(self) -> None:
        while True:
            await self._link.send(await self._outbox.get())

    async def _keep_time(self) -> None:
        while not (self.said_goodbye and self._clock() > max(self._goodbye_at, self._playback.until)
                   + (PARTING_SECONDS if self._parted else GOODBYE_SECONDS)):
            await anyio.sleep(TICK)
            self._playback.send()
            waited = self._clock() - self._started_at
            if not self._session and waited > STARTUP_SECONDS:
                raise LinkError("The session never started.")
            if self._session and not self._tools_ready and waited > TOOLS_SECONDS:
                log.warning("the voice agent never reported its tools as ready")
                self._release_held()
            if self.floor.caller_talking and self._clock() - self._heard_at > CUT_OFF:
                # Their microphone is gone. The service would wait for the rest of the sentence, and answer nothing.
                self._feed(SILENCE)
            elif self._clock() - self._fed_at > KEEP_ALIVE:  # they type, and may have to wait for a person
                self._feed(SILENCE)
            self._move_on()

    def _send(self, kind: str, **fields: Any) -> None:
        self._outbox.put_nowait({"type": kind, **fields})

    def _feed(self, audio: str) -> None:
        self._fed_at = self._clock()
        self._send("input_audio_buffer.append", audio=audio)

    def _move_on(self) -> None:
        """Ask for an answer when it's time to, and show the caller whether one is on its way."""
        if not self.said_goodbye:
            if self._unanswered and self.quiet_for() > UNANSWERED_SECONDS:
                self._unanswered = False
                if self._person_coming():
                    self.note("handoff", {"status": "queued", "say": KEEP_TALKING,
                                          "next": "Say that. If they asked you something, answer it too."})
                else:
                    self.floor.came_to_nothing()
            if self.floor.ask():
                self._send("response.create")
            self.metrics.failed_answers = self.floor.missed
            if problem := self.floor.problem:
                raise LinkError(f"The voice agent {problem}.")
        if self.floor.taken != self._working:
            self._working = self.floor.taken
            self._line.send("working", on=self._working)
        self._witness.busy, self._witness.answering = self._working or bool(self._caller), self.floor.answering
        # In another language, we can't tell "Adiós" from something new. The assistant can.
        self._witness.went_on = not (self.finished or self.language)

    # ---- from the caller's page ------------------------------------------------------------------------------------

    def hear(self, pcm: bytes) -> None:
        """Microphone audio. A page can't send it faster than real time, because every second of it costs money."""
        self._heard_at = self._clock()
        allowed = self._heard_at - self._started_at + AUDIO_HEAD_START
        if self._audio_seconds < allowed and self._outbox.qsize() < AUDIO_BACKLOG:
            self._audio_seconds += len(pcm) / BYTES_PER_SECOND
            self._feed(base64.b64encode(pcm).decode())

    def played(self, samples: int) -> None:
        """The page has played this much of what the assistant said on this call."""
        self._playback.reported(samples)
        for spoken in self._spoken.values():
            if not spoken.dropped:
                spoken.turn.heard = spoken.heard(self._playback.position) / RATE

    def read(self, text: str, seen: Any = None) -> None:
        """A typed message, which interrupts like speech does. `seen` is the last of our lines that it can answer."""
        self._witness.caller_typed(text, seen)
        self._count_turn(text)
        if self._over():
            return self._part()
        self._goodbye_at, self._parted = None, False
        self.hush()
        self._answered_at = None  # nobody has to notice where it ends, so its answer would make the others look faster
        self._tell("user", text)

    @property
    def hasty(self) -> bool:
        """The assistant is hanging up on somebody who has said something new, or who still has to hear its goodbye."""
        return self.said_goodbye and (not self.finished or self._unanswered and asks_again(self._wish or ""))

    def stay_on(self) -> None:
        """The assistant was too `hasty`. Only words of the caller stop it."""
        if self._wish:
            self._goodbye_at, self._over_at, self._parted = None, None, False
            self.note("call", STILL_OPEN)
            self._tell("user", self._wish)

    def note(self, event: str, result: dict[str, Any]) -> None:
        """Tell the model what happened on the caller's screen, in the same shape as a tool result. If the caller did
        that after the goodbye, the call isn't over yet. A note about the call itself is only for the model."""
        if result.get("status") == "verified":
            self.floor.needs_more()  # they called about something else
        if event != "call":
            self._go_on()
            self._wrapped_up_at = self._over_at = None
        self._tell("system", _event(event, translated(result, self.language) if self.language else result))

    def hush(self) -> None:
        """Stop speaking now: what the assistant was saying is out of date."""
        if self.floor.answering:
            self._send("response.cancel")
        self._interrupt()

    def _tell(self, role: str, text: str) -> None:
        self._last, item = self._clock(), _message(role, text)
        if role == "user":
            self._said.append(item["id"])
        self._held.append(item)
        if self._tools_ready:
            self._release_held()

    def _release_held(self) -> None:
        self._tools_ready = True
        for item in self._held:
            self.floor.added(item["id"])
            self._send("conversation.item.create", item=item)
        self._held.clear()

    @property
    def heard(self) -> bool:
        """Whether the caller has heard all that the assistant said. If their connection broke, they haven't."""
        return self._playback.position >= self._playback.given

    def quiet_for(self) -> float:
        """Seconds since anybody said or did anything. A caller who waits for an answer isn't the one who is quiet."""
        if self.floor.taken or self.floor.caller_talking:
            return 0.0
        return max(0.0, self._clock() - max(self._last, self._playback.until))

    # ---- from the voice agent --------------------------------------------------------------------------------------

    def _on(self, event: Mapping[str, Any]) -> None:
        check_tools(event)
        if event["type"].startswith("response."):
            self.floor.goes_on()
        match event["type"]:
            case "session.created":
                self._session = True
                self.floor.session_started()
                self._on_session(event.get("conversation_id") or "")
            case "response.created":
                self._response_started(event["response"]["id"])
            case "response.output_audio.delta":
                self._audio(event)
            case ("response.output_audio_transcript.delta" | "response.output_audio_transcript.done"
                  | "response.output_text.delta" | "response.output_text.done"):
                self._write_down(event)
            case "response.done":
                self._response_done(event["response"])
            case "input_audio_buffer.speech_started":
                self._speech_started(event["item_id"])
            case "input_audio_buffer.speech_stopped":
                self.floor.speech_stopped()
                self._last = self._answered_at = self._clock()
                if turn := self._caller.get(event["item_id"]):
                    self._witness.caller_stops(turn)
            case "conversation.item.input_audio_transcription.completed":
                self._transcribed(event["item_id"], event["transcript"])
            case "conversation.item.input_audio_transcription.failed":
                self._transcribed(event["item_id"], None)
            case "conversation.item.added" | "conversation.item.created" | "conversation.item.done":
                self.floor.confirmed(event["item"].get("id") or "")
                if event["type"].endswith("done") and event["item"]["type"] == "mcp_list_tools":
                    self._release_held()
            case "mcp_list_tools.completed":
                self._release_held()
            case "response.output_item.added" if event["item"].get("name") == "wait_after_goodbye":
                self._listening.add(event["item"]["id"])
                self.floor.tool_waits(event["item"]["id"])
            case kind if kind.startswith("response.mcp_call") and event["item_id"] in self._listening:
                if kind.endswith("arguments.done"):  # it only waits for the caller, and so do we. So it's their turn
                    self.floor.acts()
                elif kind.endswith(("completed", "failed")) and not self.finished:
                    self.floor.tool_ended(event["item_id"])
            case "response.mcp_call_arguments.done":
                self.floor.tool_requested()
            case "response.mcp_call.in_progress":
                self.floor.tool_started(event["item_id"])
            case "response.mcp_call.completed" | "response.mcp_call.failed":
                self.floor.tool_ended(event["item_id"])
            case "response.output_item.done" if event["item"]["type"] == "mcp_call":
                self._on_tool(event["item"])
            case "response.system_tool_arguments.done" if event["name"] == "language_detection":
                if code := _LANGUAGE.match(json.loads(event["arguments"])["language"].lower()):
                    self._on_language(code[0])
            case "response.system_tool_arguments.done" if event["name"] == "end_conversation":
                self.floor.acts()
                self._goodbye_at, self._over_at = self._clock(), self.metrics.wishes
            case "session.end_conversation.cancelled":  # they said something else before the service hung up
                self._goodbye_at, self._parted = None, False
                # As far as the assistant knows, it has hung up, and it told them to call again. They get an answer to
                # what they're saying anyway, so we don't ask for one.
                self._send("conversation.item.create", item=_message("system", _event("call", STILL_OPEN)))
            case "error":
                self._error(event["error"])

    def _error(self, error: Mapping[str, Any]) -> None:
        code = error.get("code")
        if code == "conversation_already_has_active_response":
            self.floor.rejected()
        elif code not in HARMLESS:
            log.warning("the voice agent reported %s: %s", code, str(error.get("message"))[:200])

    # ---- the assistant speaks --------------------------------------------------------------------------------------

    def _response_started(self, response_id: str) -> None:
        self.floor.response_started()
        self._response = response_id
        if self._parted:
            self._send("response.cancel")
        self._about += self._said
        self._said.clear()
        self._spoken = {item_id: spoken for item_id, spoken in self._spoken.items()
                        if spoken.turn.settled is None or spoken.turn.left > 0 and not spoken.dropped}

    def _item(self, event: Mapping[str, Any]) -> Spoken:
        """The item this event belongs to. The first event about it means the assistant starts to say something new."""
        item_id = event["item_id"]
        if item_id not in self._spoken:
            self.floor.acts()
            turn = self._witness.assistant_starts(max(self._clock(), self._playback.until), item_id)
            self._spoken[item_id] = Spoken(event.get("response_id"), turn)
            self._spoke_at, self._unanswered = self._clock(), False
            if not self._asked_back:
                self._farewell = self._farewell or turn
        return self._spoken[item_id]

    def _audio(self, event: Mapping[str, Any]) -> None:
        spoken, now = self._item(event), self._clock()
        if spoken.dropped:
            return
        if self._answered_at is not None and len(self.metrics.first_audio_ms) < SAMPLES:
            self.metrics.first_audio_ms.append(round((now - self._answered_at) * 1000))
        self._answered_at = None
        if not self.audible:
            return
        pcm = base64.b64decode(event["delta"])
        if not spoken.samples:
            spoken.begins, spoken.turn.started = self._playback.given, max(now, self._playback.until)
        spoken.samples += len(pcm) // 2
        spoken.turn.seconds = spoken.samples / RATE
        self._playback.add(pcm)

    def _write_down(self, event: Mapping[str, Any]) -> None:
        """A session can send the same words twice, as a transcript of the audio and as text. The first one counts."""
        _, source, step = event["type"].split(".")
        words = event["delta" if step == "delta" else "text" if source == "output_text" else "transcript"]
        if not words:
            return
        spoken = self._item(event)
        spoken.source = spoken.source or source
        if spoken.dropped or spoken.turn.settled is not None or source != spoken.source:
            return
        spoken.text = spoken.text + words if step == "delta" else words
        self._captions.write(event["item_id"], ASSISTANT, spoken.text)

    def _response_done(self, response: Mapping[str, Any]) -> None:
        self._last, status = self._clock(), response["status"]
        asks = any("?" in spoken.text for spoken in self._spoken.values() if spoken.response == response["id"])
        # Once it has said that somebody is on the way, it may think that there's nothing left to say
        self.floor.response_ended(status, asks, may_be_empty=self._unanswered and self._person_coming())
        if asks and (self._asked_back or asks_again(self._wish or "")):  # so they have to answer that first
            self._wrapped_up_at = None
        for item_id, spoken in self._spoken.items():
            if spoken.response == response["id"] and spoken.turn.settled is None:
                self._settle(item_id, spoken, finished=status == "completed" and not spoken.dropped)
        self._count(response.get("usage") or {})
        if (response.get("status_details") or {}).get("reason") == "content_filter":
            self._filtered()
        elif status == "completed":
            self._about.clear()

    def _filtered(self) -> None:
        """The safety filter stopped what the caller said, or the answer to it, and Foundry doesn't say which. It only
        checks what is new. So if we just asked again, the assistant would answer what the filter had stopped."""
        log.warning("the safety filter stopped what the caller said, or the answer to it")
        self._interrupt()
        for item_id in self._about:
            self._send("conversation.item.delete", item_id=item_id)
        self._about.clear()
        self.note("safety_filter", {"status": "stopped", "next": STOPPED_AGAIN if self._stopped else STOPPED})
        self._stopped = True

    def _settle(self, item_id: str, spoken: Spoken, *, finished: bool) -> None:
        self._witness.settle(spoken.turn, spoken.text, finished=finished)
        self._captions.write(item_id, ASSISTANT, spoken.text, final=True, cut=not finished)

    def _count(self, usage: Mapping[str, Any]) -> None:
        for side in ("input", "output"):
            details = usage.get(f"{side}_token_details") or {}
            for kind in ("audio_tokens", "text_tokens", "cached_tokens"):
                if details.get(kind):
                    self.metrics.tokens[f"{side}_{kind}"] += details[kind]

    # ---- the caller speaks -----------------------------------------------------------------------------------------

    def _speech_started(self, item_id: str) -> None:
        self.floor.speech_started()
        self._go_on()
        self._said.append(item_id)
        self._caller[item_id] = self._witness.caller_starts()
        if self._interrupt():
            self.metrics.interruptions += 1
        self._captions.write(item_id, CALLER, "")

    def _transcribed(self, item_id: str, text: str | None) -> None:
        """Without words it was only noise. None means nobody knows what they said, and it may have been a no."""
        turn, noise = self._caller.pop(item_id, None), text is not None and not text.strip()
        if turn and not noise:
            self._witness.settle(turn, text)
            said = "Bye." if self.finished and _MISHEARD.fullmatch(text or "") else text
            self._count_turn(said, answered=self._spoke_at >= turn.started)  # their words can come after the answer
        elif turn:
            self._witness.discard(turn)
            self.floor.only_noise()
        self._captions.write(item_id, CALLER, text or "", final=True)
        if self._over(noise):
            self._part()

    def _count_turn(self, text: str | None, answered: bool = False) -> None:
        self.metrics.turns += 1
        if self.finished and asks_again(text or ""):  # no wish, but they have to hear the goodbye before we hang up
            self._wish, self._unanswered = text, not answered
            self._over_at = self._farewell = None
        elif text is None or not says_goodbye(text):
            self.metrics.wishes += 1
            self._wish, self._unanswered = text, not answered
        elif not self._unanswered:
            self._wish = None

    def _interrupt(self) -> bool:
        """Silence the page, and tell the model how much of its answer was heard. False when it wasn't speaking."""
        cut = False
        for item_id, spoken in self._spoken.items():
            heard = spoken.heard(self._playback.position)
            unheard = heard < spoken.samples or (spoken.turn.settled is None and spoken.response == self._response)
            if spoken.dropped or not unheard:
                continue
            cut = spoken.dropped = True
            self._captions.interrupted(item_id)
            if spoken.samples:
                self._send("conversation.item.truncate", item_id=item_id, content_index=0,
                           audio_end_ms=heard * 1000 // RATE)
        if cut:
            self._playback.stop()
        return cut

    # ---- goodbye ---------------------------------------------------------------------------------------------------

    def wrapped_up(self, asked_back: bool = False) -> None:
        """The assistant wrote down how the call went, so what it says next is its goodbye. If we `asked_back` whether
        they want a person, it may ask them instead, and then their "Sure, thanks" isn't a goodbye either."""
        if not self.finished and not self.floor.waiting:
            self._wrapped_up_at, self._farewell = self.metrics.wishes, None
        self._asked_back = asked_back

    @property
    def finished(self) -> bool:
        """It has wrapped up the call, and they've wished for nothing since."""
        return self._wrapped_up_at == self.metrics.wishes

    def waited(self) -> None:
        """They had time to answer the goodbye, and they didn't go on. The assistant may hang up now, but sometimes it
        doesn't: it asked for 20 seconds, again and again, whether it may. If it first repeated its last answer, its
        goodbye may only end now, and they get as long to answer it as everybody else."""
        if self.finished and self._farewell:
            self._part(not_before=self._playback.until + PARTING_SECONDS)

    def _over(self, noise: bool = False) -> bool:
        """Has the assistant said goodbye, or did it hang up, and have they wished for nothing since? A noise is only an
        answer when they had heard all of its goodbye. Their page says four times a second how much that was."""
        if self._over_at == self.metrics.wishes:
            return True
        bye = self._farewell if self.finished else None
        return bye is not None and (bye.heard > 0 and not noise or bye.finished and bye.left < 0.5)

    def _part(self, not_before: float = 0.0) -> None:
        """A goodbye needs no answer, so we hang up unless they go on. The model often gives one: it talks about hanging
        up, or asks for a person who can do that. And when it does hang up, any sound from the caller makes the service
        take that back, such as the "Bye" in "Thanks, that's all. Bye"."""
        self._over_at = self.metrics.wishes
        if not self._caller and not self.said_goodbye:
            if self._playback.until <= self._clock():  # what it has begun to say, it may finish
                self.hush()
            self._answered_at, self._goodbye_at, self._parted = None, max(self._clock(), not_before), True

    def _go_on(self) -> None:
        """Something else came up, so we don't hang up yet."""
        if self._parted:
            self._goodbye_at, self._parted = None, False


def _event(name: str, result: Mapping[str, Any]) -> str:
    return json.dumps({"event": name, **result}, ensure_ascii=False)


def _message(role: str, text: str) -> dict[str, Any]:
    return {"id": f"item_{random_id(20)}", "type": "message", "role": role,
            "content": [{"type": "input_text", "text": text}]}
