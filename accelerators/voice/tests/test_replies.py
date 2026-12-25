"""A yes is a yes only when there's nothing else in it."""

import pytest

from core.replies import NO, UNCLEAR, YES, asks_to_go_ahead, classify

READ_BACK = "I'll cancel order S O, 4 8 2 1 5, the Trail 3 helmet, and refund $89 to your Visa. Should I go ahead?"


@pytest.mark.parametrize("reply", [
    "Yes.", "Yes, please.", "Yeah, go ahead.", "Sure, that's fine.", "Okay.", "Yep, do it.", "That's right.", "Uh-huh.",
    "Correct.", "Absolutely, thank you.", "Sounds good to me.", "Yes, no problem.", "Yes, I don\u2019t mind.",
    "Oh yes, thanks so much.", "Okay then.", "Let's do that.", "Yes, it is.", "Yes, that's what I want.", "yes pls",
    "Yes, cancel it.", "Yes, the cancellation, please.", "Yes, $89 is fine.", "Yes, forty-eight two fifteen.",
])
def test_a_clear_yes(reply):
    assert classify(reply, READ_BACK) == YES


@pytest.mark.parametrize("reply", [
    "No.", "No, thanks.", "Nope.", "Don't do that.", "Don't do it.", "Please don't.", "Stop.", "Never mind.",
    "Not now.", "No, that's the wrong one.", "No, don't go ahead.", "No, can you keep it?",
])
def test_a_clear_no(reply):
    assert classify(reply, READ_BACK) == NO


@pytest.mark.parametrize("reply", [
    "", "Hmm.", "Maybe.", "I guess.", "Not sure.", "Yes. No, sorry.", "S\u00ed, claro.",
    # they agree with something, but not with this
    "Yes, but keep the socks.", "Yes, actually make it the other order.", "Yes, just the jacket.", "Yes, keep it.",
    "Yes, order 48216.", "Yes, to my Mastercard.", "Yeah, I'd rather keep it.",
    # they need time
    "Okay, wait.", "Okay, let me think about it.", "Okay, one second.", "Yes, if it's free.", "Correct, but later.",
    "I want to be sure.", "Yes and", "ok so",
    # they're asking
    "Sure, how long does it take?", "Okay, what about the jacket?", "Is that the right one?", "What's the refund?",
    "Can you go ahead and explain that?", "are you sure", "ok is it free", "Don't I get a refund?",
    # they answer something else, or often mean "no, thanks"
    "Yes, I heard you.", "Yeah, my husband ordered that.", "That's okay.", "I'm okay.",
])
def test_anything_else_is_asked_again(reply):
    assert classify(reply, READ_BACK) == UNCLEAR


@pytest.mark.parametrize("question", [
    "Should I go ahead?", "Just to be sure, should I go ahead?", "Should I go ahead, Casey?", "Is that okay with you?",
    "Do you want me to cancel it?", "Would you like me to go ahead with the cancellation?", "Is that right?",
    "Does that work for you?", "Sorry, could you say that again?",
])
def test_the_same_question_in_other_words(question):
    assert asks_to_go_ahead(question, READ_BACK)


@pytest.mark.parametrize("question", [
    "Would you like me to check your other order?", "Is there anything else?", "Should I do that for the jacket too?",
    "Do you want me to cancel it or keep it?", "Would you like me to connect you?", "Can you hear me?",
    "Should I send the refund to another card?",
])
def test_another_question(question):
    assert not asks_to_go_ahead(question, READ_BACK)
