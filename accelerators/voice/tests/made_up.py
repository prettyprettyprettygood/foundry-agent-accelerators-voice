"""Customers and records that nobody thought of: any mix of what a scenario's forms let an admin enter."""

from __future__ import annotations

from datetime import date, timedelta
from random import Random
from typing import Any

from pydantic import ValidationError

from core.models import Shape, document, form

WORDS = ("x", "Café Straße 5", '<b>"bold"</b>', "{curly} %s \\1 (a|b", "1,234.50", "the", "SO-48215", "it's", "n" * 200)


def made_up(shape: type[Shape], chance: Random, today: date, **fixed: Any) -> dict[str, Any]:
    while True:
        try:
            return document(shape.model_validate({**_filled_in(form(shape), chance, today), **fixed}))
        except ValidationError as error:  # a delivered order without its day, or words where a number belongs
            assert {found["type"] for found in error.errors()} <= {"value_error", "string_pattern_mismatch"}, error


def _filled_in(fields: list[dict], chance: Random, today: date) -> dict[str, Any]:
    def value(field: dict) -> Any:
        match field["input"]:
            case "choice":
                return chance.choice(field["choices"])
            case "choices":
                return chance.sample(field["choices"], chance.randint(1, len(field["choices"])))
            case "check":
                return chance.random() < 0.5
            case "day":
                return str(today + timedelta(days=chance.choice((-4000, -366, -61, -30, -1, 0, 1, 9, 400))))
            case "money":
                return chance.choice((0, 0.01, 29, 149.99, 1_000_000))
            case "whole":
                return chance.randint(field["minimum"], field["maximum"])
            case "rows":
                return [_filled_in(field["fields"], chance, today) for _ in range(chance.randint(1, 3))]
            case "pairs":
                return {word: chance.choice(WORDS) for word in chance.sample(WORDS, chance.randint(1, 3))}
            case "list":
                return chance.sample(WORDS, chance.randint(0, 3))
        return "+1 555 0100" if field["name"] == "phone" else chance.choice(WORDS)
    return {field["name"]: value(field) for field in fields if field["needed"] or chance.random() < 0.5}
