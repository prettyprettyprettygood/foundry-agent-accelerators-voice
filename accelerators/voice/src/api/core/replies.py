"""What a caller's answer means. English only, so an answer in another language never counts as a yes, which is safe.

Missing a yes costs one more question. Hearing one that was never said changes somebody's order. So an answer is a yes
only when there's nothing else in it: every word has to agree, be polite, or repeat what they were asked.
"Okay, but keep the socks" agrees and then adds something, so it isn't a yes.
"""

from __future__ import annotations

import re

from .speech import as_said

YES, NO = "yes", "no"
UNCLEAR = "unclear"  # they hesitate, or say yes and no: asking again is enough
MORE = "more"        # there's something else in it, which has to be dealt with first
POLITE = "polite"    # "Thank you": whatever they answered before still stands

_AGREE = re.compile(
    r"^\W*((oh|well|um+|uh+|hm+)\W+)*(all? ?right|fine)\b|"
    r"\b(yes|yeah|yep|yup|(?<!be )(?<!make )(?<!you )sure( thing)?|certainly|correct|absolutely|definitely|affirmative|"
    r"confirm(ed)?|agreed|i (agree|accept)|i do(?=\W*$|[,.;!])|please do( so)?|(just )?(go( right)? ahead|do (it|that)|"
    r"go for it)|proceed|by all means|sounds (good|great|fine|right|perfect)|works( for me)?|of course|"
    r"that('?s| is) (right|correct|fine)|(that|it)('?s| is) (ok(ay)?|fine|good|all? ?right) (with|for|by) me|"
    r"(that|it)('ll|'d| will| would) be (ok(ay)?|great|good|fine|perfect|lovely|nice|wonderful)|"
    r"i('m| am) (ok(ay)?|fine|good|happy) with (it|that|this)|uh[- ]?huh|mm[- ]?hmm|mhm|"
    r"(?<!that's )(?<!that is )(?<!it's )(?<!it is )(?<!i'm )(?<!i am )ok(ay)?)\b", re.I)  # "That's okay" can mean no
_OBJECT = re.compile(r"\b(no(?! problem| worries)|nope|nah|don't(?! mind| know)|do not|never|stop|forget it|wrong|"
                     r"incorrect|not (now|really|any ?more|today|yet))\b", re.I)
_REFUSE = re.compile(r"\b(don't|do not|never)\b(?! mind)[^.,;!?]*", re.I)  # nobody agrees with "don't do it"
_HEDGE = re.compile(
    r"\b(not|don't(?! mind)|but|actually|instead|unless|except|if|before|wait|hold on|hang on|maybe|"
    r"(a|one|half a) (second|sec|moment|minute))\b|\?|"
    r"(^|[,.;]\s*)((and|so|then) )?(what|how|why|when|which|who|where)\b|"
    r"(?<!that )(?<!it )(?<!this )\b(is|are|am|does|did|will|would|could|should|can|has|have|was|were) "  # a question,
    r"(i|you|we|it|that|this|they|there|the|my|your)\b|\bdo (i|you|we|they)\b|"  # even without the "?"
    r"\b(and|or|(?<!do )so|the|my|with|for|i|a|um|uh)\W*$", re.I)                # they weren't finished
_POLITE = re.compile(
    r"^\W*(oh|ah|er|well)\b|\b(thanks?( you)?( (so |very )?much| a lot)?( for (your|the) help)?|no (problem|worries)|"
    r"i don't mind|you (can|may|should)|all (right|good|set)|for sure|right away|as soon as (possible|you can)|let's|"
    r"(that|this|the)( right| correct)? one|i('d| would) (like|love) (that|(you )?to)|i want (you )?to|"
    r"(that's|that is) what i (want|wanted|need|said)|i understand( that)?|is (great|good|fine|perfect)|"
    r"(i (would|am)|(it|that) (is|does))(?=\W*$|[,.;!]))\b", re.I)
_PADDING = frozenset(
    "a alright and awesome cool exactly excellent fine for go good great i i'm indeed it lovely ma'am me my nice now "
    "ok okay perfect please pls right sir so that the then them these thing this those thx to very will with "
    "wonderful your".split())  # "just", "only", "keep", "rather" and "guess" are left out on purpose
_SOUNDS = frozenset("hm hmm um umm uh".split())
_HESITATION = _PADDING | _SOUNDS | frozenset(
    "about be do eh er erm guess half hang hold idea if know let maybe mm no not oh on perhaps possibly probably "
    "really sorry still suppose sure think wait want well yeah yes yet".split())
_WHILE = re.compile(r"\b(a|one|half a) (second|sec|moment|minute)\b", re.I)
_ASKED = re.compile(r"[^.,;!?]*\?")
_LIGHT = frozenset("arrange book create file get make open place put request reserve schedule set start take".split())
_ENDINGS = frozenset("s es d ed ing led ling lation ation ion tion ment".split())
_GOODBYE = re.compile(
    r"\b((good ?)?bye([- ]?bye)*|good ?(night|day)|cheers|ta([- ]?(ra|ta))?|take care( of yourself)?|so long|"
    r"god bless( you)?|likewise|(the )?same to you|(see|talk to|speak to|catch) (you|ya)( (soon|later|around|then))?|"
    r"talk (soon|later)|merry christmas|happy (holidays|new year|easter)|"
    r"((many )?thanks|thank (you|ya))( kindly| (so|very) much| a (lot|bunch|million)| heaps| again)*"
    r"( for (((all|everything)( of)? )?(your|the|that|this)( (great|quick|kind))?"
    r"( (help|time|call|info(rmation)?|assistance|patience|support|service))?|everything|helping( me)?( out)?))?|"
    r"(i )?((really|do|truly) )*appreciate (it|that|(all )?(your|the) (help|time))|much (appreciated|obliged)|"
    r"(i (think|guess|believe) )?that('?s| is| was| will be|'?ll be|'?ll do) ?(all|it|everything|me)?"
    r"( (that )?(i|we)('ve| have)? (need|want|got|ha(ve|d))(ed)?)?( to (ask|know))?( (for|from) (me|now|today))?|"
    r"((there('?s| is)|i have) )?nothing (else|more)|(i('m| am)|we('re| are)) off|(i('ve| have) )?(gotta|got to) go|"
    r"i('ll| will) (leave it (there|at that)|let you go)|no (worries|problem)|(i )?will do|"
    r"((i|you|that|we)('m|'re|'s| am| are| is) )?(all )?(good|set|done|sorted|finished)( (here|for now))?|"
    r"you('ve| have)?( been| were)? (very |so |really |super |most |a (great|big|huge|real) )*(help|helpful|kind)|"
    r"(you )?(have|enjoy) (yourself )?(a |the |your )?((very|really) )?"
    r"(good|great|nice|lovely|wonderful|fantastic|blessed|rest of)?"
    r"( (rest of )?(your |the )?(one|day|evening|night|weekend|week|afternoon|morning|holidays?))?)\b", re.I)
_ACCEPTS = frozenset(
    "alright awesome brilliant cool excellent fantastic fine good grand great lovely mm nice ok okay perfect right "
    "righto sounds super sure sweet too very wonderful you".split())
_NOTHING_NEW = _ACCEPTS | frozenset(
    "a ah all and for hey hm hmm lot ma'am mate much no nope now oh really sir so stuff that's then today uh um well "
    "yeah yep yes".split())
_GOES_ON = re.compile(r"\b(a|and|for|hey|(?<!mm[- ])hm+|oh|so|that's|uh|um+|(?<!very )well)\W*$", re.I)
_AGAIN = re.compile(
    r"\W*((oh|wait|hey|well|okay|um+|uh+)\W+)*(("
    r"((i'm|i am) )?(so |very )?sorry|pardon( me)?|i beg your pardon|excuse me|huh|come again|(say )?what|"
    r"what('s| is) that|what (did|was|were) (you|that|it)( just)?( say(ing)?)?( again| just now)?|"
    r"((can|could|would|will) you )?(please )?(say|repeat) (that|it|what you( just)? said)( again| once more| for me)*|"
    r"i ((didn't|did not|couldn't|could not|can't) (quite |really )?(catch|hear|get|understand)|missed) "
    r"(you|that|it|what you( just)? said|(that|the) last (bit|part))"
    r")(\W+please)?\W*)+", re.I)


def classify(text: str, about: str = "") -> str:
    """Read an answer. `about` is what they were asked, because "Yes, cancel the helmet" may repeat its words."""
    text = text.replace("\u2019", "'").strip()
    agreed = bool(_AGREE.search(_REFUSE.sub("", text))) or _asks_for_it(text, about)
    objected = bool(_OBJECT.search(_ASKED.sub("", text)))
    if agreed and not objected and not _HEDGE.search(text) and not _adds_something(text, about):
        return YES
    if objected and not agreed:
        return NO
    rest = as_said(_POLITE.sub(" ", _WHILE.sub(" wait ", _AGREE.sub(" ", text))))
    if any(word not in _HESITATION for word in rest) or "?" in text and not agreed:
        return MORE
    hesitates = agreed or not text or _HEDGE.search(text) or any(word not in _PADDING for word in rest)
    return UNCLEAR if hesitates else POLITE


def says_goodbye(text: str) -> bool:
    """ "Okay, thanks, bye", and nothing that anybody would have to answer. A mere yes or no may well be an answer, and
    after "Oh, and" there's more to come. If we miss a goodbye, the assistant answers it. If we hear one that wasn't,
    we hang up on somebody."""
    rest, goodbyes = _GOODBYE.subn(" ", text := text.replace("\u2019", "'"))
    words = set(re.findall(r"[^\W\d_]+(?:'[a-z]+)?|\d+", rest.lower()))
    done = bool(goodbyes or words & _ACCEPTS) and words <= _NOTHING_NEW
    return done and "?" not in text and not _GOES_ON.search(text)


def asks_again(text: str) -> bool:
    """ "Sorry, what did you say?", and nothing else."""
    return bool(_AGAIN.fullmatch(text.replace("\u2019", "'")))


def _asks_for_it(text: str, about: str) -> bool:
    """ "Please cancel it", when the question was "I'll cancel order 48215. Should I go ahead?" """
    said, verbs = re.match(r"\W*(?:please\W+)?([a-z]+) (?:it|the|my|this)\b(?!\W*\?)", text, re.I), verbs_in(about)
    return bool(said and verbs) and said[1].lower() == verbs[0]


def _adds_something(text: str, about: str) -> bool:
    rest, known, verbs = as_said(_POLITE.sub(" ", _AGREE.sub(" ", text))), set(as_said(about)), verbs_in(about)
    said = [word for word in rest if word.isdigit()]
    if not set(said) <= known and "".join(said) not in known:  # "forty-eight two fifteen" is still 48215
        return True
    if verbs and re.search(rf"\b{verbs[0]} (the |my |your )?(whole |entire )(order|thing)\b", text, re.I):
        known |= {"whole", "entire", "order"} if verbs[0] in as_said(about)[:3] else set()
    if any(not (word.isdigit() or word in _PADDING | _SOUNDS or among(word, known)) for word in rest):
        return True
    # "Yes, order the helmet" has only words from "I'll cancel order 48215, the helmet", and asks for the opposite.
    does = [word.lower() for word in re.findall(r"\b([a-z]+) (?=(?:a|an|another|it|my|that|the|these|this|those)\b)"
                                                r"(?!the \d)", text, re.I)]
    return bool(verbs) and verbs[0] not in _LIGHT and any(
        word not in _PADDING and word in known and not among(word, set(verbs)) for word in does)


def verbs_in(read_back: str) -> list[str]:
    """What we would do: cancel and refund in "I'll cancel order 48215, the helmet, and refund $89 to your Visa"."""
    found = re.findall(r"\b(?:i'll|i will|and) ([a-z]+)", read_back.replace("\u2019", "'"), re.I)
    return [word.lower() for word in found]


def among(word: str, known: set[str]) -> bool:
    """Also in another form: "cancellation" for "cancel". But "later" isn't a form of "late"."""
    return word in known or any(_same_stem(*sorted((word, other), key=len)) for other in known)


def _same_stem(short: str, long: str) -> bool:
    stem = short.removesuffix("e")
    return len(short) > 3 and long.startswith(stem) and long[len(stem):] in _ENDINGS
