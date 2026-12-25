"""Text that is spoken or was spoken."""

from datetime import date

import pytest

from core.speech import digits, heard_date, mask_numbers, numbers, on_date, spell, which

MONDAY = date(2026, 6, 15)


@pytest.mark.parametrize("said, number", [
    ("four eight two, nine one five", "482915"), ("4 8 2 9 1 5", "482915"), ("double four, oh one", "4401"),
    ("A W one zero four two seven", "10427"),
])
def test_digits_in_the_order_spoken(said, number):
    assert digits(said) == number


@pytest.mark.parametrize("said, shown", [
    ("My code is 482915.", "My code is \u2022\u2022\u2022\u2022\u2022\u2022."),
    ("It's four eight two nine one five.", "It's \u2022\u2022\u2022\u2022\u2022\u2022."),
    ("Four eight two, double nine, one.", "\u2022\u2022\u2022\u2022\u2022\u2022."),
    ("Card 4111 1111 1111 1111 please", f"Card {chr(0x2022) * 16} please"),
])
def test_codes_and_card_numbers_are_hidden(said, shown):
    assert mask_numbers(said) == shown


@pytest.mark.parametrize("text", [
    "Order S O, 4 8 2 1 5 is packed.", "A refund of $1,249.00 is on its way.", "It arrives June 15, 2026.",
    "No one or two of those, oh well.", "Delivered on 2026-06-15.",
])
def test_everything_else_stays_readable(text):
    assert mask_numbers(text) == text


def test_a_reference_the_assistant_gave_can_be_kept():
    said = f"Your reference is {spell('4821')}, {spell('5537')}."
    assert mask_numbers(said, keep={"48215537"}) == said
    assert "4" not in mask_numbers(said)


@pytest.mark.parametrize("said, found", [
    ("$1,249.50 for S O, 4 8 two, by June twenty-first", ["1249", "50", "482", "21"]),
    ("two hundred and forty-nine dollars and fifty cents", ["249", "50"]),
    ("twelve hundred forty nine", ["1249"]), ("one thousand two hundred and five", ["1205"]),
    ("A W ten four, double two", ["10", "422"]), ("S-O-4-8-2-1-5", ["48215"]),
    ("9 o'clock", ["9"]), ("forty and then five", ["40", "5"]), ("no numbers here", []),
])
def test_numbers_written_or_spelled_out(said, found):
    assert numbers(said) == found


@pytest.mark.parametrize("said, past, day", [
    ("It happened last night.", True, "2026-06-14"), ("This morning.", True, "2026-06-15"),
    ("On Saturday.", True, "2026-06-13"), ("On Wednesday, please.", False, "2026-06-17"),
    ("Monday.", False, "2026-06-22"), ("Monday.", True, "2026-06-08"),
    ("June third.", True, "2026-06-03"), ("The 3rd of June.", True, "2026-06-03"),
    ("A couple of days ago.", True, "2026-06-13"), ("Six weeks ago.", True, "2026-05-04"),
    ("December 30.", True, "2025-12-30"), ("January 2.", False, "2027-01-02"),
    ("February 30.", True, None), ("A while back.", True, None),
])
def test_days_the_way_people_say_them(said, past, day):
    assert heard_date(said, MONDAY, past=past) == (date.fromisoformat(day) if day else None)


def test_days_the_way_we_say_them():
    said = [on_date(day, MONDAY) for day in ("2026-06-14", "2026-06-18", "2026-07-02")]
    assert said == ["yesterday", "on Thursday, June 18", "on July 2"]


@pytest.mark.parametrize("said, chosen", [
    ("the jacket", 0), ("my wool socks", 1), ("the wool one", None), ("it", None)])
def test_which_one_someone_means(said, chosen):
    assert which(said, ["Wool jacket", "Wool sock"]) == chosen
