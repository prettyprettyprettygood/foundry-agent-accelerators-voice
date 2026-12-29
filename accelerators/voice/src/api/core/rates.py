"""Sound for phones. This app works with 24 kHz, a phone with the rate of its codec: 8, 16 or 48 kHz.

A filter takes out what the lower rate can't carry, or it would come back as a hiss. Both directions of a call take
about 2% of a CPU, so plain Python is enough.
"""

from __future__ import annotations

import math
from array import array

try:
    from math import sumprod
except ImportError:  # Python 3.11
    def sumprod(a: list[float], b: list[float]) -> float:
        return sum(x * y for x, y in zip(a, b, strict=True))

OURS = 24_000
_REACH = 16      # samples of the lower rate that go into each new one
_KEEP = 0.92     # of the frequencies that fit into the lower rate; the rest fades out


class Rate:
    """Changes the sample rate of one stream of mono PCM16. It takes the pieces in order, whatever their length."""

    def __init__(self, source: int, target: int):
        shared = math.gcd(source, target)
        self._up, self._down = target // shared, source // shared
        self._filters = _filters(self._up, self._down)
        self._width = len(self._filters[0])
        self._kept = [0.0] * (self._width - 1)  # the end of the last piece, which the next one starts with
        self._next = 0  # where the next new sample is, in fractions of an old one

    def __call__(self, pcm: bytes) -> bytes:
        old = self._kept + [float(sample) for sample in array("h", pcm)]
        places = len(old) - self._width + 1
        new, at = array("h"), self._next
        while at < places * self._up:
            start, fraction = divmod(at, self._up)
            value = round(sumprod(self._filters[fraction], old[start:start + self._width]))
            new.append(max(-32768, min(32767, value)))
            at += self._down
        self._next, self._kept = at - places * self._up, old[places:]
        return new.tobytes()


def _filters(up: int, down: int) -> list[list[float]]:
    """A low-pass filter (a sinc with a Blackman window), split into one filter for each fraction of an old sample."""
    length = _REACH * up * math.ceil(down / up)
    cut, middle = _KEEP / max(up, down), (length - 1) / 2
    values = []
    for i in range(length):
        x, turn = i - middle, 2 * math.pi * i / (length - 1)
        window = 0.42 - 0.5 * math.cos(turn) + 0.08 * math.cos(2 * turn)
        values.append(window * (math.sin(math.pi * cut * x) / (math.pi * x) if x else cut))
    volume = up / sum(values)
    return [[value * volume for value in reversed(values[fraction::up])] for fraction in range(up)]


def mono(pcm: bytes) -> bytes:
    both = array("h", pcm)
    return array("h", [(left + right) // 2 for left, right in zip(both[::2], both[1::2], strict=True)]).tobytes()


def stereo(pcm: bytes) -> bytes:
    both = array("h", bytes(2 * len(pcm)))
    both[::2] = both[1::2] = array("h", pcm)
    return both.tobytes()
