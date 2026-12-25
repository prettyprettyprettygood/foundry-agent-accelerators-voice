"""What a short answer means: a yes, a no, or neither. English only, so any other language is unclear, which is safe.

Missing a yes costs one more question. Hearing one that was never said changes somebody's order. So an answer is a yes
only when there's nothing else in it: every word has to agree, be polite, or repeat what they were asked.
"Okay, let me think about it" agrees and then adds something, so it's asked again.
"""

from __future__ import annotations

import re

from .speech import NUMBER_WORDS, numbers

YES, NO, UNCLEAR = "yes", "no", "unclear"

_AGREE = re.compile(
    r"\b(yes|yeah|yep|yup|(?<!be )(?<!make )(?<!you )sure( thing)?|certainly|correct|absolutely|definitely|"
    r"confirm(ed)?|agreed|i (agree|accept)|please do|(just )?(go ahead|do (it|that))|go for it|proceed|by all means|"
    r"that('?s| is) (right|correct|fine)|sounds (good|great|fine|right|perfect)|works( for me)?|of course|"
    r"uh[- ]?huh|mm[- ]?hmm|mhm|"
    r"(?<!that's )(?<!that is )(?<!it's )(?<!it is )(?<!i'm )ok(ay)?)\b", re.I)  # "That's okay" can mean "no, thanks"
_OBJECT = re.compile(r"\b(no(?! problem| worries)|nope|nah|don't(?! mind| know)|do not|never|stop|forget it|wrong|"
                     r"incorrect|not (now|really|any ?more|today|yet))\b", re.I)
_REFUSE = re.compile(r"\b(don't|do not|never)\b(?! mind)[^.,;!?]*", re.I)  # nobody agrees with "don't do it"
_HEDGE = re.compile(
    r"\b(not|don't(?! mind)|but|actually|instead|unless|except|if|before|wait|hold on|hang on|maybe|"
    r"(a|one|half a) (second|sec|moment|minute))\b|\?|"
    r"(^|[,.;]\s*)((and|so|then) )?(what|how|why|when|which|who|where)\b|"
    r"(?<!that )(?<!it )(?<!this )\b(is|are|am|does|did|will|would|could|should|can|has|have|was|were) "  # a question,
    r"(i|you|we|it|that|this|they|there|the|my|your)\b|\bdo (i|you|we|they)\b|"             # even without the "?"
    r"\b(and|or|so|the|my|with|for|i|a|um|uh)\W*$", re.I)                                   # they weren't finished
_POLITE = re.compile(
    r"^\W*(oh|ah|er|well)\b|\b(thanks?( you)?( (so |very )?much| a lot)?( for (your|the) help)?|no (problem|worries)|"
    r"i don't mind|you (can|may|should)|all (right|good|set)|for sure|right away|as soon as (possible|you can)|let's|"
    r"(that|this|the)( right| correct)? one|i('d| would) (like|love) (that|(you )?to)|i want (you )?to|"
    r"(that's|that is) what i (want|wanted|need|said)|"
    r"(that|it)('d| would) be (great|good|fine|perfect|lovely|nice|wonderful)|is (great|good|fine|perfect)|"
    r"(i (do|would|am)|(it|that) (is|does))(?=\W*$|[,.;!]))\b", re.I)
_PADDING = frozenset(
    "a alright and awesome cents cool dollars exactly excellent fine for good great i i'm indeed it lovely ma'am me my "
    "nice now ok okay perfect please pls right sir so that the then them these thing this those thx to uh um very with "
    "wonderful your".split())  # "just", "only", "keep", "rather" and "guess" are left out on purpose

_ASKED = re.compile(r"[^.,;!?]*\?")
_CLOSING = re.compile(r"[^.?!]*\?\s*$")
_WORD = re.compile(r"[^\W\d_]+(?:'[^\W\d_]+)?")
_GO_AHEAD = re.compile(r"\b(go ahead|proceed|do (it|that|this)|(should|shall|may|can) i|me to|ok(ay)?|all? ?right|"
                       r"right|correct|fine|good|ready|sure|works?|(say|repeat) (that|it))\b", re.I)
_ASKING = _PADDING | set("again ahead all are be can correct could do does go is just like may or proceed ready repeat "
                         "say shall should sorry sound still sure want work works would you".split())


def classify(text: str, about: str = "") -> str:
    """Read an answer. `about` is what they were asked, because "Yes, cancel the helmet" may repeat its words."""
    text = text.replace("\u2019", "'").strip()
    agreed = bool(_AGREE.search(_REFUSE.sub("", text)))
    objected = bool(_OBJECT.search(_ASKED.sub("", text)))
    if agreed and not objected and not _HEDGE.search(text) and not _adds_something(text, about):
        return YES
    return NO if objected and not agreed else UNCLEAR


def _adds_something(text: str, about: str) -> bool:
    rest, known = _POLITE.sub(" ", _AGREE.sub(" ", text)), _words(terms(about))
    said, there = numbers(rest), numbers(about)
    if not set(said) <= set(there) and "".join(said) not in there:  # "forty-eight two fifteen" is still 48215
        return True
    return any(word not in _PADDING and word not in NUMBER_WORDS and not _among(word, known) for word in _words(rest))


def asks_to_go_ahead(question: str, read_back: str) -> bool:
    """Is this the same question again, in any words? "Would you like me to check your other order?" isn't."""
    question = re.sub(r",\s+[A-Z][\w'-]+(?=\?$)", "", question.replace("\u2019", "'").strip())  # "Go ahead, Casey?"
    closing, known = _CLOSING.search(read_back), _words(terms(read_back))
    asked, original = (" ".join(_WORD.findall(q.lower())) for q in (question, closing.group() if closing else ""))
    if original.count(" ") > 1 and asked.endswith(original):
        return True
    return bool(_GO_AHEAD.search(question)) and all(w in _ASKING or _among(w, known) for w in _words(question))


def terms(read_back: str) -> str:
    """A read-back without its closing question."""
    return _CLOSING.sub("", read_back).strip() or read_back


def _words(text: str) -> set[str]:
    return {word.removesuffix("'s") for word in _WORD.findall(text.replace("\u2019", "'").lower())}


def _among(word: str, known: set[str]) -> bool:
    """Also in another form: "cancellation" for "cancel"."""
    return word in known or any(min(len(word), len(k)) > 3 and (word.startswith(k) or k.startswith(word))
                                for k in known)
