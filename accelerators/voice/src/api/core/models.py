"""What customers and their records consist of. Each scenario describes its own in models.py, with these parts.

Everything that gets into the call center's table goes through those classes: what an admin types, what a script sends
and the sample data. So a wrong date is an error message there, and not a strange answer in a call.

The page for customers gets its forms from the same classes, see `form`.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Annotated, Any, ClassVar, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, PlainSerializer, StringConstraints, ValidationError

from .speech import phone_number

DAY, MOMENT = "%Y-%m-%d", "%Y-%m-%dT%H:%M"


def is_written(text: str, form: str) -> bool:
    """Whether it's a real day, written exactly like that. Rules compare dates as text."""
    try:
        return datetime.strptime(text, form).strftime(form) == text
    except ValueError:
        return False


def _written(form: str, example: str) -> AfterValidator:
    def check(text: str) -> str:
        if not is_written(text, form):
            raise ValueError(f"has to be a real date that looks like {example}")
        return text
    return AfterValidator(check)


def _on_one_line(text: str) -> str:
    """A field with one line drops the breaks, and a list makes two of one."""
    if len(text.splitlines()) > 1:
        raise ValueError("has to be on one line")
    return text


def _can_be_called(text: str) -> str:
    if phone_number(text) is None:
        raise ValueError("isn't a phone number")
    return text


def _shows(as_what: str) -> Any:
    return Field(json_schema_extra={"format": as_what})


Text = Annotated[str, StringConstraints(min_length=1, max_length=200), AfterValidator(_on_one_line)]
Note = Annotated[str, StringConstraints(min_length=1, max_length=1000)]
Number = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9 -]{0,38}[A-Za-z0-9]$")]
Phone = Annotated[str, StringConstraints(min_length=1, max_length=40), AfterValidator(_on_one_line),
                  AfterValidator(_can_be_called)]
Day = Annotated[str, _written(DAY, "2026-06-30"), _shows("date")]
Moment = Annotated[str, _written(MOMENT, "2026-06-30T15:30"), _shows("date-time")]
Money = Annotated[float, Field(ge=0, le=1_000_000), AfterValidator(lambda amount: round(amount, 2)),
                  PlainSerializer(lambda amount: int(amount) if amount == int(amount) else amount), _shows("money")]
YesNo = Literal["yes", "no"]


class Shape(BaseModel):
    """Has the fields that are listed, and no others."""

    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True, allow_inf_nan=False,
                              field_title_generator=lambda name, field: name.replace("_", " ").capitalize())


class Customer(Shape):
    id: Number = Field(title="Number")
    name: Text
    phone: Phone | None = None
    desk_note: Note | None = Field(None, title="Note for associates")


class Record(Shape):
    """Something that belongs to a customer. `kind` is its name in pack.json, and `example` a number like it has."""

    example: ClassVar[str]

    kind: str
    id: Number = Field(title="Number")
    date: Day
    desk_note: Note | None = Field(None, title="Note for associates")


@dataclass(frozen=True)
class Sample:
    """A made-up customer. Without a code, nobody can call as them."""

    customer: Customer
    records: tuple[Record, ...] | list[Record] = ()
    code: str | None = None


class Days:
    """Dates around today. With them, a demo always has a parcel that arrives tomorrow."""

    def __init__(self, today: date):
        self.today = today

    def __call__(self, away: int) -> str:
        return (self.today + timedelta(days=away)).isoformat()

    def working(self, away: int) -> str:
        """About then, but never on a weekend."""
        day = self.today + timedelta(days=away)
        while day.weekday() > 4:
            day += timedelta(days=-1 if away < 0 else 1)
        return day.isoformat()


def document(shape: Shape) -> dict[str, Any]:
    """How it's stored, and how rules.py and the assistant get it."""
    return shape.model_dump(exclude_none=True)


def kind_of(record: type[Record]) -> str:
    return record.model_fields["kind"].default


# ---- what is wrong, in words -----------------------------------------------------------------------------------------

_TOO_FAR = {"greater_than_equal": "can't be less than {ge:,.10g}", "less_than_equal": "can't be more than {le:,.10g}",
            "greater_than": "has to be more than {gt:,.10g}", "less_than": "has to be less than {lt:,.10g}",
            "string_too_long": "can have up to {max_length} characters", "too_long": "can have up to {max_length}",
            "too_short": "needs at least {min_length}", "string_too_short": "is empty"}
_NEEDS = {"missing": "is missing", "extra_forbidden": "isn't a field here", "string_type": "has to be text",
          "string_pattern_mismatch": "has to be letters and digits, such as AB-12345", "list_type": "has to be a list",
          "dict_type": "has to be names with a text each", "bool_type": "has to be true or false",
          **dict.fromkeys(("int_type", "int_from_float"), "has to be a whole number"),
          **dict.fromkeys(("float_type", "finite_number"), "has to be a number")}


def problems(error: ValidationError, labels: Mapping[str, str] | None = None) -> list[str]:
    """Each mistake as a sentence. `labels` are what the page calls the fields."""
    return [_sentence(found, labels or {}) for found in error.errors(include_url=False)]


def _sentence(found: Any, labels: Mapping[str, str]) -> str:
    mistake, details = found["type"], found.get("ctx", {})
    if mistake == "value_error":
        what = str(details["error"])
    elif mistake == "literal_error":
        what = "can be " + details["expected"].replace("'", "")
    elif mistake in _TOO_FAR:
        what = _TOO_FAR[mistake].format(**details)
    else:
        what = _NEEDS.get(mistake) or found["msg"]
    path = found["loc"]
    if path and path[-1] == "[key]":  # the name of a pair, and the page calls it that
        path = (*path[:-2], "name")
    where = [f"no. {part + 1}" if isinstance(part, int) else labels.get(part) or part.replace("_", " ").capitalize()
             for part in path]
    return f"{', '.join(where)} {what}." if where else what


# ---- forms -----------------------------------------------------------------------------------------------------------

_INPUTS = {"date": "day", "date-time": "moment", "money": "money", "integer": "whole", "number": "number",
           "boolean": "check"}


def form(shape: type[Shape], labels: Mapping[str, str] | None = None) -> list[dict[str, Any]]:
    """The fields of a class, for a page that lets people fill them in. `kind` isn't one of them: it never changes."""
    schema = shape.model_json_schema()
    fields = [field for field in _fields(schema, schema.get("$defs", {}), labels or {}) if field["name"] != "kind"]
    return sorted(fields, key=lambda field: field["name"] == "desk_note")  # the note comes last


def _fields(schema: dict, parts: dict[str, dict], labels: Mapping[str, str]) -> Iterator[dict[str, Any]]:
    for name, about in schema["properties"].items():
        spec = _resolved(about, parts)
        yield {"name": name, "label": labels.get(name) or spec["title"], "needed": name in schema["required"],
               **_input(spec, parts), **({"hint": spec["description"]} if "description" in spec else {})}


def _resolved(spec: dict, parts: dict[str, dict]) -> dict:
    """Without the references to other classes, and without the `null` of a field that can be left out."""
    if options := [option for option in spec.get("anyOf", ()) if option.get("type") != "null"]:
        spec = {**options[0], **{key: value for key, value in spec.items() if key != "anyOf"}}
    if "$ref" in spec:
        spec = {**parts[spec["$ref"].rpartition("/")[2]], **{k: v for k, v in spec.items() if k != "$ref"}}
    return spec


def _input(spec: dict, parts: dict[str, dict]) -> dict[str, Any]:
    if "enum" in spec or "const" in spec:
        return {"input": "choice", "choices": spec.get("enum") or [spec["const"]]}
    if spec["type"] == "array":
        entry = _resolved(spec["items"], parts)
        if "properties" in entry:
            return {"input": "rows", "fields": [*_fields(entry, parts, {})]}
        return {"input": "choices", "choices": entry["enum"]} if "enum" in entry else {"input": "list"}
    if spec["type"] == "object":
        return {"input": "pairs"}
    limits = {key: spec[key] for key in ("minimum", "maximum", "maxLength") if key in spec}
    if "default" in spec and spec["default"] is not None:
        limits["start"] = spec["default"]
    if spec["type"] == "string" and spec.get("maxLength", 0) > 200:
        return {"input": "long", **limits}
    return {"input": _INPUTS.get(spec.get("format") or spec["type"], "text"), **limits}
