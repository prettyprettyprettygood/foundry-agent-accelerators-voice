"""What a phone caller hears from us and not from the assistant, in the assistant's voice.

A page can show a notice or read it aloud. A phone can't, and sometimes the assistant isn't there to say it. So Azure
Speech turns these few sentences into telephone sound. Most of them come up again and again, so they are kept.
"""

from __future__ import annotations

import logging
import math
import time
from collections.abc import Awaitable, Callable, Mapping
from typing import Any
from urllib.parse import urlsplit
from xml.sax.saxutils import escape, quoteattr

import requests

log = logging.getLogger("voice.announcer")

KEEP = 100  # sentences
PAUSE = 30  # seconds after a failure, in which we don't ask for another sentence
_SCOPE = "https://cognitiveservices.azure.com/.default"
_SOUND = "raw-8khz-8bit-mono-mulaw"
_SECONDS = (3, 5)  # to connect, and to answer. Meanwhile the caller hears nothing

Say = Callable[[str], Awaitable[bytes | None]]  # a sentence as telephone sound, or None if that doesn't work


class Announcer:
    def __init__(self, project_endpoint: str, voice: Mapping[str, Any], credential: Any,
                 in_thread: Callable[..., Awaitable[Any]]):
        account = (urlsplit(project_endpoint).hostname or "").partition(".")[0]
        self._url = f"https://{account}.cognitiveservices.azure.com/tts/cognitiveservices/v1"
        self._voice, self._credential, self._in_thread = voice, credential, in_thread
        self._known: dict[str, bytes] = {}
        self._failed_at = -math.inf

    async def say(self, text: str) -> bytes | None:
        """While Azure Speech is down, only one caller in a while has to wait until we notice."""
        if text not in self._known:
            if time.monotonic() - self._failed_at < PAUSE:
                return None
            try:
                sound = await self._in_thread(self._speak, text)
            except Exception as error:  # whatever it is, the call goes on
                log.warning("Azure Speech can't say a sentence for a caller: %s", error)
                self._failed_at = time.monotonic()
                return None
            if len(self._known) >= KEEP:
                self._known.clear()
            self._known[text] = sound
        return self._known[text]

    def _speak(self, text: str) -> bytes:
        spoken = (f'<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" '
                  f'xml:lang={quoteattr(self._voice["language"])}><voice name={quoteattr(self._voice["name"])}>'
                  f"{escape(text)}</voice></speak>")
        answer = requests.post(self._url, data=spoken.encode(), timeout=_SECONDS, headers={
            "Authorization": f"Bearer {self._credential.get_token(_SCOPE).token}",
            "Content-Type": "application/ssml+xml", "X-Microsoft-OutputFormat": _SOUND,
            "User-Agent": "voice-call-center"})
        answer.raise_for_status()
        return answer.content


async def speechless(text: str) -> None:
    """Without a Foundry project there's no Azure Speech either. Then Twilio's own voice has to say it."""
