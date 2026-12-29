"""What Contoso Insurance knows about its policyholders, their vehicles and claims."""

from __future__ import annotations

from typing import Annotated, ClassVar, Literal

from pydantic import Field, model_validator

from core.models import Customer, Day, Money, Number, Record, Text, YesNo


class Policyholder(Customer):
    center: Text = Field(title="Inspection center", description="Where we look at their vehicles.")


class Vehicle(Record):
    example: ClassVar[str] = "VH-5512"

    kind: Literal["vehicle"] = "vehicle"
    name: Text
    status: Literal["insured", "cancelled"]
    coverage: list[Literal["liability", "collision", "comprehensive"]] = Field(min_length=1)
    deductible: Money
    rental_coverage: YesNo


class Claim(Record):
    example: ClassVar[str] = "CL-70231"

    kind: Literal["claim"] = "claim"
    status: Literal["waiting for inspection", "inspection booked", "in repair", "with an adjuster", "closed"]
    vehicle_id: Number = Field(title="Vehicle number")
    vehicle: Text
    incident: Literal["collision", "glass", "weather", "theft", "vandalism", "animal"]
    happened_on: Day
    injuries: YesNo
    deductible: Money
    inspection: Day | None = None
    ready: Day | None = None
    rental_days: Annotated[int, Field(ge=1, le=60)] | None = None

    @model_validator(mode="after")
    def _has_its_day(self) -> Claim:
        if self.status == "inspection booked" and not self.inspection:
            raise ValueError("A claim with a booked inspection needs the day of the inspection.")
        return self


CUSTOMER, RECORDS = Policyholder, (Vehicle, Claim)
