"""What Woodgrove Bank knows about its card customers, their charges and fees."""

from __future__ import annotations

from typing import ClassVar, Literal

from pydantic import Field, model_validator

from core.models import Customer, Day, Money, Record, Text


class Cardholder(Customer):
    address_changed: Day | None = Field(None, title="Address changed on")
    fee_waived: Day | None = Field(None, title="Last fee waived on")


class Card(Record):
    example: ClassVar[str] = "CD-4417"

    kind: Literal["card"] = "card"
    name: Text
    status: Literal["active", "locked", "closed"]
    replacement: Literal["on its way"] | None = None
    replacement_arrives: Day | None = None

    @model_validator(mode="after")
    def _has_its_day(self) -> Card:
        if self.replacement and not self.replacement_arrives:
            raise ValueError("A replacement that's on its way needs the day it arrives.")
        return self


class Charge(Record):
    example: ClassVar[str] = "TX-90211"

    kind: Literal["charge"] = "charge"
    merchant: Text
    amount: Money
    status: Literal["pending", "posted", "disputed"]
    card: Text
    problem: Literal["not_mine", "charged_twice", "wrong_amount", "never_arrived"] | None = None
    credit: Money | None = None


class Fee(Record):
    example: ClassVar[str] = "FE-30871"

    kind: Literal["fee"] = "fee"
    name: Text
    amount: Money
    status: Literal["charged", "waived"]
    waived_on: Day | None = None

    @model_validator(mode="after")
    def _has_its_day(self) -> Fee:
        if self.status == "waived" and not self.waived_on:
            raise ValueError("A waived fee needs the day it was waived.")
        return self


CUSTOMER, RECORDS = Cardholder, (Card, Charge, Fee)
