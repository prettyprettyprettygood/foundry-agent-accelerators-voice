"""Phone calls that Twilio brings to us, which makes them calls like those from a page.

Twilio asks what to do with a call, and we have it connect the sound to us over a WebSocket. When that connection
closes, it asks again. So a call survives a broken connection, and even a restart of this app, although the caller has
to start again then.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import time
from collections.abc import Awaitable, Callable, Mapping
from xml.etree import ElementTree
from xml.etree.ElementTree import Element

from .announcer import Say
from .phone_line import CallersPhone
from .speech import phone_number
from .switchboard import Switchboard

NOTICE = "This call may be monitored, and what's said may be kept."
START_AGAIN = "We had a problem on our side, and have to start again."
BROKEN = "We have a problem on our side. Please try again later."
CONNECT_WITHIN = 60  # seconds for Twilio to open the WebSocket
REMEMBERED = 300     # seconds that we know a phone after its call, in case Twilio still asks
CONNECTIONS = 10     # in one call. After that, something is wrong that doesn't go away
HEADERS = {name.lower(): name for name in ("User-to-User", "X-Call-Id", "X-Original-Call-Id", "X-Queue", "X-Intent",
                                           "X-Route", "X-Language")}  # that another phone system may send us

_CALL = re.compile(r"CA[0-9a-f]{32}")
_VALUE = re.compile(r"[\w .:;=+/-]{1,300}", re.ASCII)
_OVER = {"completed", "busy", "failed", "no-answer", "canceled"}
# What Twilio puts there when it doesn't know the number: "anonymous", "restricted" and so on, typed on a keypad
_NO_NUMBER = {"+266696687", "+7378742833", "+2562533", "+8656696", "+86282452253"}


class PhoneCalls:
    def __init__(self, board: Switchboard, say: Say, language: str, notice: str = ""):
        self.say = say
        self._board, self._language, self._notice = board, language, notice or NOTICE
        self._phones: dict[str, CallersPhone] = {}
        self._keys: dict[str, tuple[CallersPhone, float]] = {}  # each one opens one WebSocket, once

    async def prepare(self) -> None:
        """Azure Speech takes seconds for its first sentence, and the first caller would have to wait for that."""
        await self.say(self._notice)

    async def answer(self, secret: str, place: str, form: Mapping[str, str]) -> str:
        """Somebody calls. Returns what Twilio has to do. `place` is our own address, without the scheme."""
        self._tidy()
        sid = form.get("CallSid", "")
        if not _CALL.fullmatch(sid):
            return _twiml()
        phone = self._phones.get(sid)  # it asks twice if the first answer got lost
        if phone and phone.call:
            return self._connect(phone, place)
        return await self._start(phone or _phone(form, _token(secret, sid)), place)

    async def go_on(self, token: str, secret: Callable[[], Awaitable[str]], place: str,
                    form: Mapping[str, str]) -> str:
        """The WebSocket has closed, and Twilio asks what comes next. We only look up the secret if we don't know the
        call, so a new address or a problem with storage doesn't end the calls that are going on."""
        sid = form.get("CallSid", "")
        phone = self._phones.get(sid)
        right = phone.token if phone else _token(await secret(), sid)
        if not right or not hmac.compare_digest(token.encode(), right.encode()):
            return _twiml()
        call = self._board.calls.get(phone.call) if phone else None
        if form.get("CallStatus") in _OVER:
            if call:
                call.finish("caller hung up")
            return _twiml()
        if phone is None or phone.call and not call and not phone.over:  # we were restarted, or lost them for too long
            again = CallersPhone(sid, right, phone.number, phone.headers) if phone else _phone(form, right)
            return await self._start(again, place, self._sentence(START_AGAIN))
        phone.seen = time.monotonic()
        first = [self._sentence(text)] if (text := phone.for_twilio()) else []
        if phone.over:
            return _twiml(*first, Element("Hangup"))
        if not first:  # else we closed the connection ourselves, to have that said
            if phone.connections >= CONNECTIONS:
                if call:
                    call.finish("connection lost")
                return self.sorry()
            phone.connections += 1
        return self._connect(phone, place, *first)

    def pick_up(self, key: str) -> CallersPhone | None:
        """Whose sound comes over this WebSocket."""
        phone, until = self._keys.pop(key, (None, 0.0))
        return phone if time.monotonic() < until else None

    def put_down(self, phone: CallersPhone) -> None:
        phone.seen = time.monotonic()

    def sorry(self) -> str:
        return _twiml(self._sentence(BROKEN), Element("Hangup"))

    async def _start(self, phone: CallersPhone, place: str, *first: Element) -> str:
        """If we can say the notice, that happens while the assistant is still on its way. If we can't, Twilio does."""
        self._phones[phone.sid] = phone
        phone.connections = 1
        phone.notice = self._notice if await self.say(self._notice) else ""
        if not phone.notice:
            first = *first, self._sentence(self._notice)
        return self._connect(phone, place, *first)

    def _connect(self, phone: CallersPhone, place: str, *first: Element) -> str:
        key = secrets.token_urlsafe(24)
        self._keys[key] = phone, time.monotonic() + CONNECT_WITHIN
        connect = Element("Connect", action=f"https://{place}/next/{phone.token}")
        ElementTree.SubElement(connect, "Stream", url=f"wss://{place}/sound/{key}")
        return _twiml(*first, connect)

    def _sentence(self, text: str) -> Element:
        sentence = Element("Say", language=self._language)
        sentence.text = text
        return sentence

    def _tidy(self) -> None:
        now = time.monotonic()
        self._keys = {key: entry for key, entry in self._keys.items() if now < entry[1]}
        self._phones = {sid: phone for sid, phone in self._phones.items()
                        if phone.call in self._board.calls or now - phone.seen < REMEMBERED}


def _token(secret: str, sid: str) -> str:
    """Twilio can't sign in here, because it only knows the password for the first address. Empty without a secret."""
    return secret and hmac.new(secret.encode(), sid.encode(), hashlib.sha256).hexdigest()


def _phone(form: Mapping[str, str], token: str) -> CallersPhone:
    return CallersPhone(form["CallSid"], token, _caller(form), _headers(form))


def _twiml(*steps: Element) -> str:
    """Without any steps, Twilio hangs up."""
    response = Element("Response")
    response.extend(steps)
    return ElementTree.tostring(response, encoding="unicode")


def _caller(form: Mapping[str, str]) -> str | None:
    number = form.get("From", "").strip()
    return None if number in _NO_NUMBER else phone_number(number)


def _headers(form: Mapping[str, str]) -> dict[str, str]:
    """Twilio passes on what a phone system wrote into its SIP call. We only take what we know."""
    found = {HEADERS.get(name.removeprefix("SipHeader_").lower()): value for name, value in form.items()
             if name.startswith("SipHeader_") and _VALUE.fullmatch(value)}
    return {name: value for name, value in found.items() if name}
