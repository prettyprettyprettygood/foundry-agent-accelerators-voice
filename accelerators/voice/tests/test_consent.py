"""A caller agrees with their own words, after hearing everything, or not at all."""

import threading

import pytest

from core.consent import EARLY, MOVED_ON, NOT_READ, Agreement, Witness
from core.replies import NO, UNCLEAR, YES

READ_BACK = "I'll cancel order S O, 4 8 2 1 5, the Trail 3 helmet, and refund $89 to your Visa. Should I go ahead?"
TERMS = READ_BACK.removesuffix(" Should I go ahead?")


class Ears:
    """A witness with a clock that the test moves. Everything takes a second."""

    def __init__(self, *, asked=True):
        self.time, self.playing = 100.0, None
        self.witness = Witness(clock=lambda: self.time)
        if asked:
            self.ask()

    def listen(self, seconds):
        """Time goes by, and the page plays what the assistant said last."""
        self.time += seconds
        if self.playing:
            self.playing.heard = min(self.playing.heard + seconds, self.playing.seconds)

    def ask(self):
        self.time += 1
        self.witness.ask("P1", READ_BACK, "Casey Jensen")

    def assistant(self, text, *, seconds=0.0, finished=True, line=""):
        self.time += 1
        turn = self.playing = self.witness.assistant_starts(line=line)
        turn.seconds = seconds
        self.witness.settle(turn, text, finished=finished)

    def caller(self, text, *, after=1.0):
        self.listen(after)
        self.witness.settle(self.witness.caller_starts(), text)

    def agreement(self, timeout=0.0):
        return self.witness.agreement("P1", timeout)

    def verdict(self, timeout=0.0):
        return self.agreement(timeout).verdict


def test_yes_counts_after_the_whole_read_back():
    ears = Ears()
    ears.assistant(READ_BACK, seconds=8)
    ears.caller("Yes, please.", after=9)
    assert ears.agreement() == Agreement(YES, READ_BACK, "Yes, please.")


def test_yes_from_before_the_request_does_not_count():
    ears = Ears(asked=False)
    ears.assistant(READ_BACK)
    ears.caller("Yes.")
    ears.ask()
    assert ears.verdict() == NOT_READ


def test_a_request_nobody_told_us_about_has_no_yes():
    ears = Ears(asked=False)
    ears.assistant(READ_BACK)
    ears.caller("Yes.")
    assert ears.agreement() == Agreement(NOT_READ)


def test_okay_halfway_through_does_not_agree_to_the_rest():
    ears = Ears()
    ears.assistant(READ_BACK, seconds=8)
    ears.caller("Okay.", after=3)
    assert ears.verdict() == EARLY


def test_answering_over_the_last_words_is_fine():
    ears = Ears()
    ears.assistant(READ_BACK, seconds=8)
    ears.caller("Yes.", after=7)
    assert ears.verdict() == YES


def test_an_interrupted_read_back_was_not_heard():
    ears = Ears()
    ears.assistant(READ_BACK, seconds=8, finished=False)
    ears.caller("Yes.")
    assert ears.verdict() == EARLY


def test_what_was_said_instead_of_the_read_back_is_kept():
    """Otherwise nobody could tell why callers have to hear it again."""
    ears = Ears(asked=False)
    ears.assistant("How can I help?")
    ears.ask()
    ears.caller("Yes.")
    assert ears.agreement() == Agreement(NOT_READ, None, "Yes.")
    ears.assistant("I'll cancel the helmet for you, okay?")
    assert ears.agreement().verdict == NOT_READ
    ears.caller("Yes, please.")
    ears.assistant("One moment, please.")
    assert ears.agreement() == Agreement(NOT_READ, "I'll cancel the helmet for you, okay?", "Yes, please.")


def test_the_last_answer_wins():
    ears = Ears()
    ears.assistant(READ_BACK)
    ears.caller("Yes.")
    ears.caller("No, wait, stop.")
    assert ears.verdict() == NO


@pytest.mark.parametrize("in_between, verdict", [
    # the same question again
    ([("Hmm.", "Should I go ahead?")], YES),
    ([("What?", READ_BACK)], YES),
    ([("Which card is that?", f"The Visa ending in 4242. {READ_BACK}")], YES),
    ([("No, wait.", f"Of course. {READ_BACK}")], YES),
    # just a word in between
    ([("Hmm.", "Take your time.")], UNCLEAR),
    ([("Hmm.", "Take your time."), ("Okay.", "So, should I go ahead?")], YES),
    # something else, and then the yes might be about that
    ([("Which card is that?", "The Visa ending in 4242. Should I go ahead?")], MOVED_ON),
    ([("Which card is that?", "The Visa ending in 4242.")], MOVED_ON),
    ([("Hmm.", "Would you like me to check your other order?")], MOVED_ON),
    ([("Hmm.", "I can connect you with an associate. Should I go ahead?")], MOVED_ON),
    ([("Hmm.", "Alright, I'll leave everything as it is. Should I go ahead?")], MOVED_ON),
    ([("Hmm.", "Would you like me to repeat that?")], MOVED_ON),
    ([("Hmm.", "Would you like to hear about your jacket?"), ("Yes.", "It arrives on Friday.")], MOVED_ON),
    ([("Hmm.", "Would you like to hear about your jacket?"), ("No.", "Should I go ahead?")], MOVED_ON),
    ([("No, leave it.", "Okay. Should I go ahead with anything else?")], MOVED_ON),
    ([("No, leave it.", "Okay, I won't.")], MOVED_ON),
    ([("No, leave it.", "Should I go ahead?")], MOVED_ON),
    ([("Yes, but keep the socks.", "Should I go ahead?")], MOVED_ON),
    # the read-back, but not all of it, or not only that
    ([("No, wait.", TERMS.replace("$89", "$98"))], MOVED_ON),
    ([("No, wait.", TERMS.replace("I'll cancel", "I won't cancel"))], MOVED_ON),
    ([("No, wait.", f"{TERMS} And I'll order the blue one. Okay?")], MOVED_ON),
])
def test_a_yes_answers_the_last_question(in_between, verdict):
    ears = Ears()
    ears.assistant(READ_BACK)
    for caller, assistant in in_between:
        ears.caller(caller)
        ears.assistant(assistant)
    ears.caller("Yes, please.")
    assert ears.verdict() == verdict


@pytest.mark.parametrize("then", [
    [],
    [("caller", "Thanks.")],
    [("assistant", "One moment."), ("caller", "Thanks, that's all. Bye.")],
    [("assistant", "No problem, nothing has changed. Is there anything else?"), ("caller", "No, that's all. Bye.")]])
def test_a_no_stands_whatever_is_said_after_it(then):
    ears = Ears()
    ears.assistant(READ_BACK)
    ears.caller("No, I'll keep it.")
    for side, text in then:
        getattr(ears, side)(text)
    assert ears.witness.refusal("P1") == Agreement(NO, READ_BACK, "No, I'll keep it.")


def test_a_no_does_not_have_to_wait_for_the_end_of_the_read_back():
    ears = Ears()
    ears.assistant(READ_BACK, seconds=8)
    ears.caller("No, not that one.", after=3)
    assert ears.witness.refusal("P1").caller_said == "No, not that one."


@pytest.mark.parametrize("said", [
    [("assistant", READ_BACK), ("assistant", "Is there anything else?"), ("caller", "No, that's all.")],
    [("assistant", READ_BACK), ("caller", "How long does that take?")],
    [("assistant", READ_BACK), ("caller", "No, wait."), ("assistant", READ_BACK)],
    [("assistant", "Did you mean the kayak?"), ("caller", "No.")]],
    ids=["no to something else", "a question", "asked again since", "before it was read"])
def test_what_is_not_a_no_to_this_request(said):
    ears = Ears()
    for side, text in said:
        getattr(ears, side)(text)
    assert ears.witness.refusal("P1") is None


@pytest.mark.parametrize("said", ["Thank you.", "Okay."])
def test_an_answer_to_a_filler_does_not_undo_the_yes(said):
    ears = Ears()
    ears.assistant(READ_BACK)
    ears.caller("Yes, please.")
    ears.assistant("One moment, please.")
    ears.caller(said)
    assert ears.agreement() == Agreement(YES, READ_BACK, "Yes, please.")


def test_thanks_alone_agrees_to_nothing():
    ears = Ears()
    ears.assistant(READ_BACK)
    ears.caller("Thank you.")
    assert ears.verdict() == UNCLEAR


def test_repeating_the_change_after_a_yes_does_not_undo_it():
    ears = Ears()
    ears.assistant(READ_BACK, seconds=8)
    ears.caller("Yes, please.", after=9)
    ears.assistant(f"Sure. {READ_BACK}", seconds=8)
    assert ears.verdict() == YES


def test_reading_it_again_does_not_turn_an_earlier_answer_into_a_yes():
    ears = Ears()
    ears.assistant(READ_BACK, seconds=8)
    ears.caller("Hmm, which one is that?", after=9)
    ears.assistant(READ_BACK, seconds=8)
    assert ears.verdict() == UNCLEAR
    ears.caller("Okay.", after=3)
    assert ears.verdict() == EARLY


def test_noise_is_ignored():
    ears = Ears()
    ears.assistant(READ_BACK)
    ears.caller("Yes.")
    ears.witness.discard(ears.witness.caller_starts())
    assert ears.verdict() == YES


# ---- transcripts that come late, or never ----------------------------------------------------------------------------

def test_a_late_transcript_is_worth_waiting_for():
    ears = Ears()
    ears.assistant(READ_BACK)
    turn = ears.witness.caller_starts()
    assert ears.verdict() == UNCLEAR
    threading.Timer(0.05, ears.witness.settle, (turn, "Yes, go ahead.")).start()
    assert ears.verdict(timeout=2) == YES


def test_a_no_whose_transcript_is_late_stops_the_change():
    ears = Ears()
    ears.assistant(READ_BACK)
    ears.caller("Yes.")
    ears.time += 1
    turn = ears.witness.caller_starts()
    threading.Timer(0.05, ears.witness.settle, (turn, "No, wait. Stop.")).start()
    assert ears.agreement(timeout=2) == Agreement(NO, READ_BACK, "No, wait. Stop.")


@pytest.mark.parametrize("settled", [True, False])
def test_a_yes_does_not_count_after_something_nobody_could_make_out(settled):
    """It may have been a no, so they're asked again."""
    ears = Ears()
    ears.assistant(READ_BACK)
    ears.caller("Yes.")
    ears.time += 1
    turn = ears.witness.caller_starts()
    if settled:
        ears.witness.settle(turn, None)
    assert ears.agreement() == Agreement(UNCLEAR, READ_BACK, None)
    ears.witness.settle(turn, None)
    ears.assistant("Just to be sure, should I go ahead?")
    ears.caller("Yes.")
    assert ears.verdict() == YES


def test_waiting_ends_as_soon_as_it_cannot_change_anything():
    ears = Ears()
    ears.witness.caller_starts()  # still open, and from before the read-back
    ears.assistant(READ_BACK)
    ears.caller("Yes.")
    ears.time += 1
    ears.witness.assistant_starts()  # "One moment", still being said
    assert ears.verdict(timeout=60) == YES


def test_the_relay_never_waits_for_a_tool_that_waits():
    ears = Ears()
    ears.assistant(READ_BACK)
    turn, verdicts = ears.witness.caller_starts(), []
    tool = threading.Thread(target=lambda: verdicts.append(ears.verdict(timeout=5)))
    tool.start()
    ears.time += 1
    for _ in range(50):
        ears.witness.assistant_starts()
    ears.witness.settle(turn, "Yes.")
    tool.join(1)
    assert verdicts == [YES]


# ---- what was heard --------------------------------------------------------------------------------------------------

def test_a_cough_that_stops_the_audio_means_reading_it_again():
    ears = Ears()
    ears.assistant(READ_BACK, seconds=8)
    ears.listen(3)
    ears.witness.discard(ears.witness.caller_starts())
    ears.caller("Yes.", after=6)
    assert ears.verdict() == EARLY


def test_what_the_page_has_not_played_was_not_heard_however_long_ago_it_was_said():
    ears = Ears()
    ears.assistant(READ_BACK, seconds=8)
    ears.listen(3)
    ears.time += 60
    ears.caller("Yes.")
    assert ears.verdict() == EARLY


@pytest.mark.parametrize(("seen", "verdict"), [("a1", EARLY), ("a2", YES), ("a3", YES), (None, EARLY), ("", EARLY),
                                               (["a2"], EARLY)])
def test_a_typed_yes_counts_once_the_page_has_shown_the_whole_question(seen, verdict):
    """However long ago we sent it: the text can be stuck on the way, and only the page knows."""
    ears = Ears()
    for line, text in (("a1", "One moment."), ("a2", READ_BACK), ("a3", "Should I go ahead?")):
        ears.assistant(text, seconds=8, line=line)
    ears.time += 60
    ears.witness.caller_typed("Yes.", seen)
    assert ears.verdict() == verdict


def test_a_typed_yes_does_not_count_while_the_question_is_still_being_written():
    ears = Ears()
    turn = ears.witness.assistant_starts(line="a1")
    ears.witness.caller_typed("Yes.", "a1")
    ears.witness.settle(turn, READ_BACK)
    assert ears.verdict() == EARLY
