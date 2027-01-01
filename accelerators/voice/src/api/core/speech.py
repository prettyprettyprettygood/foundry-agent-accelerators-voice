"""Helpers for text that is spoken or was spoken: identifiers, amounts and dates out, numbers and days in."""

from __future__ import annotations

import re
from collections.abc import Collection, Iterator, Sequence
from datetime import date, datetime, time, timedelta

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
HIDE_FROM = 6  # digits: the length of a verification code
_WORD = rf"\b(?:{'|'.join(_CARDINALS)}|hundred|thousand)\b"
_HARMLESS = "|".join((
    r"[$€£]\s?(?:\d{1,3}(?:,\d{3})+|\d{1,5}(?!\d)|\d+(?=\.\d\d(?!\d)))(?:\.\d\d?)?",  # but not "$482915"
    rf"(?:(?:\d[\d,.]{{0,12}}|{_WORD})[\s-]+(?:and\s+)?){{1,12}}(?:dollars?|euros?|pounds?|cents?|percent|miles?|kilometers?)\b",
    r"(?<!\d)(?:19|20)\d\d-(?:0\d|1[0-2])-(?:[0-2]\d|3[01])(?!\d)", r"(?<!\d)\d\d?[/.]\d\d?[/.](?:19|20)\d\d(?!\d)",
    rf"\b(?:{'|'.join(MONTHS)})\s\d{{1,2}}(?:st|nd|rd|th)?,?\s\d{{4}}\b", r"(?<!\d)(?:[01]?\d|2[0-3]):[0-5]\d(?!\d)",
    r"\b0x[\da-f]+\b", r"(?-i:\b(?!PIN|CODE|CV[CV])[A-Z]{2,5}\d{4,8}\b)"))  # an error code, and "KB5034441"
_PART = re.compile(rf"(?P<harmless>{_HARMLESS})"
                   rf"|(?P<number>(?:(?:double|triple)\s+)?(?:\d+|\boh\b|{_WORD}|{_O}))"
                   r"|\b(?:um|uh|erm?|hmm?|and|then|ok|okay|like|no|wait|sorry|dash|hyphen|space|slash|dot|point)\b"
                   r"|(?P<word>[^\W\d_]+|[$€£])", re.I)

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
    """Hide long numbers, because callers sometimes say a code or a card number out loud. Amounts, dates and times stay.

    `keep` holds the digits of numbers that are ours, such as the order that a call is about.
    """
    for start, end in reversed(list(_long_numbers(text, keep))):
        text = text[:start] + "\u2022" * len(digits(text[start:end])) + text[end:]
    return text


def long_numbers(text: str) -> set[str]:
    """The numbers that `mask_numbers` would hide in a text of our own. With these in `keep`, they stay readable."""
    return {digits(text[start:end]) for start, end in _long_numbers(text)}


def _long_numbers(text: str, keep: Collection[str] = ()) -> Iterator[tuple[int, int]]:
    """Where they are. "4 8 2, um, 9 1 5" is one number, because nothing but a pause is in the middle of it."""
    said: list[re.Match] = []
    for part in (*_PART.finditer(text), None):
        if part and part["number"]:
            said.append(part)
        elif said and (part is None or part.lastgroup):
            for first, last in _not_ours([_digits(p.group()) for p in said], keep):
                start, end = said[first].start(), said[last].end()
                if len(digits(text[start:end])) >= HIDE_FROM:
                    yield start, end
            said = []


def _not_ours(said: list[str], keep: Collection[str]) -> Iterator[tuple[int, int]]:
    """The first and last part of every stretch that isn't one of our numbers."""
    begin = at = 0
    while at < len(said):
        number, end = "", at
        while end < len(said) and number not in keep and any(ours.startswith(number + said[end]) for ours in keep):
            number, end = number + said[end], end + 1
        if number in keep or number and at == begin and end == len(said):  # or the first half of one we're saying
            if at > begin:
                yield begin, at - 1
            begin = at = end
        else:
            at += 1
    if at > begin:
        yield begin, at - 1


def _digits(part: str) -> str:
    """`double four` -> `44`. "Hundred" has none, because nobody says one of our numbers like that."""
    *repeat, one = part.lower().split()
    return (one if one.isdigit() else str(_VALUES.get(one, "?" if one in NUMBER_WORDS else 0))) * _REPEAT.get(
        "".join(repeat), 1)


def phone_number(text: str) -> str | None:
    """A number to call, as it was given to us. None if it can't be one: a code is shorter, a card number is longer."""
    text = text.strip()
    number = re.fullmatch(r"(\+?[\d\s().-]+?)(?:[\s,]*(?:x|ext\.?|extension)\s*\d{1,6})?", text, re.I)
    return text if number and 7 <= len(digits(number[1])) <= 15 else None


def identifier(text: str) -> str:
    """Canonical form for comparing identifiers: uppercase letters and digits only."""
    return re.sub(r"[^A-Z0-9]", "", str(text).upper())


def spell(text: str) -> str:
    """`NS-48215` -> `N S, 4 8 2 1 5`, so synthesized speech reads characters rather than a number."""
    return ", ".join(" ".join(part) for part in re.findall(r"[A-Za-z]+|\d+", str(text)))


def translated(result: dict, language: str = "") -> dict:
    """What we give the assistant to say is in English. In a call that isn't, it often read that out as it was, until
    `next` began like this. Without `language`, we don't know whether the call is one of those."""
    if not result.keys() & {"say", "read_back"}:
        return result
    how = f"{language}, not in English" if language else "the language you're speaking with the caller"
    return {**result, "next": f"Say it in {how}. {result.get('next', '')}".strip()}


def counted(number: float, thing: str) -> str:
    """`1 day`, `2 days`."""
    return f"{number:g} {thing}" + ("" if number == 1 else "s")


def money(amount: float) -> str:
    return f"${amount:,.2f}".removesuffix(".00")


def spoken_date(value: str | date, today: date | None = None) -> str:
    """`June 18`. With `today` also "yesterday", "today" or "tomorrow", and the weekday if it's within six days."""
    day = value.date() if isinstance(value, datetime) else value
    day = date.fromisoformat(day[:10]) if isinstance(day, str) else day
    if today:
        distance = (day - today).days
        if distance in (-1, 0, 1):
            return ("yesterday", "today", "tomorrow")[distance + 1]
    return f"{day:%A}, {day:%B} {day.day}" if today and abs((day - today).days) < 7 else f"{day:%B} {day.day}"


def on_date(value: str | date, today: date) -> str:
    """`spoken_date` as part of a sentence: "today", but "on Thursday, June 18"."""
    spoken = spoken_date(value, today)
    return spoken if spoken in ("yesterday", "today", "tomorrow") else f"on {spoken}"


def spoken_time(value: str | datetime) -> str:
    """`2026-06-18T15:30`, or only `15:30` -> `3:30 PM`"""
    at = value if isinstance(value, datetime) else time.fromisoformat(value.partition("T")[2] or value)
    if at.minute == 0 and at.hour in (0, 12):
        return "noon" if at.hour else "midnight"
    minutes = f":{at.minute:02}" if at.minute else ""
    return f"{at.hour % 12 or 12}{minutes} {'PM' if at.hour > 11 else 'AM'}"


def listed(words: Sequence[str], last: str = "and") -> str:
    """`a`, `a and b`, `a, b and c`"""
    return words[0] if len(words) == 1 else f"{', '.join(words[:-1])} {last} {words[-1]}"


def shortened(text: str, most: int) -> str:
    """Whole sentences up to that many characters. If the first one is longer already, then only its beginning."""
    text = " ".join(text.split())
    if len(text) <= most:
        return text
    ends = [end.start() for end in re.finditer(r"(?<=[.!?]) ", text[:most + 1])]
    return text[:ends[-1]] if ends else f"{text[:most].rpartition(' ')[0]} ..."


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
