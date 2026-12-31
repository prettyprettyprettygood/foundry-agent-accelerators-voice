"""A yes is a yes only when there's nothing else in it."""

import pytest

from core.replies import MORE, NO, POLITE, UNCLEAR, YES, asks_again, classify, says_goodbye

READ_BACK = "I'll cancel order S O, 4 8 2 1 5, the Trail 3 helmet, and refund $89 to your Visa. Should I go ahead?"
FEE = "I'll take the $29 late fee off your account. Should I go ahead?"
VISIT = "I'll book the inspection of your silver hatchback for Thursday, June 18, at our Eastgate center. Ready?"


@pytest.mark.parametrize("reply", [
    "Yes.", "Yes, please.", "Yeah, go ahead.", "Yes, go right ahead.", "Sure, that's fine.", "Okay.", "Okay then.",
    "Yep, do it.", "That's right.", "Uh-huh.", "Correct.", "Absolutely, thank you.", "Sounds good to me.", "yes pls",
    "Yes, no problem.", "Yes, I don\u2019t mind.", "Oh yes, thanks so much.", "Let's do that.", "Yes, it is.",
    "Yes, that's what I want.", "Yes, I'm sure.", "Yes, that'll be fine.", "That would be great.", "I do.",
    "All right.", "Alright.", "Fine.", "Hmm, yes.", "Um, yes please.", "Well, yes.", "Please do so.",
    "That's okay with me.", "It's fine with me.", "I'm okay with that.",
    # they repeat what they were asked
    "Yes, cancel it.", "Please cancel it.", "Cancel it, please.", "Cancel the order, please.", "Yes, cancel my order.",
    "Yes, cancel the whole order.", "Yes, the cancellation, please.", "Yes, cancelling it is fine.",
    "Yes, $89 is fine.", "Yes, forty-eight two fifteen.", "Yes, refund it to my Visa.",
])
def test_a_clear_yes(reply):
    assert classify(reply, READ_BACK) == YES


@pytest.mark.parametrize("reply", ["Yes, the 18th of June.", "Yes, June eighteenth works.", "Yes, book it."])
def test_a_yes_to_the_day_in_other_words(reply):
    assert classify(reply, VISIT) == YES


@pytest.mark.parametrize("reply", [
    "No.", "No, thanks.", "Nope.", "Don't do that.", "Don't do it.", "Please don't.", "Stop.", "Never mind.",
    "Not now.", "No, that's the wrong one.", "No, don't go ahead.", "No, can you keep it?", "Don't cancel it.",
    "No, that's okay.", "No, cancel the other one.",
])
def test_a_clear_no(reply):
    assert classify(reply, READ_BACK) == NO


@pytest.mark.parametrize("reply", [
    "", "Hmm.", "Um", "Maybe.", "I guess.", "I suppose so.", "Not sure.", "I don't know.", "Yes. No, sorry.", "Yes?",
    "Yes and", "ok so", "Okay, wait.", "Hold on.", "One moment, please.", "Okay, one second.",
    "Okay, let me think about it.", "I want to be sure.",
])
def test_they_hesitate(reply):
    assert classify(reply, READ_BACK) == UNCLEAR


@pytest.mark.parametrize("reply", ["Thank you.", "Thanks so much.", "Great.", "That's okay.", "I'm okay."])
def test_being_polite_is_not_an_answer(reply):
    assert classify(reply, READ_BACK) == POLITE


@pytest.mark.parametrize("reply", [
    # they agree with something, but not with this
    "Yes, but keep the socks.", "Yes, actually make it the other order.", "Yes, just the jacket.", "Yes, keep it.",
    "Yes, order 48216.", "Yes, to my Mastercard.", "Yeah, I'd rather keep it.", "Yes, if it's free.",
    "Yes, all of them.", "Correct, but later.", "Yes, cancel it tomorrow.", "Yes, cancel everything.", "Yes, double.",
    "Yes, the socks too.",
    # these use words from the read-back, and mean the opposite
    "Yes, order the helmet.", "Order it, please.", "Yes, order it.",
    # they're asking
    "Sure, how long does it take?", "Okay, what about the jacket?", "Is that the right one?", "What's the refund?",
    "Can you go ahead and explain that?", "are you sure", "ok is it free", "Don't I get a refund?", "What?", "Sorry?",
    # they answer something else, or in another language
    "Yes, I heard you.", "Yeah, my husband ordered that.", "S\u00ed, claro.",
])
def test_there_is_more_in_it_than_a_yes(reply):
    assert classify(reply, READ_BACK) == MORE


def test_a_longer_word_is_another_word():
    """The late fee is waived now, not later."""
    assert classify("Yes, the late fee.", FEE) == YES
    assert classify("Yes, later.", FEE) == MORE


@pytest.mark.parametrize("said", [
    "Bye.", "Thank you, bye bye.", "No, that's all. Thanks. Bye.", "Okay, thanks.", "Okay.", "No, thank you.",
    "You too!", "That was it, thanks.", "I\u2019m good, thanks.", "Great, thanks for all your help. Have a nice day!",
    "Cheers, mate.", "Nope, that's everything I needed.", "Perfect, much appreciated.", "All sorted, ta.",
    "Alright, take care now.", "Hey, thanks!", "Very well.", "Okay then.", "Bye now.", "Mm-hmm, thanks.", "So long!",
    "Oh, thank you so much.", "Well, thanks. Bye!", "Sure.", "Thank you very much, sir.",
])
def test_only_a_goodbye(said):
    assert says_goodbye(said)


@pytest.mark.parametrize("said", [
    "", "Yes.", "No.", "Hello?", "Hold on.", "That's it?", "Bye, but my battery is smoking.", "Thanks for nothing.",
    "Thanks, can you also check my order", "That's all wrong.", "No, that's not all.", "Sorry, what did you say?",
    "Okay, get me a person.", "You're not very helpful.", "Good, and the other one?", "Adi\u00f3s.", "482915",
    # they've only just begun
    "Oh, and\u2026", "Okay, and\u2026", "Thanks, that's\u2026", "Okay, um\u2026", "Great, thanks for\u2026",
    "Well\u2026", "Thanks. Oh!", "Bye. Hey!", "Oh no.", "No, no, no!", "Oh, really.", "Uh, yeah.",
])
def test_somebody_has_to_react_to_this(said):
    assert not says_goodbye(said)


@pytest.mark.parametrize("said, again", [
    ("Sorry, what did you say?", True), ("Pardon?", True), ("What?", True), ("Wait, what?", True), ("Huh?", True),
    ("I\u2019m sorry, I didn\u2019t quite catch that.", True), ("Could you say that again, please?", True),
    ("Oh, what was that? I missed the last part.", True), ("Please repeat that.", True),
    ("", False), ("What did you say my reference number was?", False), ("Can you repeat the number?", False),
    ("What? No, I still need my refund.", False), ("Sorry, one more thing.", False), ("No, sorry.", False),
    ("Hmm.", False), ("Hello?", False),
])
def test_they_did_not_catch_it(said, again):
    assert asks_again(said) == again
