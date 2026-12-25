"""Writes a sentence the way someone says it, for tests of what the assistant and the caller may have said."""

import re

from core.speech import MONTHS

ONES = ("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
        "seventeen eighteen nineteen").split()
TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split()
ORDINALS = {"one": "first", "two": "second", "three": "third", "five": "fifth", "eight": "eighth", "nine": "ninth",
            "twelve": "twelfth", "twenty": "twentieth", "thirty": "thirtieth"}


def aloud(text: str) -> str:
    """`$1,249.50 on June 18` -> `one thousand two hundred forty-nine dollars and fifty cents on June eighteenth`"""
    text = re.sub(r"(?<=\d):(0?)(?=\d)", lambda match: " oh " if match[1] else " ", text)  # 9:05 is "nine oh five"
    text = re.sub(r"\$([\d,]+)(?:\.(\d\d))?", _amount, text)
    text = re.sub(rf"\b({'|'.join(MONTHS)}) (\d+)\b", _day, text, flags=re.I)
    return re.sub(r"\d+", _number, text)


def _amount(match: re.Match) -> str:
    cents = f" and {_words(int(match[2]))} cents" if match[2] else ""
    return f"{_words(int(match[1].replace(',', '')))} dollars{cents}"


def _day(match: re.Match) -> str:
    start, dash, last = _words(int(match[2])).rpartition("-")
    return f"{match[1]} {start}{dash}{ORDINALS.get(last, f'{last}th')}"


def _number(match: re.Match) -> str:
    """Long numbers are read digit by digit, such as the end of a card number."""
    return " ".join(ONES[int(digit)] for digit in match[0]) if len(match[0]) > 3 else _words(int(match[0]))


def _words(number: int) -> str:
    for size, name in ((1000, "thousand"), (100, "hundred")):
        if number >= size:
            rest = f" {_words(number % size)}" if number % size else ""
            return f"{_words(number // size)} {name}{rest}"
    ten, one = divmod(number, 10)
    return ONES[number] if number < 20 else TENS[ten - 2] + (f"-{ONES[one]}" if one else "")
