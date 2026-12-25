"""A caller agrees with their own words, after hearing everything, or not at all."""

import threading

import pytest

from core.consent import EARLY, NO, NOT_READ, UNCLEAR, YES, Witness, classify, covers

READ_BACK = "I'll cancel order S O, 4 8 2 1 5, the Trail 3 helmet, and refund $89 to your Visa. Should I go ahead?"


@pytest.mark.parametrize("reply", [
    "Yes.", "Yes, please.", "Yeah, go ahead.", "Sure, that's fine.", "Okay.", "Yep, do it.", "That's right.", "Uh-huh.",
    "Correct.", "Absolutely, thank you.", "Yes, cancel it.", "Sounds good to me.", "Yes, no problem.",
    "Yes, I don\u2019t mind.",
])
def test_a_clear_yes(reply):
    assert classify(reply) == YES


@pytest.mark.parametrize("reply", ["No.", "No, thanks.", "Nope.", "Don't do that.", "Stop.", "Never mind.", "Not now.",
                                   "No, that's the wrong one."])
def test_a_clear_no(reply):
    assert classify(reply) == NO


@pytest.mark.parametrize("reply", [
    "", "Hmm.", "Yes, but keep the socks.", "Okay, wait.", "Yes, if it's free.", "Sure, how long does it take?",
    "Is that the right one?", "Yes. No, sorry.", "Okay, what about the jacket?", "Maybe.", "I guess.", "Not sure.",
    "Can you go ahead and explain that?", "Yes, actually make it the other order.", "Sí, claro.", "What's the refund?",
])
def test_anything_else_is_asked_again(reply):
    assert classify(reply) == UNCLEAR


def test_a_read_back_must_carry_its_substance():
    assert covers(READ_BACK, "Okay. I'll cancel order SO 48215, the Trail 3 helmet, and refund $89 to your Visa. OK?")
    assert not covers(READ_BACK, "Should I go ahead and cancel that for you?")


INSPECTION = "I'll book the inspection of your silver hatchback for Thursday, June 18, at our Eastgate center. Ready?"
WHEELS = "I'll set up a return for the wheels. $1,249.50 goes back to your Visa once we have them. Should I go ahead?"


@pytest.mark.parametrize("terms, said", [
    (READ_BACK, "I'll cancel order S O, four eight two one five, the Trail three helmet, and refund eighty-nine "
                "dollars to your Visa. Is that okay with you?"),
    (INSPECTION, "Great. So I'll book the inspection of your silver hatchback for Thursday, June eighteenth, at our "
                 "Eastgate center."),
    (WHEELS, "I'll set up a return for the wheels. One thousand two hundred forty-nine dollars and fifty cents goes "
             "back to your Visa once we have them."),
])
def test_it_can_be_read_in_the_assistants_own_way(terms, said):
    assert covers(terms, said)


@pytest.mark.parametrize("terms, right, wrong", [
    (READ_BACK, "4 8 2 1 5", "4 8 2 1 6"), (READ_BACK, "$89", "$98"), (READ_BACK, "Trail 3", "Trail 2"),
    (READ_BACK, ", and refund $89 to your Visa", ""),
    (INSPECTION, "Thursday", "Friday"), (INSPECTION, "June 18", "June 19"),
    (INSPECTION, "for Thursday, June 18, ", ""), (INSPECTION, "at our Eastgate center", ""),
    (WHEELS, "$1,249.50", "$1,249.15"), (WHEELS, "I'll set up a return for the wheels. ", ""),
    (WHEELS, "$1,249.50 goes back to your Visa once we have them. ", ""),
])
def test_a_term_that_is_wrong_or_missing_was_not_read(terms, right, wrong):
    assert covers(terms, terms) and right in terms
    assert not covers(terms, terms.replace(right, wrong))


class Ears:
    """A witness with a clock that the test moves."""

    def __init__(self):
        self.time = 100.0
        self.witness = Witness(clock=lambda: self.time)

    def assistant(self, text, *, seconds=0.0, finished=True):
        turn = self.witness.assistant_starts()
        turn.seconds = seconds
        self.witness.settle(turn, text, finished=finished)

    def caller(self, text):
        self.witness.settle(self.witness.caller_starts(), text)

    def verdict(self, timeout=0.0):
        return self.witness.agreement("P1", READ_BACK, timeout).verdict


def test_yes_counts_after_the_whole_read_back():
    ears = Ears()
    ears.witness.ask("P1")
    ears.assistant(READ_BACK, seconds=8)
    ears.time += 9
    ears.caller("Yes, please.")
    assert ears.verdict() == YES


def test_yes_from_before_the_request_does_not_count():
    ears = Ears()
    ears.assistant(READ_BACK)
    ears.caller("Yes.")
    ears.time += 1
    ears.witness.ask("P1")
    assert ears.verdict() == NOT_READ


def test_okay_halfway_through_does_not_agree_to_the_rest():
    ears = Ears()
    ears.witness.ask("P1")
    ears.assistant(READ_BACK, seconds=8)
    ears.time += 3
    ears.caller("Okay.")
    assert ears.verdict() == EARLY


def test_answering_over_the_last_words_is_fine():
    ears = Ears()
    ears.witness.ask("P1")
    ears.assistant(READ_BACK, seconds=8)
    ears.time += 7
    ears.caller("Yes.")
    assert ears.verdict() == YES


def test_an_interrupted_read_back_was_not_heard():
    ears = Ears()
    ears.witness.ask("P1")
    ears.assistant(READ_BACK, seconds=8, finished=False)
    ears.caller("Yes.")
    assert ears.verdict() == NOT_READ


def test_the_last_answer_wins():
    ears = Ears()
    ears.witness.ask("P1")
    ears.assistant(READ_BACK)
    ears.caller("Yes.")
    ears.caller("No, wait, stop.")
    assert ears.verdict() == NO


def test_repeating_the_change_after_a_yes_does_not_undo_it():
    ears = Ears()
    ears.witness.ask("P1")
    ears.assistant(READ_BACK, seconds=8)
    ears.time += 9
    ears.caller("Yes, please.")
    ears.time += 1
    ears.assistant(f"Sure. {READ_BACK}", seconds=8)
    assert ears.verdict() == YES


def test_reading_it_again_does_not_turn_an_earlier_answer_into_a_yes():
    ears = Ears()
    ears.witness.ask("P1")
    ears.assistant(READ_BACK, seconds=8)
    ears.time += 9
    ears.caller("Hmm, which one is that?")
    ears.time += 1
    ears.assistant(READ_BACK, seconds=8)
    assert ears.verdict() == UNCLEAR
    ears.time += 3
    ears.caller("Okay.")
    assert ears.verdict() == EARLY


def test_noise_is_ignored():
    ears = Ears()
    ears.witness.ask("P1")
    ears.assistant(READ_BACK)
    ears.caller("Yes.")
    ears.witness.discard(ears.witness.caller_starts())
    assert ears.verdict() == YES


def test_a_late_transcript_is_worth_waiting_for():
    ears = Ears()
    ears.witness.ask("P1")
    ears.assistant(READ_BACK)
    turn = ears.witness.caller_starts()
    assert ears.verdict() == UNCLEAR
    threading.Timer(0.05, ears.witness.settle, (turn, "Yes, go ahead.")).start()
    assert ears.verdict(timeout=2) == YES


def test_a_cough_that_stops_the_audio_means_reading_it_again():
    ears = Ears()
    ears.witness.ask("P1")
    ears.assistant(READ_BACK, seconds=8)
    ears.time += 3
    ears.witness.discard(ears.witness.caller_starts())
    ears.time += 6
    ears.caller("Yes.")
    assert ears.verdict() == EARLY


def test_audio_that_has_not_started_playing_was_not_heard():
    ears = Ears()
    ears.witness.ask("P1")
    turn = ears.witness.assistant_starts(at=ears.time + 4)
    turn.seconds = 8
    ears.witness.settle(turn, READ_BACK)
    ears.time += 9
    ears.caller("Yes.")
    assert ears.verdict() == EARLY


def test_a_typed_yes_counts_as_soon_as_the_text_is_complete():
    ears = Ears()
    ears.witness.ask("P1")
    turn = ears.witness.assistant_starts()
    turn.seconds = 8
    ears.time += 1
    ears.witness.caller_typed("yes")
    ears.time += 1
    ears.witness.settle(turn, READ_BACK)
    assert ears.verdict() == EARLY
    ears.witness.caller_typed("yes")
    assert ears.verdict() == YES
