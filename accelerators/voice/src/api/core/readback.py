"""What the assistant said, seen from one request: the read-back, only its question again, or something else?

A yes agrees to whatever came right before it. So the read-back has to be there word for word, and nothing may follow it
but the question whether to go ahead. These are close to a read-back, and a yes to any of them must not take a fee off:

    Okay, I won't take the $29 late fee off your account. Is that right?
    I'll take the $29 late fee off your account, not today. Should I go ahead?
    I can connect you with an associate. Should I go ahead?
"""

from __future__ import annotations

import re
from functools import lru_cache

from .replies import among, verbs_in
from .speech import as_said

READ = "read"      # word for word, and then at most the question
BEGUN = "begun"    # it starts like the read-back
ASKED = "asked"    # the question again, or "Sorry, was that a yes?"
FILLER = "filler"  # "Sure, one moment.", "Great, I'll cancel that for you."
OTHER = "other"

_SMALL_WORDS = frozenset(
    "a am an and are at be by for going gonna i in is it its just me my now number of ok okay on our per so that the "
    "then these this those to uh um we will with you your".split())  # one more or less doesn't change what's agreed to
_LEAD_IN = frozenset(
    "again all alright back can certainly check confirm course double fine good got great happy hear heard help here "
    "let make mr mrs ms no more once perfect please problem read ready right sure thank thanks understood very well "
    "what yes".split())  # "Just to make sure:", "Great, here's what I'll do:"
_CLOSING = re.compile(r"[^.?!]*\?\s*$")
_SENTENCE = re.compile(r"(?<=[.?!])[\"')\]]*\s+|\n+")
_BREAK = re.compile(r"[.?!,;:]+(?=[\"')\]]*(?:\s|$))|\s[-\u2013\u2014]+\s|\u2014|\n+|$")

_QUESTION = re.compile(
    r"\b(go(ing)? ahead|proceed|continue|do (it|that|this|so)|(should|shall|can|may) (i|we)|(would|do) you (like|want)|"
    r"ok(ay)?|all? ?right|right|correct|fine|good|ready|sure|works?|confirm|agree|happy with|what you want)\b", re.I)
_STATED = re.compile(r"\b(please confirm|let me know)\b", re.I)  # asks without a question mark
_ASKING = frozenset(
    "ahead agree all alright can certain confirm continue correct do does everything fine go good happy have if know "
    "let like look looks may please proceed ready right shall should sound sounds sure want what work works would"
    .split())  # never "not", "or", "else", "again" or "repeat"
_TO_DO = re.compile(r"\b(?:(?:should|shall|can|may) (?:i|we)|(?:me|want|like) to) (?:just |now |then )?([a-z]+)", re.I)
_PARDON = re.compile(
    r"\W*((i'm |i am )?(so )?sorry|pardon( me)?|excuse me)?\W*("
    r"i (didn't|did not|couldn't|could not) (quite )?(catch|hear|get|understand) (that|you)|i missed that|"
    r"what was that|(can|could|would) you (please )?(say|repeat) (that|it)( again)?( for me)?|"
    r"(was|is) that a yes( or a no)?)?"
    r"( please)?\W*", re.I)
_FILLER = frozenset(
    "1 all alright bear care certainly check checking course do done fine get give great hang hold let moment no on "
    "perfect please problem right rush second sure take thank thanks time understood wait while working worries"
    .split())


@lru_cache(maxsize=1024)
def heard_as(text: str, read_back: str, name: str = "") -> str:
    """What a turn of the assistant was. `name` is the caller's, because "Okay Casey, I'll ..." is as good."""
    wanted, names, verbs = _words(terms(read_back)), frozenset(as_said(name)), set(verbs_in(read_back))
    if "?" not in text and all(word in _FILLER | names or among(word, verbs) for word in _words(text)):
        return FILLER if text.strip() else ""
    begun = False
    for start in (0, *(m.end() for m in _SENTENCE.finditer(text))):
        said = _words(text[start:], wanted)
        lead = next((at for at, word in enumerate(said) if word not in names | _LEAD_IN or word == wanted[0]), 0)
        both = min(len(said) - lead, len(wanted))
        begun = begun or both > 0 and said[lead:lead + both] == wanted[:both]
        if begun and any(_words(text[start:end.start()], wanted)[lead:] == wanted
                         and _only_asks(text[end.end():], read_back, names) for end in _BREAK.finditer(text, start)):
            return READ
    if begun:
        return BEGUN
    return ASKED if _only_asks(text, read_back, names) else OTHER


def terms(read_back: str) -> str:
    """A read-back without its closing question."""
    return _CLOSING.sub("", read_back).strip() or read_back


def _only_asks(text: str, read_back: str, names: frozenset[str]) -> bool:
    """Is every sentence of it the same question again, in any words? "Would you like me to repeat that?" isn't."""
    return all(_PARDON.fullmatch(said) or _asks_to_go_ahead(said, read_back, names)
               for said in _SENTENCE.split(text.replace("\u2019", "'")) if as_said(said))


def _asks_to_go_ahead(question: str, read_back: str, names: frozenset[str]) -> bool:
    verbs = {"go", "do", "proceed", "continue", "confirm", *verbs_in(read_back)}
    known = _ASKING | _SMALL_WORDS | names | set(as_said(read_back))
    asks = _QUESTION.search(question) and ("?" in question or _STATED.search(question))
    return bool(asks) and all(among(word, known) for word in as_said(question)) \
        and all(among(verb.lower(), verbs) for verb in _TO_DO.findall(question))


def _words(text: str, like: list[str] | None = None) -> list[str]:
    """The words that matter. "Forty-eight two fifteen" becomes 48215 when that's the number we're looking for."""
    said = " ".join(word for word in as_said(text) if word not in _SMALL_WORDS)
    for number in like or ():
        if number.isdigit() and len(number) > 3:
            said = re.sub(rf"\b{' ?'.join(number)}\b", number, said)
    return said.split()
