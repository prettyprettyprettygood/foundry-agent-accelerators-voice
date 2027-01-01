"""One call, from the first ring to the last word.

    connecting -> assistant -> waiting -> associate
                      |           |           |
                      +-----------+-----------+--> ended

The assistant stays with the caller while they wait. As soon as an associate claims the ticket, the assistant's session
closes and this module connects the two people directly. When anything breaks, the caller stays on the line and a
person is asked to take over. When the caller's own connection breaks, the call waits for a moment, and their page can
come back to it.

The caller is on our page or on a phone. A phone gets the same messages and says out loud what a page would show, see
`phone_line.py`. So hardly anything here depends on which one it is.

An associate talks on their page or on a phone. A phone rings while the assistant is still there, and whoever picks up
gets the ticket. So a phone that nobody answers makes no difference to the caller. When all of them have rung, the
assistant offers a callback. If the caller wants that, the call goes back to the assistant.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import secrets
import time
from collections import deque
from collections.abc import Awaitable, Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass, field
from functools import partial
from typing import Any

import anyio
from anyio.abc import TaskGroup

from .calls import BROWSER, DUPLICATE, PHONE, random_id
from .captions import ASSISTANT, ASSOCIATE, CALLER, Captions
from .conversation import Conversation, Metrics
from .desk import Desk
from .dialer import ANSWERED
from .engine import MAY_CLOSE, Engine
from .errors import DeskError, Refusal
from .events import Hub, Subscription
from .forwarding import Begin, Forwarding, Phone, Search
from .handoff import ACTIVE, CALLBACK, KEEP_TALKING, ON_THE_WAY, RESOLVED, UNTIL_THEN, WAITING
from .line import OVER, RESTARTING, CallersLine, Line
from .links import Backend, LinkError
from .people import PHONE_LINE, User, is_phone
from .phone_line import CallersPhone
from .phones import HUNG_UP, LOST, NOT_TRIED, SAY, NotReached, PhoneCall, Phones
from .speech import digits, long_numbers

log = logging.getLogger("voice.relay")

CONNECTING = "connecting"
STAY = "Please stay on the line. An associate will be with you as soon as one is free."
MAX_TYPED = 500
FAREWELL_SECONDS = 25.0
CLOSING_SECONDS = 3.0
A_WORD = 1.0  # second without the caller's microphone: long enough to miss a "yes"
A_BREATH, A_SENTENCE = 0.5, 8.0  # seconds of silence before the first phone rings, and until it does anyway
A_PAUSE = 3.0  # seconds of silence: whatever they were talking about can wait

RunInThread = Callable[..., Awaitable[Any]]


@dataclass(frozen=True)
class Patience:
    """How long things may take, in seconds."""

    quiet: float = 30.0       # until the assistant asks if the caller is still there, and again until it hangs up
    keypad: float = 90.0      # the same, while the caller looks for their code, or types instead of talking
    wrapped_up: float = 4.0   # after the goodbye, until we hang up, unless the assistant does it first
    person: float = 600.0     # in the queue
    associate: float = 15.0   # with a claimed ticket, but no associate on the line
    ring_again: float = 30.0  # after nobody answered any of the phones
    reminder: float = 60.0    # without a word in the queue, until the caller hears that we haven't forgotten them
    away: float = 30.0        # without the caller's page, after their connection broke
    hello: float = 1.5        # after they're back, until the assistant speaks if they don't
    assistant: float = 1200.0
    again: float = 3.0        # before we try once more what failed, because storage didn't answer for example


@dataclass(frozen=True)
class Services:
    """What every call and every desk page shares."""

    engine: Engine
    desk: Desk
    backend: Backend
    hub: Hub
    in_thread: RunInThread
    patience: Patience = field(default_factory=Patience)
    keep_transcripts: bool = False
    demo: bool = False
    phones: Phones | None = None
    forwarding: Forwarding | None = None


@dataclass(eq=False)
class _Ringing:
    """The phone of somebody who should pick up."""

    user: User
    phone: PhoneCall | None = None  # until we know what it should show or say
    stopped: bool = False           # by us, before they picked up

    def stop(self) -> None:
        self.stopped = True
        self.hang_up()

    def spare(self) -> None:
        if self.phone:
            self.phone.spared = True

    def hang_up(self) -> None:
        if self.phone:
            self.phone.hang_up()


class CallRelay:
    def __init__(self, services: Services, line: Line, phone: CallersPhone | None = None):
        self._services, self._line, self._engine = services, CallersLine(line), services.engine
        self._callers_phone, self.channel = phone, PHONE if phone else BROWSER
        self._in_thread, self._patience = services.in_thread, services.patience
        self.id = self._reference = self._started_at = ""
        self.stage, self.ticket, self.associate = CONNECTING, None, None
        self.started = self._entered = time.monotonic()
        self.captions = Captions(self._keep_line if services.keep_transcripts else None)
        self.metrics = Metrics()
        self._conversation: Conversation | None = None
        self._headset: Line | None = None
        self._phone: PhoneCall | None = None       # an associate's, once they picked up
        self._ringing: set[_Ringing] = set()
        self._search = Search()                    # for somebody who answers their phone
        self._ring_at: float | None = None         # when it's time for the next phone
        self._nobody_yet = False                   # all of them have rung, and we haven't told the caller
        self._offered = False                      # a callback, since they've been waiting
        self._missed: set[tuple[str, str]] = set()  # who didn't pick up, and why, so that's only noted once
        self._early: deque[str] = deque(maxlen=20)  # typed before the assistant picked up
        self._alone_since: float | None = None
        self._keypad_open, self._sound = False, True
        self._assistant_gone = self._told_who_reads = False
        self._unsure = False  # whether a change was made
        self._wants_person = False  # they pressed the button, so the call goes on when the assistant says goodbye
        self.caller_sound = {"hears": True, "talks": True}  # until their page says otherwise
        self._kept_at: int | None = None  # how many wishes they'd had when the assistant wanted to hang up on a new one
        self._nudged_at: int | None = None      # how many turns they'd had, so anything they say resets it
        self._leaving_at: float | None = None
        self._told = False  # the assistant has told them that nobody is free
        self._reminded_at = 0.0
        self._away_since: float | None = None  # their connection broke
        self._back_at: float | None = None     # and since then, nobody has said a word
        self._heard_at: float | None = None    # when their microphone last sent something, be it silence
        self._missed_words = False
        self._over: asyncio.Future[str] = asyncio.get_running_loop().create_future()
        self._tasks: TaskGroup | None = None

    # ---- the life of a call ----------------------------------------------------------------------------------------

    async def open(self) -> str:
        """Register the call. Raises `Refusal` when too many are starting at once."""
        phone = self._callers_phone
        known = {"ours": True, "number": phone.number, "headers": phone.headers} if phone else {}
        call, self._reference = await self._in_thread(self._engine.calls.open, self.channel,
                                                      self._services.backend.name, **known)
        self.id, self._started_at = call["id"], call["started_at"]
        return self.id

    async def run(self) -> None:
        reason = "service stopped"
        try:
            with self._services.hub.subscribe(self._concerns_us) as events:
                async with anyio.create_task_group() as tasks:
                    self._tasks = tasks
                    self._line.send("call", id=self.id, key=self._line.key, started_at=self._started_at)
                    self.captions.join(self._line)
                    tasks.start_soon(self._follow, events)
                    tasks.start_soon(self._listen, self._line.current)
                    tasks.start_soon(self._watch)
                    tasks.start_soon(self._begin)
                    reason = await self._over
                    tasks.cancel_scope.cancel()
        except Exception:
            log.exception("call %s failed", self.id)
            reason = "error"
        finally:
            self.finish(reason)
            self._tasks = None
            with anyio.CancelScope(shield=True):
                await self._close(reason)

    def finish(self, reason: str) -> None:
        if not self._over.done():
            self._over.set_result(reason)
        self.stop_ringing()

    async def _close(self, reason: str) -> None:
        call_back = ""
        by_phone = self.on_a_phone and reason in ("caller hung up", "associate hung up")
        if reason == "error":  # one try: somebody is looking at a page where nothing moves
            await self._quietly(self._request_person, "technical_problem", "The call broke on our side.", "system", 1)
        try:
            await self._in_thread(self._engine.end_call, self.id, reason, metrics=self.metrics.as_dict(),
                                  by_phone=by_phone)
            for proposal in await self._in_thread(self._engine.actions.all, self.id):
                self._proposal(self._engine.actions.public(proposal))  # what became of it at the very end
            ended = await self._in_thread(self._engine.calls.get, self.id)
            if not by_phone and (ended["handoff"] or {}).get("status") == CALLBACK:  # else they may have been helped
                call_back = await self._in_thread(self._engine.call_back_at, ended)
        except Exception:
            log.exception("call %s couldn't be closed properly", self.id)
        self._line.send("ended", text=_goodbye(reason, call_back), call_back=bool(call_back),
                        aloud=reason in _LAST_WORDS and not self._told, over=reason not in _TRY_AGAIN)
        self._line.hang_up()
        if self._headset:
            self._headset.send("caller_left", call_id=self.id, reason=reason)

    async def _begin(self) -> None:
        if self._callers_phone and self._callers_phone.notice:  # a page shows it before the call
            self._line.send("notice", text=self._callers_phone.notice, aloud=True)
        settings = await self._in_thread(self._engine.settings.current)
        if settings["ai_calls"]:
            await self._talk()
        else:
            self._assistant_gone = True
            self._notice("Our assistant isn't available right now, so an associate will help you.")
            await self._request_person("caller_request", "The assistant is switched off, so this call came to you.")

    async def _talk(self) -> None:
        """The assistant's part. It ends with a goodbye, because a person takes over, or because it broke."""
        link = conversation = None
        try:
            link = await self._services.backend.connect(self._reference)
            if self.stage == ASSOCIATE:
                return
            conversation = self._conversation = Conversation(
                link, self._line, self.captions, self._engine.calls.witness(self.id), self.metrics,
                on_session=self._session_started, on_tool=self._tool_used, on_language=self._language_changed,
                person_coming=lambda: self.stage == WAITING and not self._leaving_at, audible=self._sound)
            if self._callers_phone:
                conversation.played(0)  # it always tells us, so the clock doesn't have to guess
            for text in self._early:
                conversation.read(text)
            if self.stage == CONNECTING:
                self._enter(ASSISTANT)
            else:  # the caller already pressed "Talk to a person"
                self._show_status()
                conversation.note("handoff", {"status": "queued", "say": KEEP_TALKING, "next": "Say that, then go on."})
            await conversation.run()
        except LinkError as error:
            log.warning("call %s lost the voice agent: %s", self.id, error)
            self._assistant_left()
            if self._leaving_at:  # it was telling them that nobody is free, so now the page has to
                self.finish("nobody was free")
            elif self.stage != ASSOCIATE:
                self._line.send("flush")
                self._notice("We lost our assistant. Please stay on the line while we get an associate.")
                await self._request_person("technical_problem", f"The assistant stopped working. {error}")
        finally:
            self._assistant_left()
            if link:
                with anyio.move_on_after(CLOSING_SECONDS, shield=True):
                    await link.close()
        if conversation and conversation.said_goodbye:
            if self._leaving_at:
                self._told = conversation.heard
                self.finish("nobody was free")
            elif self.stage == ASSISTANT and not self._wants_person:
                self.finish("finished")

    def _assistant_left(self) -> None:
        self._conversation, self._assistant_gone = None, True
        self._show_status()

    def _enter(self, stage: str) -> None:
        self.stage = stage
        self._entered = self._reminded_at = time.monotonic()
        self._show_status()

    def _show_status(self) -> None:
        self._line.send("status", stage=self.stage, associate=self.associate, on_the_line=self.attended,
                        assistant=self._conversation is not None)

    def _notice(self, text: str) -> None:
        """If nobody is on the line who could say it, the page reads it aloud: the caller may not be looking."""
        self._line.send("notice", text=text, aloud=self._assistant_gone and not self.attended)

    async def _request_person(self, reason: str, summary: str, actor: str = "system", tries: int = 3) -> None:
        for left in reversed(range(tries)):
            try:
                return await self._in_thread(self._engine.hand_off, self.id, reason, summary, actor)
            except Exception:
                if not left:
                    raise
                await self._wait("can't ask for a person")

    async def _wait(self, problem: str) -> None:
        log.exception("call %s: %s, trying again in %s s", self.id, problem, self._patience.again)
        await anyio.sleep(self._patience.again)

    # ---- the caller's page -----------------------------------------------------------------------------------------

    async def _listen(self, line: Line) -> None:
        async for message in self._line.read(line):
            if self._over.done():
                continue  # the last words are on their way
            if isinstance(message, dict):
                if message["type"] != "played":  # which the page does by itself
                    self._nudged_at = self._back_at = None
                self._from_page(message)
                continue
            self._heard_at = time.monotonic()
            if self._phone:
                self._phone.say(message)
            elif self._headset:
                self._headset.audio(message, live=True)
            elif self._conversation:  # until then it's dropped, or an early "hello?" would cut off the greeting
                self._conversation.hear(message)
        if self._over.done() or line is not self._line.current:
            return
        if line.closed_with == RESTARTING:
            self.finish("service stopped")
        elif line.closed_with in OVER:
            self.finish("caller hung up")
        else:
            self._set_away(time.monotonic())

    @property
    def away(self) -> bool:
        """Whether the caller's connection broke, and they aren't back yet."""
        return self._away_since is not None

    def _set_away(self, since: float | None) -> None:
        self._away_since = since
        if self.away:
            self._ring_later(since)
        if self._headset:
            self._headset.send("caller_away", call_id=self.id, away=self.away)

    async def again(self, line: Line, key: str, got: int) -> bool:
        """The caller's page has connected again, maybe before we noticed that it was gone. This runs for as long as the
        new connection lasts. It returns false if the page can't have its call back."""
        if not secrets.compare_digest(key.encode(), self._line.key.encode()):
            return False
        if not self._line.back(line, got):
            self.finish("connection lost")
            return False
        now = time.monotonic()
        heard_at = self._heard_at if self.caller_sound["talks"] else None
        gap = now - (heard_at or self._away_since or now)
        self._back_at, self._missed_words = now, heard_at is not None and gap > A_WORD
        self._nudged_at = None
        self._set_away(None)
        self._save(lambda: self._engine.calls.log(self.id, "system", "reconnected", seconds=round(gap)))
        await self._listen(line)
        return True

    def _from_page(self, message: dict[str, Any]) -> None:
        match message:
            case {"type": "text", "text": str(text)} if text.strip():
                self._typed(text.strip()[:MAX_TYPED], message.get("seen"))
            case {"type": "sound", "on": bool(on)}:
                self._sound = on
                if self._conversation:
                    self._conversation.audible = on
                self._works(hears=message.get("hears", on), talks=message.get("talks", on))
            case {"type": "played", "samples": int(samples)}:
                if self._conversation:
                    self._conversation.played(samples)
            case {"type": "code", "code": str(code)}:
                self._start(self._enter_code, code)
            case {"type": "keypad_cancel"}:
                self._start(self._close_keypad)
            case {"type": "confirm", "proposal_id": str(proposal_id)}:
                self._start(self._confirm, proposal_id)
            case {"type": "decline", "proposal_id": str(proposal_id)}:
                self._start(self._decline, proposal_id)
            case {"type": "person"}:
                self._start(self._ask_for_person)
            case {"type": "hang_up"}:
                self.finish("caller hung up")

    def _start(self, work: Callable[..., Awaitable[None]], *args: Any) -> None:
        """Run it on the side, so the caller's audio keeps flowing."""
        if self._tasks:
            self._tasks.start_soon(self._attempt, work, *args)

    async def _attempt(self, work: Callable[..., Awaitable[None]], *args: Any) -> None:
        try:
            await work(*args)
        except (Refusal, DeskError) as refusal:
            self._notice(refusal.say if isinstance(refusal, Refusal) else refusal.message)
        except Exception:
            log.exception("call %s: %s failed", self.id, work.__name__)
            self._notice("That didn't work. Please try again.")
            self._look_again()

    async def _quietly(self, work: Callable[..., Awaitable[None]], *args: Any) -> None:
        """Something the caller didn't ask for, so they can't do anything about it either."""
        try:
            await work(*args)
        except Exception:
            log.exception("call %s: %s failed", self.id, work.__name__)

    def _save(self, write: Callable[..., Any], *args: Any) -> None:
        async def save() -> None:
            await self._in_thread(write, *args)
        if self._tasks:
            self._tasks.start_soon(self._quietly, save)

    def _works(self, *, hears: Any, talks: Any) -> None:
        """An associate can't see why nobody answers, so their page is told what works on the caller's."""
        now = {"hears": bool(hears), "talks": bool(talks)}
        if now != self.caller_sound and self._headset:
            self._headset.send("caller_sound", **now)
        self.caller_sound = now
        if not all(now.values()):
            self._ring_later(time.monotonic())

    def _typed(self, text: str, seen: Any) -> None:
        self.captions.write(f"typed_{random_id(12)}", CALLER, text, final=True)
        if self._conversation:
            self._conversation.read(text, seen)
        elif self.stage != ASSOCIATE:
            self._early.append(text)
            if self._assistant_gone and not self._told_who_reads:
                self._told_who_reads = True
                self._notice("The associate will read that when they join the call.")
        elif self.on_a_phone and not self.joined:
            self._notice("The associate is on the phone and can't read this. Please say it.")

    async def _enter_code(self, code: str) -> None:
        try:
            result = await self._in_thread(self._engine.identity.submit, self.id, code)
        except Refusal as refusal:
            self._line.send("keypad", open=self._keypad_open, error=refusal.say)
            return
        if result.get("attempts_left"):
            self._line.send("keypad", open=True, error=result["say"], attempts_left=result["attempts_left"])
        self._tell_assistant("keypad", result)

    async def _close_keypad(self) -> None:
        await self._in_thread(self._engine.identity.cancel, self.id)
        if self._conversation:
            self._tell_assistant("keypad", {
                "status": "closed", "say": "No problem. Without the code I can answer general questions, or get an "
                "associate for you.", "next": "Say that, then wait."})
        else:
            self._notice("No problem. The associate can help you without the code.")

    async def _confirm(self, proposal_id: str) -> None:
        try:
            result = await self._in_thread(self._engine.actions.confirm_on_screen, self.id, proposal_id)
        except Refusal as refusal:
            result = refusal.result()
        self._tell_assistant("proposal", result)

    async def _decline(self, proposal_id: str) -> None:
        self._tell_assistant("proposal", await self._in_thread(
            self._engine.actions.decline, self.id, proposal_id, {"method": "on-screen button"}))

    async def _ask_for_person(self) -> None:
        if self.ticket and self.stage != ASSISTANT:  # else they wanted to be called back
            self._notice("An associate already knows you're waiting.")
            return
        self._wants_person = True
        try:
            await self._request_person("caller_request", "The caller pressed Talk to a person.", "caller")
        except Exception:
            self._wants_person = False
            if self.stage == ASSISTANT and not self._conversation:  # it said goodbye meanwhile, so nobody is left
                self.finish("error")
            raise
        self._tell_assistant("handoff", {"status": "queued", "say": ON_THE_WAY, "next": UNTIL_THEN})

    def _tell_assistant(self, event: str, result: dict[str, Any]) -> None:
        if self._conversation:
            self._give_away(result)
            self._conversation.hush()
            self._conversation.note(event, result)
        else:
            self._notice(result["say"])

    # ---- what the engine did ---------------------------------------------------------------------------------------

    def _concerns_us(self, event: dict[str, Any]) -> bool:
        return event["type"] == "refresh" or event.get("call_id") == self.id

    async def _follow(self, events: Subscription) -> None:
        async for event in events:
            if self._services.demo and event["type"] in ("tool", "activity"):
                self._line.send("behind", event=event)  # what happened behind the conversation
            match event["type"]:
                case "keypad":
                    self._keypad(event["open"], event.get("account"))
                case "proposal":
                    self._proposal(event["proposal"])
                case "handoff":
                    self._handoff(event["ticket"], event["status"], event["associate"], event["phone"])
                case "refresh" | "look_again":
                    await self._catch_up()
                case "activity" if "wrapped_up" in (event["event"], event["detail"].get("code")):  # or it was already
                    if self._conversation:
                        self._conversation.wrapped_up(asked_back=event["event"] != "wrapped_up")
                case "activity" if event["event"] == "records_read":  # their numbers aren't a secret on this call
                    self.captions.references.update(map(digits, event["detail"]["records"]))
                case "tool":
                    self._give_away(event["result"])
                    if event["status"] == "error":
                        await self._catch_up()
                    elif self._conversation and event["tool"] == "wait_after_goodbye" and event["status"] in MAY_CLOSE:
                        self._conversation.waited()

    def _give_away(self, result: dict[str, Any]) -> None:
        """What we tell the assistant isn't a secret on this call either, such as the tracking number of a parcel."""
        self.captions.references.update(long_numbers(json.dumps(result, ensure_ascii=False)))

    def _look_again(self) -> None:
        """An error can come back for something that did happen, and then nobody told us about it."""
        self._services.hub.publish({"type": "look_again", "call_id": self.id})

    async def _catch_up(self) -> None:
        """We may have missed something, so read where things stand. What happens meanwhile has to wait for that."""
        while True:
            try:
                call = await self._in_thread(self._engine.calls.get, self.id)
                proposals = await self._in_thread(self._engine.actions.settle, call)
                break
            except Exception:
                await self._wait("can't read where things stand")
        self._keypad(call["verification"]["status"] == "requested", call["verification"]["candidate"])
        for proposal in proposals:
            self._proposal(self._engine.actions.public(proposal))
        if ticket := call["handoff"]:
            owner = ticket["claimed_by"] or {"id": "", "name": None}
            self._handoff(ticket["id"], ticket["status"], owner["name"], is_phone(owner["id"]))
        if any(proposal.get("begun") for proposal in proposals) and not self._unsure:
            self._unsure = True
            self._tasks.start_soon(self._look_again_later)

    async def _look_again_later(self) -> None:
        """Your own system can't say yet whether it made a change. Nothing else on this call waits for that."""
        await anyio.sleep(self._patience.again)
        self._unsure = False
        self._look_again()

    def _keypad(self, is_open: bool, account: str | None) -> None:
        self._keypad_open = is_open
        self._line.send("keypad", open=is_open, account=account)

    def _proposal(self, proposal: dict[str, Any]) -> None:
        if proposal["reference"]:
            self.captions.references.add(proposal["reference"])
        self._line.send("proposal", proposal=proposal)

    def _handoff(self, ticket: str, status: str, associate: str | None, by_phone: bool = False) -> None:
        self.ticket = ticket
        if by_phone and not self.on_a_phone:
            return  # they aren't connected yet, and maybe they never will be
        if associate == PHONE_LINE.name:
            associate = None  # nobody told us who picked up
        if status == WAITING and self.stage != WAITING:
            self.release()
            self._put_down()
            if self.stage == ASSOCIATE:
                self.stop_ringing()
                left = self.associate or "The associate"
                self._notice(f"{left} had to leave the call. Another associate will be with you soon.")
            self.associate = None
            self._enter(WAITING)
            self._search.start_over()
            self._ring_at, self._nobody_yet, self._offered = self._entered + A_BREATH, False, False
        elif status == CALLBACK and self.stage == WAITING and not self._leaving_at:  # they don't want to wait
            self.stop_ringing()
            self._ring_at, self._wants_person = None, False
            if self._conversation:
                self._enter(ASSISTANT)
            else:
                self.finish("nobody was free")
        elif status == ACTIVE and self.stage != ASSOCIATE:
            if self._conversation:
                self._conversation.stop()
                self._conversation = None
            self.associate, self._alone_since = associate, None if self.attended else time.monotonic()
            self._leaving_at = None
            self._enter(ASSOCIATE)
            for ringing in self._ringing:
                ringing.spare()
            self.stop_ringing()
        elif status == ACTIVE and associate != self.associate:  # they told us who they are, or a supervisor stepped in
            self.associate = associate
            self._show_status()
        elif status == RESOLVED:
            self.release()
            self._put_down()
            self.finish("associate finished")

    def _session_started(self, conversation_id: str) -> None:
        self._save(self._engine.calls.edit, self.id, lambda call: call.update(conversation_id=conversation_id))

    def _language_changed(self, language: str) -> None:
        if self._conversation:
            self._conversation.language = self._engine.pack.language(self._engine.pack.locale(language))
        self._save(self._engine.speaks, self.id, language)

    def _tool_used(self, item: Mapping[str, Any]) -> None:
        """This call already has a reference. If the model starts another one, close it and repeat the right one."""
        if item["name"] == "begin_call":
            other = json.loads(item.get("output") or "{}").get("call_ref")
            if other and other != self._reference:
                if self._conversation:
                    self._conversation.note("call", {
                        "status": "ok", "call_ref": self._reference,
                        "next": "Use this call_ref with every tool. Don't call begin_call again. Then continue."})
                self._save(self._close_stray, other)

    def _close_stray(self, reference: str) -> None:
        if stray := self._engine.calls.by_reference(reference):
            self._engine.end_call(stray["id"], DUPLICATE)
            self._engine.calls.log(self.id, "system", "stray_call_closed", call=stray["id"])

    # ---- the associate's page --------------------------------------------------------------------------------------

    @property
    def joined(self) -> bool:
        """Whether an associate's page is on the line."""
        return self._headset is not None

    @property
    def attended(self) -> bool:
        """Whether an associate is on the line, with their page or a phone."""
        return self.joined or self.on_a_phone

    def join(self, headset: Line, ticket: str, associate: str) -> list[dict[str, Any]]:
        """The associate who has the ticket comes on the line. Returns what was said so far."""
        self._handoff(ticket, ACTIVE, associate)  # we usually know
        self.release()  # if they opened the desk twice, the last page to join gets the call
        self._headset, self._alone_since = headset, None
        self._show_status()
        return self.captions.join(headset)

    def release(self) -> None:
        """Take the associate's page off the line, and tell it so."""
        if self._headset:
            self._headset.send("released", call_id=self.id)
            self.leave(self._headset)

    def leave(self, headset: Line) -> None:
        self.captions.leave(headset)
        if self._headset is headset:
            self._headset, self._alone_since = None, None if self.on_a_phone else time.monotonic()
            self._show_status()

    def from_associate(self, headset: Line, message: bytes | str) -> None:
        if headset is not self._headset:
            return  # they released the ticket, or someone else has it now
        if isinstance(message, str) and self._callers_phone:
            headset.send("notice", text="The caller is on the phone and can't read this. Please say it.")
        elif isinstance(message, str):
            self.captions.write(f"typed_{random_id(12)}", ASSOCIATE, message, final=True, name=self.associate)
        elif not self.on_a_phone:
            self._line.audio(message, live=True)

    def _keep_line(self, speaker: str, text: str, name: str | None) -> None:
        self._save(self._engine.calls.keep_line, self.id, speaker, text, name)

    # ---- the associate's phone -------------------------------------------------------------------------------------

    @property
    def on_a_phone(self) -> bool:
        return self._phone is not None

    @property
    def ringing(self) -> list[str]:
        """Whose phones ring for this caller. Pages ask from other threads."""
        return sorted(ringing.user.name for ringing in tuple(self._ringing))

    def _rings(self, ringing: _Ringing, now: bool) -> None:
        (self._ringing.add if now else self._ringing.discard)(ringing)
        self._services.hub.publish({"type": "ringing", "call_id": self.id})

    async def ring(self, ticket: dict[str, Any], user: User, address: str,
                   claim: Callable[[], dict[str, Any]]) -> dict[str, Any]:
        """Ring an associate's phone until they pick up, and then claim the ticket for them. Raises `NotReached` when
        they don't, and `DeskError` when it's too late: the caller has left, or someone else was faster."""
        phone = self._sip_phone(ticket, user, address)
        return await self._reach(_Ringing(user), phone.prepare, ticket["id"], claim)

    def _sip_phone(self, ticket: dict[str, Any], user: User, address: str) -> Phone:
        async def prepare() -> Begin:
            shown = await self._in_thread(self._services.desk.on_the_phone, ticket)
            return partial(self._services.phones.ring, address, *shown)
        return Phone(user, prepare)

    async def _reach(self, ringing: _Ringing, prepare: Callable[[], Awaitable[Begin]], ticket: str,
                     claim: Callable[[], dict[str, Any]]) -> dict[str, Any]:
        connected = False
        try:
            await self._answered(ringing, prepare)
            claimed = await self._in_thread(claim)
            connected = self._connect(ringing.phone, ticket, ringing.user)
        finally:
            if not connected:
                ringing.hang_up()
        return claimed

    async def _answered(self, ringing: _Ringing, prepare: Callable[[], Awaitable[Begin]]) -> None:
        user = ringing.user
        self._rings(ringing, True)
        try:
            begin = await prepare()
            self._still_there()
            if ringing.stopped:
                raise NotReached(HUNG_UP)
            ringing.phone = begin()
            await ringing.phone.answered()
        except NotReached as missed:
            self._still_there()
            if missed.why == HUNG_UP and self.stage == ASSOCIATE and self.associate != user.name:
                raise DeskError(409, f"{self.associate or 'A colleague'} already has this one.") from missed
            if missed.why != HUNG_UP and (user.id, missed.why) not in self._missed:
                self._missed.add((user.id, missed.why))
                self._note(user.actor, "phone_not_answered", why=missed.why)
            raise
        finally:
            self._rings(ringing, False)

    def _still_there(self) -> None:
        if self._over.done():
            raise DeskError(409, "The caller has left.")

    def _connect(self, phone: PhoneCall, ticket: str, user: User) -> bool:
        """The ticket is theirs in any case. If the caller or they have just hung up, it goes on without the phone."""
        if self._over.done() or phone.ended:
            return False
        self._handoff(ticket, ACTIVE, None if user == PHONE_LINE else user.name)  # we usually know
        self._put_down()  # they may have picked up another one before
        self._phone, self._alone_since = phone, None
        self._tasks.start_soon(self._carry, phone, user)
        self._note(user.actor, "phone_answered")
        self._phone_is(on=True)
        return True

    async def _carry(self, phone: PhoneCall, user: User) -> None:
        """What the associate says on the phone, until somebody hangs up."""
        try:
            async for pcm in phone.heard():
                self._line.audio(pcm, live=True)
        finally:
            phone.hang_up()
        if phone is not self._phone:
            return  # that was us
        if phone.ended == HUNG_UP:  # maybe only because the caller is away and nobody answers
            return self.finish("connection lost" if self.away else "associate hung up")
        self._phone = None
        self._note(user.actor, "phone_lost")
        if not self.joined:
            self._alone_since = -math.inf  # so the ticket goes back to the queue at once
        self._phone_is(on=False, text=SAY[phone.ended])

    def _phone_is(self, on: bool, text: str = "") -> None:
        if self._headset:
            self._headset.send("phone", call_id=self.id, on=on, text=text)
        self._show_status()

    def talk_here(self, headset: Line) -> None:
        """The associate goes on with the microphone of their page."""
        if headset is self._headset and self.on_a_phone:
            self._put_down()
            self._phone_is(on=False)

    def _put_down(self) -> None:
        phone, self._phone = self._phone, None
        if phone:
            phone.hang_up()

    def stop_ringing(self, user_id: str | None = None) -> None:
        """All phones that ring for this call, or only that of one person."""
        for ringing in tuple(self._ringing):
            if user_id in (None, ringing.user.id):
                ringing.stop()

    def _ring_later(self, since: float) -> None:
        """Whoever picks up now would talk to nobody. So phones that ring by themselves stop until `_can_ring`."""
        if ringing := [each for each in self._ringing if is_phone(each.user.id)]:
            for each in ringing:
                each.stop()
            self._ring_at = since

    def _can_ring(self) -> bool:
        """Phones ring by themselves only for callers who can talk to whoever picks up, and once the assistant has said
        that somebody is on the way."""
        phones, conversation, waited = self._services.phones, self._conversation, time.monotonic() - self._entered
        anyone = self._services.forwarding or phones and phones.shared
        told = not conversation or conversation.quiet_for() > A_BREATH or waited > A_SENTENCE
        return bool(anyone and told and self.stage == WAITING and not self._leaving_at and not self.away
                    and all(self.caller_sound.values()))

    async def _phones(self, ticket: dict[str, Any]) -> list[Phone]:
        """Those that ring by themselves, in this order."""
        phones, forwarding = self._services.phones, self._services.forwarding
        shared = [self._sip_phone(ticket, PHONE_LINE, phones.shared)] if phones and phones.shared else []
        caller = self._callers_phone.number if self._callers_phone else None
        return shared + (await self._in_thread(forwarding.phones, ticket, caller) if forwarding else [])

    async def _ring_next(self) -> None:
        """One phone. If nobody answers, the next one is due at once, and after the last one there's a pause."""
        desk, pause, phone = self._services.desk, self._patience.ring_again, None
        try:
            ticket = await self._in_thread(desk.free, self.ticket, PHONE_LINE)
            phones = await self._phones(ticket)
            if not self._can_ring():  # that took a moment, and now they don't want to wait, or their connection broke
                pause = 0.0
            elif phone := self._search.next(phones):
                if not await self._missed_by(phone, ticket["id"]):
                    return
                pause = 0.0
            elif self._search.start_over() or self._none_could_ring(phones):
                self._nobody_yet = self._offered = True
        except DeskError:
            return  # somebody has them, or they've left
        except Exception:
            log.exception("call %s: the next phone can't ring", self.id)
            if phone:
                self._search.stopped(phone.user)
            await self._quietly(self._in_thread, desk.free, self.ticket, PHONE_LINE)
        self._ring_at = time.monotonic() + pause

    def _none_could_ring(self, phones: list[Phone]) -> bool:
        """All of them are in use, for example. The caller has waited for a while and doesn't know about callbacks."""
        waited = time.monotonic() - self._entered
        return (not self._offered and waited > self._patience.ring_again
                and any(phone.user != PHONE_LINE for phone in phones))

    async def _missed_by(self, phone: Phone, ticket: str) -> bool:
        """Ring it. Returns whether it's the next one's turn."""
        ringing, desk, why, error = _Ringing(phone.user), self._services.desk, LOST, 0
        try:
            await self._reach(ringing, phone.prepare, ticket, partial(desk.claim, ticket, phone.user))
            if self.on_a_phone or self._over.done():
                why = ANSWERED
            else:  # they've hung up again
                await self._in_thread(desk.free, ticket, PHONE_LINE)
        except NotReached as missed:
            if ringing.stopped:
                self._search.stopped(phone.user)
                return False
            if missed.why != HUNG_UP:
                why, error = missed.why, missed.error
        if phone.tried and why not in NOT_TRIED:
            self._save(phone.tried, why, error)
        if why == ANSWERED:
            self._search.answered(phone.user)
        else:
            self._search.missed(phone.user, why)
        return why != ANSWERED

    def _note(self, actor: str, event: str, **detail: str) -> None:
        self._save(partial(self._engine.calls.log, self.id, actor, event, **detail))

    # ---- time ------------------------------------------------------------------------------------------------------

    async def _watch(self) -> None:
        while True:
            await anyio.sleep(0.25)
            try:
                await self._check_time(time.monotonic())
            except Exception:
                await self._wait("the next step failed")

    async def _check_time(self, now: float) -> None:
        """What's due is only crossed off once it's done. If it fails, it's due again."""
        if self._away_since and now - self._away_since > self._patience.away:
            self.finish("connection lost")
        elif self._leaving_at and self._heard_everything():
            self._told = self._conversation.heard
            self.finish("nobody was free")
        elif self._leaving_at and now > self._leaving_at:
            self.finish("nobody was free")
        elif self.stage == ASSOCIATE and self._alone_since and now - self._alone_since > self._patience.associate:
            since = self._alone_since
            with suppress(DeskError):  # it's no longer theirs
                await self._in_thread(self._services.desk.disconnected, self.ticket)
            if self._alone_since == since:  # nobody else took the ticket in the meantime
                self._alone_since = None
                self._look_again()
        elif self.stage == WAITING and not self._leaving_at:
            if now - self._entered > self._patience.person:
                await self._nobody_free()
            elif self._nobody_yet and self._can_choose():
                await self._offer_callback()
            elif self._sound and not self.away:  # those who type can see that they're waiting
                self._remind(now)
            if self._ring_at and now > self._ring_at and self._can_ring():
                self._ring_at = None
                self._tasks.start_soon(self._ring_next)
        if self._conversation and not self._leaving_at:
            await self._check_assistant(self._conversation, now)

    def _remind(self, now: float) -> None:
        """Nobody waits in silence for long, or they think we've forgotten them."""
        if self._conversation:
            if self._conversation.quiet_for() > self._patience.reminder:
                self._conversation.note("handoff", {"status": "queued", "say": STAY, "next": "Say that, then wait."})
        elif now - self._reminded_at > self._patience.reminder:
            self._reminded_at = now
            self._notice(STAY)

    async def _check_assistant(self, conversation: Conversation, now: float) -> None:
        if now - self.started > self._patience.assistant:
            await self._request_person("technical_problem", "The call reached the assistant's time limit.")
            if self._conversation is conversation:
                conversation.stop()
                self._assistant_left()
                self._notice("Our assistant can't stay on the line any longer, so an associate will take it from here.")
        elif self.stage == ASSISTANT and not self.away:
            self._check_silence(conversation, now)

    def _heard_everything(self) -> bool:
        return (self._conversation is not None and not self.away
                and self._conversation.quiet_for() > self._patience.wrapped_up)

    def _check_silence(self, conversation: Conversation, now: float) -> None:
        patience, quiet = self._patience, conversation.quiet_for()
        enough = patience.keypad if self._keypad_open or not self._sound else patience.quiet
        finished = conversation.finished
        if self._back_at and quiet and now - self._back_at < patience.hello:
            return  # they may speak first, or still have something to listen to
        back, self._back_at = self._back_at is not None and quiet > 0, None
        if finished and self._heard_everything():
            self.finish("finished")
        elif (conversation.hasty and self._kept_at != self.metrics.wishes
              and not conversation.language):  # else it knows better than we do whether they said goodbye
            self._kept_at = self.metrics.wishes  # if it hangs up again, it's right: they said goodbye in other words
            conversation.stay_on()
        elif back and self._missed_words and not finished:
            conversation.note("connection", {
                "status": "back", "say": "Sorry, I lost you for a moment.",
                "next": "Say that. If they owe you an answer, ask for it again, because you missed it. Then wait."})
        elif quiet > enough:
            if self._nudged_at == self.metrics.turns:
                self.finish("no answer from the caller")
            else:
                self._nudged_at = self.metrics.turns
                conversation.note("quiet", {"status": "waiting", "say": "Are you still there?", "next": "Ask that."})

    def _can_choose(self) -> bool:
        """Whether the caller isn't in the middle of something else."""
        conversation = self._conversation
        return not (self.away or self._keypad_open or conversation and conversation.quiet_for() < A_PAUSE)

    async def _offer_callback(self) -> None:
        call_back, self._nobody_yet = await self._can_call_back(), False
        if self.stage != WAITING:
            return
        if self._conversation:
            at, first = (f" at {call_back}", "") if call_back else ("", "ask for the number, then ")
            self._conversation.note("handoff", {
                "status": "nobody_yet", "say": "I'm sorry, nobody has picked up yet. Would you like us to call you back"
                                               f"{at}, or do you want to keep waiting?",
                "next": f"Say that, then wait. If they want a callback, {first}call request_handoff again with "
                        "call_back true. If they'd rather wait, go on as before."})
        elif call_back:
            self._notice("Nobody has picked up yet. You can keep waiting. Or hang up, and we'll call you back at "
                         f"{call_back}.")

    async def _can_call_back(self) -> str:
        """At which number, in words for the caller."""
        try:
            call = await self._in_thread(self._engine.calls.get, self.id)
            return await self._in_thread(self._engine.call_back_at, call)
        except Exception:
            log.exception("call %s: can't tell whether we can call back, so we don't promise it", self.id)
            return ""

    async def _nobody_free(self) -> None:
        """The wait is over. Let the assistant break the news, if it's still on the line."""
        call_back = await self._can_call_back()
        if self.stage != WAITING:
            return  # somebody came after all
        self._leaving_at = time.monotonic() + (FAREWELL_SECONDS if self._conversation else 0.0)
        if self._conversation:
            self._tell_assistant("handoff", {
                "status": "nobody_free", "say": f"{_goodbye('nobody was free', call_back)} Goodbye.",
                "next": "Say that now, and use no tool. The call ends by itself."})


_LAST_WORDS = {
    "nobody was free": "Nobody is free right now.",
    "error": "Something went wrong on our side.",
    "service stopped": "We had to end this call on our side.",
    "no answer from the caller": "We couldn't hear you, so we ended the call.",
}
_TRY_AGAIN = {"connection lost", "service stopped"}  # a phone that's still there gets a new call


def _goodbye(reason: str, call_back: str) -> str:
    said = _LAST_WORDS.get(reason, "The call has ended.")
    if call_back:
        return f"{said} We'll call you back at {call_back}."
    return f"{said} Please try again later." if reason in ("nobody was free", "error", "service stopped") else said
