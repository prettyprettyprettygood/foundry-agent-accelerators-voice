"""What the Fabrikam service desk knows about employees, their devices and tickets."""

from __future__ import annotations

from typing import ClassVar, Literal

from pydantic import Field, model_validator

from core.models import Customer, Day, Number, Record, Text


class SignIn(Record):
    example: ClassVar[str] = "AC-2041"

    kind: Literal["sign_in"] = "sign_in"
    status: Literal["active", "locked"]
    locked_by: Literal["too many wrong passwords", "a security hold"] | None = None
    last_unlock: Day | None = None
    second_factor: Literal["phone", "security key", "waiting for setup"]

    @model_validator(mode="after")
    def _has_a_reason(self) -> SignIn:
        if self.status == "locked" and not self.locked_by:
            raise ValueError("A locked account needs the reason it was locked for.")
        return self


class Device(Record):
    example: ClassVar[str] = "LT-5582"

    kind: Literal["device"] = "device"
    name: Text
    updates: Literal["up to date", "overdue"]
    software: list[Text] = []


class Ticket(Record):
    example: ClassVar[str] = "IT-40112"

    kind: Literal["ticket"] = "ticket"
    status: Literal["new", "with a technician", "solved"]
    device_id: Number = Field(title="Device number")
    device: Text
    area: Literal["network", "hardware", "software", "printing"]
    problem: Text
    impact: Literal["can_work", "slowed_down", "cannot_work", "whole_team"]


CUSTOMER, RECORDS = Customer, (SignIn, Device, Ticket)
