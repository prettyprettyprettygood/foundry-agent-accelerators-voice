"""What Adventure Works knows about its customers, orders and returns."""

from __future__ import annotations

from typing import ClassVar, Literal

from pydantic import Field, model_validator

from core.models import Customer, Day, Money, Number, Record, Shape, Text


class Shopper(Customer):
    addresses: dict[Text, Text] = Field(min_length=1, title="Saved addresses",
                                        description="The name of each is what callers say, such as home or work.")


class Item(Shape):
    name: Text
    price: Money
    final_sale: bool = False


class Order(Record):
    example: ClassVar[str] = "SO-48215"

    kind: Literal["order"] = "order"
    status: Literal["processing", "packed", "shipped", "delivered", "cancelled"]
    items: list[Item] = Field(min_length=1, max_length=50)
    total: Money
    arrives: Day | None = None
    delivered: Day | None = None
    ship_to: Text
    payment: Text
    refund: Money | None = None

    @model_validator(mode="after")
    def _has_its_day(self) -> Order:
        if self.status == "delivered" and not self.delivered:
            raise ValueError("A delivered order needs the day it was delivered.")
        if self.status in ("processing", "packed", "shipped") and not self.arrives:
            raise ValueError("An order that hasn't been delivered needs the day it's expected.")
        return self


class Return(Record):
    example: ClassVar[str] = "RMA-48215"

    kind: Literal["return"] = "return"
    status: Literal["waiting for the parcel", "parcel received", "refunded"]
    order: Number
    item: Text
    reason: Literal["changed_mind", "wrong_size", "damaged", "wrong_item", "not_as_described"]
    refund: Money
    payment: Text


CUSTOMER, RECORDS = Shopper, (Order, Return)
