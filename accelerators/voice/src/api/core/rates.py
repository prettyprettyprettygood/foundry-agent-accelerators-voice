"""Sound for phones. This app works with 24 kHz, a phone with the rate of its codec: 8, 16 or 48 kHz.

A filter takes out what the lower rate can't carry, or it would come back as a hiss. Every phone call needs this in both
directions, all the time. With numpy that's next to nothing. In plain Python it was most of the work of a call.
"""

from __future__ import annotations

import math

import numpy as np

OURS = 24_000
_REACH = 16      # samples of the lower rate that go into each new one
_KEEP = 0.92     # of the frequencies that fit into the lower rate; the rest fades out


class Rate:
    """Changes the sample rate of one stream of mono PCM16. It takes the pieces in order, whatever their length."""

    def __init__(self, source: int, target: int):
        shared = math.gcd(source, target)
        self._up, self._down = target // shared, source // shared
        self._filter = _low_pass(self._up, self._down)
        self._kept = np.zeros(len(self._filter) - 1)  # the end of the last piece, which the next one starts with
        self._next = 0  # where the next new sample is

    def __call__(self, pcm: bytes) -> bytes:
        if not pcm:
            return b""
        stretched = np.zeros(len(pcm) // 2 * self._up)  # with silence in between, at a rate that has room for both
        stretched[::self._up] = np.frombuffer(pcm, np.int16)
        sound = np.concatenate((self._kept, stretched))
        self._kept = sound[len(stretched):]
        new = np.convolve(sound, self._filter, "valid")[self._next::self._down]
        self._next = (self._next - len(stretched)) % self._down
        return new.round().clip(-32768, 32767).astype(np.int16).tobytes()


def _low_pass(up: int, down: int) -> np.ndarray:
    """A sinc with a Blackman window."""
    most = max(up, down)
    places = np.arange(_REACH * most) - (_REACH * most - 1) / 2
    values = np.sinc(places * _KEEP / most) * np.blackman(len(places))
    return values * up / values.sum()


def mono(pcm: bytes) -> bytes:
    return np.frombuffer(pcm, np.int16).reshape(-1, 2).mean(axis=1).astype(np.int16).tobytes()


def stereo(pcm: bytes) -> bytes:
    return np.frombuffer(pcm, np.int16).repeat(2).tobytes()
