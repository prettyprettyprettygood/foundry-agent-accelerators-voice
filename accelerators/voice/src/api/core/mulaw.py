"""G.711 mu-law, the sound of the telephone network: one byte for each sample, finer for quiet sounds than for loud.

Python's own module for it, audioop, is gone since version 3.13. Two tables do the same.
"""

from __future__ import annotations

from array import array

SILENCE = b"\xff"
_BIAS, _LOUDEST = 0x84, 32_635


def _decoded(byte: int) -> int:
    byte = ~byte & 0xFF
    size = (((byte & 0x0F) << 3) + _BIAS << (byte >> 4 & 7)) - _BIAS
    return -size if byte & 0x80 else size


def _encoded(sample: int) -> int:
    sign, size = (0x80, -sample) if sample < 0 else (0, sample)
    size = min(size, _LOUDEST) + _BIAS
    exponent = size.bit_length() - 8
    return ~(sign | exponent << 4 | size >> exponent + 3 & 0x0F) & 0xFF


_PCM = array("h", map(_decoded, range(256)))
_MULAW = bytes(_encoded(sample - 65_536 if sample > 32_767 else sample) for sample in range(65_536))


def decode(sound: bytes) -> bytes:
    """To PCM16."""
    return array("h", [_PCM[byte] for byte in sound]).tobytes()


def encode(pcm: bytes) -> bytes:
    """From PCM16. Read without a sign, each sample is its own place in the table."""
    return bytes([_MULAW[sample] for sample in array("H", pcm)])
