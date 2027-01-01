"""The list of phones that ring for callers. test_forwarding.py is about the calls to them."""

from __future__ import annotations

import pytest
from conftest import ALLAN, SAM

from core.dialer import ANSWERED
from core.errors import DeskError
from core.phone_numbers import MOST, PhoneNumbers
from core.phones import NO_ANSWER

OURS, ADELE, DIEGO = "+14255550199", "+14255550111", "+14255550122"


@pytest.fixture
def numbers(center) -> PhoneNumbers:
    calls = center.engine.calls
    return PhoneNumbers("retail-orders", center.store, calls, center.engine.pack.queues, own=("+1 (425) 555-0199", ""))


def names(entries: list[dict]) -> list[str]:
    return [entry["name"] for entry in entries]


@pytest.mark.parametrize(("written", "kept"), [
    ("+1 (425) 555-0111", ADELE), (" +1.425.555.0111 ", ADELE), ("+1\u2011425\u2013555\u00a00111", ADELE),
    ("+44 (0)20 7946 0000", "+442079460000"),
])
def test_a_number_can_be_written_as_people_write_it(numbers, written, kept):
    numbers.add(ALLAN, "  Adele   Vance ", written, [])
    [entry] = numbers.all()
    assert (entry["name"], entry["number"]) == ("Adele Vance", kept)


@pytest.mark.parametrize(("name", "number", "queues", "says"), [
    (" ", ADELE, [], "Say whose phone it is"),
    *(("Adele", number, [], "plus and the country code") for number in (
        "425 555 0111", "911", "+911", "+0 425 555 0111", "+1 425 555 0111 ext. 2", "+1 800 FLOWERS", "")),
    ("Adele", "+1 425 555 0199", [], "the call center's own number"),
    ("Adele", ADELE, ["returns", "nowhere"], "no queue called nowhere"),
])
def test_what_cannot_ring_is_not_kept(numbers, name, number, queues, says):
    with pytest.raises(DeskError, match=says) as refused:
        numbers.add(ALLAN, name, number, queues)
    assert refused.value.status == 422 and numbers.all() == []


def test_they_ring_in_the_order_of_the_list_for_their_queues(numbers):
    numbers.add(ALLAN, "Adele", ADELE, ["returns"])
    numbers.add(ALLAN, "Diego", DIEGO, [])
    numbers.add(ALLAN, "Megan", "+14255550133", ["returns", "care", "care"])
    megan = numbers.all()[-1]["id"]
    assert names(numbers.ready("returns")) == ["Adele", "Diego", "Megan"]
    assert names(numbers.ready("orders")) == ["Diego"]
    for order in (["Adele", "Megan", "Diego"], ["Megan", "Adele", "Diego"], ["Megan", "Adele", "Diego"]):
        numbers.move_up(ALLAN, megan)
        assert names(numbers.all()) == order
    numbers.switch(SAM, megan, False)
    assert names(numbers.ready("care")) == ["Diego"] and len(numbers.all()) == 3


def test_a_number_is_in_the_list_once_and_the_list_has_an_end(numbers):
    numbers.add(ALLAN, "Adele", ADELE, [])
    numbers.add(ALLAN, "Diego", DIEGO, [])
    diego = numbers.all()[1]
    with pytest.raises(DeskError, match="in the list already, for Adele"):
        numbers.add(ALLAN, "Megan", "+1 425-555-0111", [])
    with pytest.raises(DeskError, match="in the list already, for Adele"):
        numbers.change(ALLAN, diego["id"], diego["at"], "Diego", ADELE, [])
    for more in range(MOST - 2):
        numbers.add(ALLAN, f"Person {more}", f"+14255550{150 + more}", [])
    with pytest.raises(DeskError, match="Remove one first"):
        numbers.add(ALLAN, "One too many", "+14255550198", [])
    numbers.remove(ALLAN, diego["id"])
    with pytest.raises(DeskError, match="isn't in the list anymore"):
        numbers.switch(ALLAN, diego["id"], True)
    numbers.add(ALLAN, "Diego", DIEGO, [])


def test_two_admins_do_not_overwrite_each_other(center, numbers):
    numbers.add(ALLAN, "Adele", ADELE, [])
    [seen] = numbers.all()
    center.clock.tick(seconds=1)
    numbers.change(ALLAN, seen["id"], seen["at"], "Adele Vance", ADELE, ["returns"])
    with pytest.raises(DeskError, match="changed the list in the meantime") as refused:
        numbers.change(ALLAN, seen["id"], seen["at"], "Adele V.", DIEGO, [])
    assert refused.value.status == 409 and names(numbers.all()) == ["Adele Vance"]


def test_how_the_last_call_went_belongs_to_the_number(numbers):
    numbers.add(ALLAN, "Adele", ADELE, [])
    [dialed] = numbers.all()
    numbers.tried(dialed, ANSWERED)
    numbers.change(ALLAN, dialed["id"], dialed["at"], "Adele Vance", ADELE, [])
    [renamed] = numbers.all()
    assert renamed["last"]["why"] == ANSWERED
    numbers.change(ALLAN, renamed["id"], renamed["at"], "Adele Vance", DIEGO, [])
    assert "last" not in numbers.all()[0]
    numbers.tried(dialed, NO_ANSWER)  # it still rang at the old one
    assert "last" not in numbers.all()[0]
    numbers.remove(ALLAN, dialed["id"])
    numbers.tried(dialed, NO_ANSWER)
    assert numbers.all() == []


def test_the_audit_trail_says_who_changed_what_but_has_no_numbers(center, numbers):
    numbers.add(ALLAN, "Adele", ADELE, [])
    [entry] = numbers.all()
    numbers.switch(SAM, entry["id"], False)
    numbers.change(ALLAN, entry["id"], entry["at"], "Adele", DIEGO, [])
    numbers.remove(ALLAN, entry["id"])
    trail = center.engine.calls.changes("phone", 10)
    assert [(step["event"], step["detail"]["name"]) for step in reversed(trail)] == [
        (f"phone_number_{what}", "Adele") for what in ("added", "switched", "changed", "removed")]
    assert "0111" not in repr(trail) and "0122" not in repr(trail)
