"""What customers and records consist of: what gets in, what people are told when it doesn't, and the forms."""

from __future__ import annotations

from datetime import date
from typing import Annotated, ClassVar, Literal

import pytest
from pydantic import Field, ValidationError

from core.models import (
    Customer,
    Day,
    Days,
    Moment,
    Money,
    Number,
    Record,
    Shape,
    Text,
    YesNo,
    document,
    form,
    problems,
)


class Part(Shape):
    name: Text
    spare: bool = False


class Visit(Record):
    example: ClassVar[str] = "VI-1001"

    kind: Literal["visit"] = "visit"
    starts: Moment
    until: Day | None = None
    price: Money
    hours: Annotated[int, Field(ge=1, le=8)] = 2
    urgent: YesNo
    rooms: list[Literal["kitchen", "bath"]] = Field(min_length=1)
    parts: list[Part] = Field(max_length=2)
    tools: list[Text] = []
    doors: dict[Text, Text] = Field({}, description="What each one is called.")
    van: Number | None = Field(None, title="Van number")


VISIT = {"id": "VI-1001", "date": "2026-06-15", "starts": "2026-06-20T09:30", "price": 80, "urgent": "no",
         "rooms": ["bath"], "parts": [{"name": "tap"}]}


def refused(shape: type[Shape], labels: dict | None = None, **fields) -> list[str]:
    with pytest.raises(ValidationError) as caught:
        shape.model_validate(fields)
    return problems(caught.value, labels)


@pytest.mark.parametrize("day", ["06/29/2026", "29.6.2026", "2026-6-29", "2026-06-31", "2026-06-29T15:30", "20260629",
                                 "2026-W27-1", "today", ""])
def test_a_day_that_the_rules_could_misread_does_not_get_in(day):
    """They compare dates as text, so 2026-6-29 would come after 2026-12-01."""
    assert refused(Visit, **{**VISIT, "date": day}) == ["Date has to be a real date that looks like 2026-06-30."]


@pytest.mark.parametrize("moment", ["2026-06-29", "2026-06-29 15:30", "2026-06-29T15:30:00", "2026-06-29T3:30",
                                    "2026-06-29T25:00", "2026-06-29T15:30Z"])
def test_a_time_that_the_rules_could_misread_does_not_get_in(moment):
    assert refused(Visit, **{**VISIT, "starts": moment}) == [
        "Starts has to be a real date that looks like 2026-06-30T15:30."]


def test_a_document_has_what_was_filled_in_and_nothing_else():
    visit = Visit.model_validate({**VISIT, "price": 79.999, "van": " VAN 7 ", "until": None})
    assert document(visit) == {**VISIT, "kind": "visit", "price": 80, "hours": 2, "van": "VAN 7", "tools": [],
                               "doors": {}, "parts": [{"name": "tap", "spare": False}]}
    assert document(Visit.model_validate({**VISIT, "price": 12.5}))["price"] == 12.5


@pytest.mark.parametrize("fields, sentence", [
    ({"price": -1}, "Price can't be less than 0."),
    ({"price": 1_000_000.01}, "Price can't be more than 1,000,000."),
    ({"price": "80"}, "Price has to be a number."),
    ({"price": float("nan")}, "Price has to be a number."),
    ({"hours": 9}, "Hours can't be more than 8."),
    ({"hours": 1.5}, "Hours has to be a whole number."),
    ({"hours": True}, "Hours has to be a whole number."),
    ({"urgent": "maybe"}, "Urgent can be yes or no."),
    ({"rooms": []}, "Rooms needs at least 1."),
    ({"rooms": ["bath", "attic"]}, "Rooms, no. 2 can be kitchen or bath."),
    ({"parts": [{"name": "tap"}, {"name": " "}]}, "Parts, no. 2, Name is empty."),
    ({"parts": [{"name": "tap", "color": "red"}]}, "Parts, no. 1, Color isn't a field here."),
    ({"parts": [{"name": "tap", "spare": "no"}]}, "Parts, no. 1, Spare has to be true or false."),
    ({"parts": [{"name": "tap"}] * 3}, "Parts can have up to 2."),
    ({"doors": {"": "front"}}, "Doors, Name is empty."),
    ({"doors": {"back": ""}}, "Doors, Back is empty."),
    ({"doors": ["front"]}, "Doors has to be names with a text each."),
    ({"tools": "hammer"}, "Tools has to be a list."),
    ({"van": "<b>"}, "Van number has to be letters and digits, such as AB-12345."),
    ({"account": "AW-10427"}, "Account isn't a field here."),
    ({"kind": "order"}, "Kind can be visit."),
    ({"desk_note": "x" * 1001}, "Desk note can have up to 1000 characters."),
    ({"tools": ["hammer", "saw\ndrill"]}, "Tools, no. 2 has to be on one line."),
    ({"doors": {"back": "the red\u2028one"}}, "Doors, Back has to be on one line."),
])
def test_a_mistake_is_explained_in_words(fields, sentence):
    labels = {"van": "Van number"}  # the page passes on what it calls the fields
    assert refused(Visit, labels, **{**VISIT, **fields}) == [sentence]


def test_every_mistake_is_named_at_once():
    assert refused(Customer, id="AW-1", phone="call me") == ["Name is missing.", "Phone isn't a phone number."]
    assert refused(Customer, id="AW-1", name="Joni\nSherman", phone="+1 555\r\n0163") == [
        "Name has to be on one line.", "Phone has to be on one line."]


def test_a_note_can_have_several_lines():
    note = "Has a dog.\nCall first."
    assert document(Visit.model_validate({**VISIT, "desk_note": note}))["desk_note"] == note


def test_a_form_asks_for_everything_that_a_class_needs():
    assert form(Visit, {"date": "Asked for on"}) == [
        {"name": "id", "label": "Number", "needed": True, "input": "text"},
        {"name": "date", "label": "Asked for on", "needed": True, "input": "day"},
        {"name": "starts", "label": "Starts", "needed": True, "input": "moment"},
        {"name": "until", "label": "Until", "needed": False, "input": "day"},
        {"name": "price", "label": "Price", "needed": True, "input": "money", "minimum": 0, "maximum": 1_000_000},
        {"name": "hours", "label": "Hours", "needed": False, "input": "whole", "minimum": 1, "maximum": 8, "start": 2},
        {"name": "urgent", "label": "Urgent", "needed": True, "input": "choice", "choices": ["yes", "no"]},
        {"name": "rooms", "label": "Rooms", "needed": True, "input": "choices", "choices": ["kitchen", "bath"]},
        {"name": "parts", "label": "Parts", "needed": True, "input": "rows", "fields": [
            {"name": "name", "label": "Name", "needed": True, "input": "text", "maxLength": 200},
            {"name": "spare", "label": "Spare", "needed": False, "input": "check", "start": False}]},
        {"name": "tools", "label": "Tools", "needed": False, "input": "list"},
        {"name": "doors", "label": "Doors", "needed": False, "input": "pairs", "hint": "What each one is called."},
        {"name": "van", "label": "Van number", "needed": False, "input": "text"},
        {"name": "desk_note", "label": "Note for associates", "needed": False, "input": "long", "maxLength": 1000}]


def test_sample_days_are_around_today():
    day = Days(date(2026, 6, 15))  # a Monday
    assert (day(0), day(-15), day(20)) == ("2026-06-15", "2026-05-31", "2026-07-05")
    assert (day.working(5), day.working(6), day.working(4)) == ("2026-06-22", "2026-06-22", "2026-06-19")
    assert (day.working(-1), day.working(-2), day.working(-3)) == ("2026-06-12", "2026-06-12", "2026-06-12")
