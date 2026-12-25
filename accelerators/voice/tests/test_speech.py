"""Text that is spoken or was spoken."""

import re
import time
from datetime import date, datetime

import pytest

from core.speech import (
    as_said,
    counted,
    digits,
    heard_date,
    mask_numbers,
    numbers,
    on_date,
    phone_number,
    spell,
    spoken_date,
    spoken_time,
    which,
)

DOT = "\u2022"
MONDAY = date(2026, 6, 15)


@pytest.mark.parametrize("said, number", [
    ("four eight two, nine one five", "482915"), ("4 8 2 9 1 5", "482915"), ("double four, oh one", "4401"),
    ("A W one zero four two seven", "10427"),
])
def test_digits_in_the_order_spoken(said, number):
    assert digits(said) == number


@pytest.mark.parametrize("said, shown", [
    ("My code is 482915.", f"My code is {DOT * 6}."), ("It's four eight two nine one five.", f"It's {DOT * 6}."),
    ("Four eight two, double nine, one.", f"{DOT * 6}."), ("4111 1111 1111 1111 please", f"{DOT * 16} please"),
])
def test_codes_and_card_numbers_are_hidden(said, shown):
    assert mask_numbers(said) == shown


@pytest.mark.parametrize("said", [
    "4 8 2, um, 9 1 5", "four eight two and nine one five", "4 8 2, then 9 1 5", "4 8 2 \u2026 9 1 5", "482,915",
    "4\u20138\u20132\u20139\u20131\u20135", "four hundred eighty-two thousand nine hundred fifteen", "$482915",
    "4111/1111/1111/1111", "4111\u20111111\u20111111\u20111111", "4 8 2 9, no wait, 9 1 5", "PIN482915",
    "4:8:2:9:1:5", "(425) 555-0123", "four eight two dash nine one five",
])
def test_a_long_number_is_hidden_however_it_is_said(said):
    assert not re.search(r"\d|four|eight|nine|one|five|hundred", mask_numbers(said))


@pytest.mark.parametrize("text", [
    "Order S O, 4 8 2 1 5 is packed.", "A refund of $1,249.00 is on its way.", "It arrives June 15, 2026.",
    "No one or two of those, oh well.", "Delivered on 2026-06-15.", "Due 06/15/2026, between 10:30 and 11:45.",
    "It has 120,000 miles on it.", "One hundred twenty thousand miles.", "A limit of $120,000.", "250,000 dollars.",
    "Error 0x80070005 since KB5034441.", "SO-48215 and SO-46002.", "On May 3rd, 2026, 12 of 48215.",
])
def test_everything_else_stays_readable(text):
    assert mask_numbers(text) == text


@pytest.mark.parametrize("said, shown", [
    ("Orders 48215, 46002.", "Orders 48215, 46002."), ("48215, two pairs", "48215, two pairs"),
    ("4 8 2 1 5, 4 8 2 9 1 5", f"4 8 2 1 5, {DOT * 6}"), ("10427, code 482915", f"10427, code {DOT * 6}"),
    ("four eight two one five and four six zero zero two", "four eight two one five and four six zero zero two"),
    ("148215999", DOT * 9), ("7 3 3 9 1 2 4 8", DOT * 8),
    ("It's 6 9 3 0, 1 5", "It's 6 9 3 0, 1 5"),  # the assistant is still saying it
])
def test_only_our_own_numbers_stay_readable(said, shown):
    assert mask_numbers(said, keep={"48215", "46002", "10427", "69301537"}) == shown


@pytest.mark.parametrize("part", ["1 ", "one ", "one-", "1", "and ", "9:", "$1,", "1.1.", "double ", "a hundred and "])
def test_a_page_cannot_keep_us_busy_with_one_long_line(part):
    started = time.perf_counter()
    mask_numbers((part * 4000)[:4000], keep={"48215", "11111"})
    assert time.perf_counter() - started < 0.5


@pytest.mark.parametrize("given, usable", [
    ("+1 (425) 555-0123", True), ("425.555.0123 ext. 12", True), ("555 0123", True), ("4111 1111 1111 1111", False),
    ("482915", False), ("the one on my account", False), ("425 555 0123, code 482915", False), ("", False),
])
def test_what_can_be_a_phone_number(given, usable):
    assert phone_number(given) == (given if usable else None)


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


@pytest.mark.parametrize("one, other", [
    ("June 3", "3rd of June"), ("June 3", "June third"), ("June 3", "3 June"), ("June 21", "June twenty-first"),
    ("9:00 a.m.", "9am"), ("9 o'clock", "nine o'clock"), ("10:05 a.m.", "ten oh five AM"), ("5%", "five percent"),
    ("$1,249.50", "1249 dollars 50 cents"), ("$10.05", "ten dollars five cents"), ("a $29 fee", "a 29-dollar fee"),
    ("$1,000", "one thousand dollars"), ("S O, 4 8 2 1 5", "SO-48215"), ("I can't", "I cannot"),
    ("It won't", "it will not"),
])
def test_the_same_thing_written_in_another_way(one, other):
    assert as_said(one) == as_said(other)


@pytest.mark.parametrize("one, other", [
    ("10 a.m.", "10 p.m."), ("10 a.m.", "10:30 a.m."), ("June 3", "July 3"), ("June 3", "June 13"),
    ("$10", "$100"), ("$1,249", "$12.49"), ("$10", "10 euros"), ("$10.50", "$10.05"), ("I can", "I can't"),
    ("SO-48215", "SO-48251"), ("SO-48215", "FO-48215"),
])
def test_different_things_stay_different(one, other):
    assert as_said(one) != as_said(other)


def test_one_of_something_is_not_several():
    assert [counted(1, "day"), counted(2, "day"), counted(7.0, "day")] == ["1 day", "2 days", "7 days"]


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
    said = [on_date(day, MONDAY) for day in ("2026-06-14", "2026-06-18", "2026-07-02", "2026-06-16T15:30")]
    assert said == ["yesterday", "on Thursday, June 18", "on July 2", "tomorrow"]
    assert spoken_date(datetime(2026, 6, 15, 8), MONDAY) == "today"


def test_times_the_way_we_say_them():
    said = [spoken_time(at) for at in ("2026-06-16T15:30", "09:00", "12:05", "12:00", datetime(2026, 6, 16))]
    assert said == ["3:30 PM", "9 AM", "12:05 PM", "noon", "midnight"]


@pytest.mark.parametrize("said, chosen", [
    ("the jacket", 0), ("my wool socks", 1), ("the wool one", None), ("it", None)])
def test_which_one_someone_means(said, chosen):
    assert which(said, ["Wool jacket", "Wool sock"]) == chosen
