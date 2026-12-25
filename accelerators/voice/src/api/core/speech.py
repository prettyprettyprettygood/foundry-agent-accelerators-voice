"""Helpers for text that is spoken or was spoken: identifiers, amounts and dates out, numbers and days in."""

from __future__ import annotations

import re
from collections.abc import Collection, Sequence
from datetime import date, timedelta

MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november",
          "december")
WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_SMALL = ("zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve",
          "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen")
_TENS = ("twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety")
_CARDINALS = {**{word: n for n, word in enumerate(_SMALL)}, **{word: n * 10 for n, word in enumerate(_TENS, 2)}}
_VALUES = {**_CARDINALS, **{f"{word}th": n for word, n in _CARDINALS.items()}, "first": 1, "second": 2, "third": 3,
           "fifth": 5, "eighth": 8, "ninth": 9, "twelfth": 12, "twentieth": 20, "thirtieth": 30}
_REPEAT = {"double": 2, "triple": 3}
NUMBER_WORDS = frozenset((*_VALUES, *_REPEAT, "hundred", "thousand"))

_O = r"\b(?<!\b[a-z][\s.-])o\b(?!['\u2019])"  # the O in "S O, 4 8" and in "o'clock" is a letter
_ONE = rf"(?:(?:double|triple)\s+)?(?:\d|\b(?:oh|{'|'.join(_CARDINALS)})\b|{_O})"
_NUMBERS = re.compile(rf"(?P<harmless>[$€£]\s?\d[\d,.]*|\b\d{{4}}-\d\d-\d\d\b"
                      rf"|\b(?:{'|'.join(MONTHS)})\s\d{{1,2}},?\s\d{{4}}\b)|{_ONE}(?:[\s,.-]*{_ONE})*", re.I)
HIDE_FROM = 6  # digits: the length of a verification code

_CURRENCIES = {"$": "dollars", "€": "euros", "£": "pounds"}
_AMOUNT = re.compile(r"([$€£])\s?(\d[\d,]*)(?:\.(\d\d))?\b")
_SAME = [(re.compile(pattern), instead) for pattern, instead in (
    ("\u2019", "'"), (r"\bcan(?:'t|not)\b", "can not"), (r"\bwon't\b", "will not"), (r"n't\b", " not"),
    (r"(?::00)?(?=\s?[ap]\.?\s?m\b)|:00\b|\bo'clock\b", " "),  # "9:00 am", "9 o'clock" and "9am" are the same time
    (r"'(?:ll|re|ve|s|d|m)\b", ""), ("%", " percent"),
    (r"(?<=\b[a-z])[ .-]+(?=[a-z]\b)", ""),  # "S O" and "SO"
    (r"\b(\d{1,2})(?:st|nd|rd|th)\b", r"\1"), (r"\b(dollar|euro|pound|cent)\b", r"\1s"),  # "a 29-dollar fee"
    (rf"\boh\b|{_O}", "zero"))]


def as_said(text: str) -> list[str]:
    """The words of a text in lower case and its numbers as digits: the same list, whichever way it was written.

    `It can't be $89.50 for S O, 4 8 two` -> it, can, not, be, 89, dollars, 50, cents, for, so, 482
    `the 3rd of June, 9 a.m.` -> the, june, 3, 9, a.m.
    """
    text = text.lower()
    for pattern, instead in _SAME:
        text = pattern.sub(instead, text)
    text = _AMOUNT.sub(_amount, text)
    text = re.sub(r"\b(double|triple)\s+([a-z]+|\d)", lambda m: f"{m[2]} " * _REPEAT[m[1]], text)
    parts = re.findall(r"\d{1,3}(?:,\d{3})+\b|\d+|[^\W\d_]+", text)
    found, at, one_by_one = [], 0, False
    while at < len(parts):
        number, end = _number(parts, at)
        single = end == at + 1 and (parts[at] in _SMALL[:10] or len(parts[at]) == 1 and parts[at].isdigit())
        if single and one_by_one:
            found[-1] += number
        elif end > at:
            found.append(number)
        elif parts[at] in ("am", "pm") and found and found[-1].isdigit():
            found.append(f"{parts[at][0]}.m.")  # "ten a.m." isn't the "am" of "I am"
        elif parts[at] in MONTHS and (day := _day_before(found, parts[at + 1:])):
            found[-day:] = [parts[at], found[-day]]  # "the 3rd of June" is June 3
        else:
            found.append(parts[at])
        at, one_by_one = max(end, at + 1), single
    return found


def _day_before(found: list[str], after: list[str]) -> int:
    """How many words back the day of a month is: 2 in "3 of June", 1 in "3 June", 0 in "May 3 June 4"."""
    back = 2 if found[-1:] == ["of"] else 1
    day, earlier = found[-back:][:1], found[:-back][-1:]
    if not day or not day[0].isdigit() or not 0 < int(day[0]) < 32 or earlier and earlier[0] in MONTHS:
        return 0
    return 0 if back == 1 and after and _number(after, 0)[1] else back


def _amount(match: re.Match) -> str:
    cents = f" {int(match[3])} cents" if match[3] not in (None, "00") else ""
    return f"{match[2]} {_CURRENCIES[match[1]]}{cents}"


def numbers(text: str) -> list[str]:
    """The numbers in a text as digits, written or spelled out. Digits read one at a time make one number.

    `$1,249.50 for S O, 4 8 two, by June twenty-first` -> 1249, 50, 482, 21
    """
    return [word for word in as_said(text) if word.isdigit()]


def _number(parts: list[str], at: int) -> tuple[str, int]:
    """One number and where it ends: `two hundred and forty nine` -> 249. It ends where it began if there is none."""
    if parts[at][0].isdigit():
        return parts[at].replace(",", ""), at + 1
    thousands, part, room = 0, None, 100  # room: what may still be added, such as a single digit after "forty"
    begin = at
    while at < len(parts):
        word, value = parts[at], _VALUES.get(parts[at])
        if value is not None and (part is None or 0 < value < room):
            part, room = (part or 0) + value, 10 if word in _TENS else 0
        elif word == "hundred" and (part or 1) < 100:
            part, room = (part or 1) * 100, 100
        elif word == "thousand" and not thousands:
            thousands, part, room = (part or 1) * 1000, None, 1000
        elif not (word == "and" and at > begin and room >= 100 and at + 1 < len(parts) and parts[at + 1] in _VALUES):
            break
        at += 1
    return str(thousands + (part or 0)), at


def digits(text: str) -> str:
    """Every digit in the order spoken: `A W ten four, double two` -> `10422`."""
    return "".join(numbers(text))


def mask_numbers(text: str, keep: Collection[str] = ()) -> str:
    """Hide long numbers, because callers sometimes say a code or a card number out loud. Amounts and dates stay.

    `keep` holds the reference numbers we gave out. Half of one is kept too, so it doesn't flicker while it's spoken.
    """
    def hide(match: re.Match) -> str:
        number = digits(match.group())
        if match["harmless"] or len(number) < HIDE_FROM or any(known.startswith(number) for known in keep):
            return match.group()
        return "\u2022" * len(number)
    return _NUMBERS.sub(hide, text)


def identifier(text: str) -> str:
    """Canonical form for comparing identifiers: uppercase letters and digits only."""
    return re.sub(r"[^A-Z0-9]", "", str(text).upper())


def spell(text: str) -> str:
    """`NS-48215` -> `N S, 4 8 2 1 5`, so synthesized speech reads characters rather than a number."""
    return ", ".join(" ".join(part) for part in re.findall(r"[A-Za-z]+|\d+", str(text)))


def counted(number: float, thing: str) -> str:
    """`1 day`, `2 days`."""
    return f"{number:g} {thing}" + ("" if number == 1 else "s")


def money(amount: float) -> str:
    return f"${amount:,.2f}".removesuffix(".00")


def spoken_date(value: str | date, today: date | None = None) -> str:
    day = date.fromisoformat(value) if isinstance(value, str) else value
    if today:
        distance = (day - today).days
        if distance in (-1, 0, 1):
            return ("yesterday", "today", "tomorrow")[distance + 1]
    return f"{day:%A}, {day:%B} {day.day}" if today and abs((day - today).days) < 7 else f"{day:%B} {day.day}"


def on_date(value: str | date, today: date) -> str:
    """`spoken_date` as part of a sentence: "today", but "on Thursday, June 18"."""
    spoken = spoken_date(value, today)
    return spoken if spoken in ("yesterday", "today", "tomorrow") else f"on {spoken}"


def listed(words: Sequence[str], last: str = "and") -> str:
    """`a`, `a and b`, `a, b and c`"""
    return words[0] if len(words) == 1 else f"{', '.join(words[:-1])} {last} {words[-1]}"


def which(said: str, names: Sequence[str]) -> int | None:
    """Which of these names someone means, by the words they used. None when there's no clear winner."""
    heard, *known = [{word.rstrip("s") for word in re.findall(r"[a-z0-9]+", text.lower())} for text in (said, *names)]
    scores = [len(heard & name) for name in known]
    best = max(scores, default=0)
    return scores.index(best) if best and scores.count(best) == 1 else None


def heard_date(text: str, today: date, *, past: bool = False) -> date | None:
    """The day someone means by "last night", "on Wednesday" or "June third". The opposite of `spoken_date`."""
    text, step = text.lower(), -1 if past else 1
    for near, pattern in ((-1, "yesterday|last night"), (1, "tomorrow"), (0, "today|tonight|this (morning|afternoon)")):
        if re.search(rf"\b({pattern})\b", text):
            return today + timedelta(days=near)
    if apart := re.search(r"\b([\w-]+(?: of)?) (day|week)s? (?:ago|from now)\b", text):
        count = int((numbers(apart[1]) or ["2" if "couple" in apart[1] else "1"])[0])
        return today + timedelta(days=step * count * (7 if apart[2] == "week" else 1))
    if month := re.search(rf"\b({'|'.join(MONTHS)})\b", text):
        day = (numbers(text[month.end():]) or numbers(text[:month.start()])[-1:] or ["0"])[0]
        return _nearest(MONTHS.index(month[1]) + 1, int(day), today, step)
    if weekday := re.search(rf"\b({'|'.join(WEEKDAYS)})\b", text):
        away = step * (WEEKDAYS.index(weekday[1]) - today.weekday()) % 7 or 7
        return today + timedelta(days=step * away)
    return None


def _nearest(month: int, day: int, today: date, step: int) -> date | None:
    """This date in the current year, or in the next or last one when it's on the wrong side of today."""
    for year in (today.year, today.year + step):
        try:
            found = date(year, month, day)
        except ValueError:
            continue
        if (found - today).days * step >= 0:
            return found
    return None
