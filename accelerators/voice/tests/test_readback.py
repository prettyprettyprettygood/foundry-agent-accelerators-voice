"""What the assistant said has to be the read-back, with nothing around it that changes what a yes means."""

import pytest

from core.readback import ASKED, BEGUN, FILLER, OTHER, READ, heard_as

ORDER = "I'll cancel order S O, 4 8 2 1 5, the Trail 3 helmet, and refund $89 to your Visa. Should I go ahead?"
INSPECTION = "I'll book the inspection of your silver hatchback for Thursday, June 18, at our Eastgate center. Ready?"
WHEELS = "I'll set up a return for the wheels. $1,249.50 goes back to your Visa once we have them. Should I go ahead?"
CLAIM = "I'll open a claim for hail damage to your red car. Nobody was hurt, and you pay $1,000. Should I go ahead?"
CARD = "I'll close your travel card for good. New purchases will be declined. Should I go ahead?"
VISIT = "I'll move your visit from Tuesday to Thursday. After that, it can't be moved again. Should I go ahead?"
FEE = "I'll take the $29 late fee off your account. Should I go ahead?"
CHARGE = "I'll dispute the $46.20 charge from Blue Yonder, because you were charged twice. Should I go ahead?"
RENTAL = "I'll reserve a car for 3 days. Your policy pays up to $45 a day. Should I go ahead?"


def reads(read_back, said):
    return heard_as(said, read_back, "Casey Jensen") == READ


@pytest.mark.parametrize("read_back, said", [
    (ORDER, "I'll cancel order S O, four eight two one five, the Trail three helmet, and refund eighty-nine dollars to "
            "your Visa. Is that okay with you?"),
    (ORDER, "I'll cancel order SO forty-eight two fifteen, the Trail three helmet, and refund $89.00 to your Visa."),
    (ORDER, "It's a pity! Sure, Casey. I will cancel order number SO-48215, that's the Trail 3 helmet, and refund $89 "
            "to your Visa, okay?"),
    (INSPECTION, "Great. So I'll book the inspection of your silver hatchback for Thursday, June eighteenth, at our "
                 "Eastgate center. Does Thursday work for you?"),
    (INSPECTION, "I'll book the inspection of your silver hatchback for Thursday, the 18th of June, at our Eastgate "
                 "center. Shall we go ahead?"),
    (WHEELS, "I'll set up a return for the wheels. One thousand two hundred forty-nine dollars and fifty cents goes "
             "back to your Visa once we have them."),
    (CLAIM, "I\u2019ll open the claim for hail damage to your red car. Nobody was hurt, and you\u2019ll pay a thousand "
            "dollars. Is everything correct?"),
    (VISIT, "I'll move your visit from Tuesday to Thursday, and after that it cannot be moved again. OK?"),
    (FEE, "I'll take the twenty-nine dollar late fee off your account. Can you confirm?"),
    (FEE, "Okay Casey, just to confirm: I'm going to take the 29-dollar late fee off your account. Do you agree?"),
    (FEE, "Here's what I'll do. I'll take the $29 late fee off your account - is that what you want?"),
    (CHARGE, "I'll dispute the forty-six dollar and twenty cent charge from Blue Yonder, because you were charged "
             "twice. Please confirm."),
    (RENTAL, "I'll reserve a car for three days. Your policy pays up to forty-five dollars per day. Is that right?"),
])
def test_it_can_be_read_in_the_assistants_own_way(read_back, said):
    assert reads(read_back, said)


@pytest.mark.parametrize("read_back, right, wrong", [
    (ORDER, "4 8 2 1 5", "4 8 2 1 6"), (ORDER, "$89", "$98"), (ORDER, "Trail 3", "Trail 2"),
    (ORDER, ", and refund $89 to your Visa", ""),
    (INSPECTION, "Thursday", "Friday"), (INSPECTION, "June 18", "June 19"),
    (INSPECTION, "for Thursday, June 18, ", ""), (INSPECTION, "at our Eastgate center", ""),
    (WHEELS, "$1,249.50", "$1,249.15"), (WHEELS, "I'll set up a return for the wheels. ", ""),
    (WHEELS, "$1,249.50 goes back to your Visa once we have them. ", ""), (WHEELS, "once we have them", "today"),
    (CLAIM, "$1,000", "$10.00"), (CLAIM, "$1,000", "1,000 euros"), (CLAIM, "red", "blue"), (CLAIM, "hail", "glass"),
    (CLAIM, "Nobody", "Someone"), (CLAIM, "Nobody was", "Nobody was seriously"),
    (CARD, "travel card", "platinum card"), (CARD, "travel card", "platinum travel card"), (CARD, "close", "lock"),
    (CARD, " for good", ""), (CARD, "New purchases will be declined. ", ""),
    (VISIT, "Tuesday to Thursday", "Thursday to Tuesday"), (VISIT, "can't", "can"),
    # every word is there, and more
    (FEE, "I'll take", "I won't take"), (FEE, "I'll take", "If you pay today, I'll take"),
    (FEE, "I'll take", "Earlier you asked whether I'll take"),
    (FEE, "account.", "account, not today."), (FEE, "account.", "account if you pay today."),
    (FEE, "account.", "account. That costs you nothing extra this year."),
    (FEE, "Should I go ahead?", "Or should I leave it?"), (FEE, "Should I go ahead?", "Would you like a receipt?"),
    (FEE, "Should I go ahead?", "Should I go ahead? Your balance is $240."),
])
def test_a_change_to_it_is_not_the_read_back(read_back, right, wrong):
    assert reads(read_back, read_back) and right in read_back
    assert not reads(read_back, read_back.replace(right, wrong))


@pytest.mark.parametrize("said", [
    "Should I go ahead?", "Just to be sure, should I go ahead?", "Should I go ahead, Casey?", "Is that okay with you?",
    "Do you want me to cancel it?", "Would you like me to go ahead with the cancellation?", "Is that right?",
    "Does that work for you?", "Sorry, could you say that again?", "I didn't catch that. Should I go ahead?",
    "Sorry, was that a yes?",
])
def test_the_same_question_again(said):
    assert heard_as(said, ORDER, "Casey Jensen") == ASKED


@pytest.mark.parametrize("said", [
    "I can connect you with an associate. Should I go ahead?", "The Visa ending in 4242. Should I go ahead?",
    "Alright, I'll leave everything as it is. Should I go ahead?", "Would you like me to repeat that?",
    "Would you like me to check your other order?", "Would you like me to connect you?", "Is there anything else?",
    "Should I do that for the jacket too?", "Do you want me to cancel it or keep it?", "Should I order the helmet?",
    "Can you hear me?", "Are you still there?", "Should I send the refund to another card?", "Is that everything?",
])
def test_another_question(said):
    assert heard_as(said, ORDER, "Casey Jensen") == OTHER


@pytest.mark.parametrize("said, kind", [
    ("Sure, one moment.", FILLER), ("Great, I'll cancel that for you now.", FILLER), ("Take your time.", FILLER),
    ("Sure. I'll cancel order SO 48215, the", BEGUN), (ORDER.partition(", and")[0], BEGUN),
    ("Your jacket is on its way.", OTHER), ("", ""),
])
def test_everything_else_it_says(said, kind):
    assert heard_as(said, ORDER) == kind
