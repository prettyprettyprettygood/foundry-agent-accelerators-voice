"""A caller agrees with their own words, after hearing everything, or not at all."""

import threading

import pytest

from core.consent import EARLY, MOVED_ON, NOT_READ, Agreement, Witness, covers
from core.replies import NO, UNCLEAR, YES

READ_BACK = "I'll cancel order S O, 4 8 2 1 5, the Trail 3 helmet, and refund $89 to your Visa. Should I go ahead?"


def test_a_read_back_must_carry_its_substance():
    assert covers(READ_BACK, "Okay. I'll cancel order SO 48215, the Trail 3 helmet, and refund $89 to your Visa. OK?")
    assert not covers(READ_BACK, "Should I go ahead and cancel that for you?")


INSPECTION = "I'll book the inspection of your silver hatchback for Thursday, June 18, at our Eastgate center. Ready?"
WHEELS = "I'll set up a return for the wheels. $1,249.50 goes back to your Visa once we have them. Should I go ahead?"
CLAIM = "I'll open a claim for hail damage to your red car. Nobody was hurt, and you pay $1,000. Should I go ahead?"
CARD = "I'll close your travel card for good. New purchases will be declined. Should I go ahead?"
VISIT = "I'll move your visit from Tuesday to Thursday. After that, it can't be moved again. Should I go ahead?"


@pytest.mark.parametrize("terms, said", [
    (READ_BACK, "I'll cancel order S O, four eight two one five, the Trail three helmet, and refund eighty-nine "
                "dollars to your Visa. Is that okay with you?"),
    (INSPECTION, "Great. So I'll book the inspection of your silver hatchback for Thursday, June eighteenth, at our "
                 "Eastgate center."),
    (WHEELS, "I'll set up a return for the wheels. One thousand two hundred forty-nine dollars and fifty cents goes "
             "back to your Visa once we have them."),
    (READ_BACK, "Sure, Casey. I will cancel order number SO-48215, that's the Trail 3 helmet, and refund $89.00 to "
                "your Visa. It's a pity! Is that right?"),
    (READ_BACK, "I'll cancel order SO forty-eight two fifteen, the Trail three helmet, and refund $89 to your Visa."),
    (CLAIM, "I\u2019ll open the claim for hail damage on your red car. Nobody\u2019s been hurt, and you\u2019ll pay "
            "a thousand dollars."),
    (VISIT, "I'll move your visit from Tuesday to Thursday, and after that it cannot be moved again. OK?"),
])
def test_it_can_be_read_in_the_assistants_own_way(terms, said):
    assert covers(terms, said)


@pytest.mark.parametrize("terms, right, wrong", [
    (READ_BACK, "4 8 2 1 5", "4 8 2 1 6"), (READ_BACK, "$89", "$98"), (READ_BACK, "Trail 3", "Trail 2"),
    (READ_BACK, ", and refund $89 to your Visa", ""),
    (INSPECTION, "Thursday", "Friday"), (INSPECTION, "June 18", "June 19"),
    (INSPECTION, "for Thursday, June 18, ", ""), (INSPECTION, "at our Eastgate center", ""),
    (WHEELS, "$1,249.50", "$1,249.15"), (WHEELS, "I'll set up a return for the wheels. ", ""),
    (WHEELS, "$1,249.50 goes back to your Visa once we have them. ", ""), (WHEELS, "once we have them", "today"),
    (CLAIM, "$1,000", "$10.00"), (CLAIM, "$1,000", "1,000 euros"), (CLAIM, "red", "blue"), (CLAIM, "hail", "glass"),
    (CLAIM, "Nobody", "Someone"),
    (CARD, "travel card", "platinum card"), (CARD, "travel card", "platinum travel card"), (CARD, "close", "lock"),
    (CARD, " for good", ""), (CARD, "New purchases will be declined. ", ""),
    (VISIT, "Tuesday to Thursday", "Thursday to Tuesday"), (VISIT, "can't", "can"),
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


def test_what_was_said_instead_of_the_read_back_is_kept():
    """Otherwise nobody could tell why callers have to hear it again."""
    ears = Ears()
    ears.assistant("How can I help?")
    ears.time += 1
    ears.witness.ask("P1")
    ears.caller("Yes.")
    assert ears.witness.agreement("P1", READ_BACK, 0) == Agreement(NOT_READ)
    ears.time += 1
    ears.assistant("I'll cancel the helmet for you, okay?")
    ears.time += 1
    ears.caller("Yes.")
    ears.time += 1
    ears.assistant("One moment, please.")
    assert ears.witness.agreement("P1", READ_BACK, 0) == Agreement(NOT_READ, "I'll cancel the helmet for you, okay?")


def test_the_last_answer_wins():
    ears = Ears()
    ears.witness.ask("P1")
    ears.assistant(READ_BACK)
    ears.caller("Yes.")
    ears.caller("No, wait, stop.")
    assert ears.verdict() == NO


@pytest.mark.parametrize("in_between, verdict", [
    ([("Which card is that?", "The Visa ending in 4242. Should I go ahead?")], YES),
    ([("Which card is that?", "The Visa ending in 4242.")], UNCLEAR),
    ([("Hmm.", "Would you like me to check your other order?")], MOVED_ON),
    ([("Hmm.", "Would you like to hear about your jacket?"), ("Yes.", "It arrives on Friday.")], MOVED_ON),
    ([("No, leave it.", "Okay. Should I go ahead with anything else?")], MOVED_ON),
    ([("No, leave it.", "Okay, I won't.")], MOVED_ON),
])
def test_a_yes_answers_the_last_question(in_between, verdict):
    ears = Ears()
    ears.witness.ask("P1")
    ears.assistant(READ_BACK)
    for caller, assistant in in_between:
        ears.time += 1
        ears.caller(caller)
        ears.time += 1
        ears.assistant(assistant)
    ears.time += 1
    ears.caller("Yes, please.")
    assert ears.verdict() == verdict


def test_a_yes_halfway_through_the_answer_in_between_is_too_early():
    ears = Ears()
    ears.witness.ask("P1")
    ears.assistant(READ_BACK)
    ears.time += 1
    ears.caller("How long does that take?")
    ears.time += 1
    ears.assistant("The refund takes three to five days. Should I go ahead?", seconds=6)
    ears.time += 2
    ears.caller("Okay.")
    assert ears.verdict() == UNCLEAR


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
