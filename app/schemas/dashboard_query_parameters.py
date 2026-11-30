"""Date parameter contracts shared by dashboard and query administration routes."""

import re
from datetime import date
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictStr,
    StringConstraints,
    TypeAdapter,
    ValidationError,
)


class DateParameterDefinition(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(
        min_length=1,
        max_length=64,
        pattern=r"^[A-Za-z_][A-Za-z0-9_]*$",
    )
    label: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=1, max_length=120),
    ]
    type: Literal["date"] = "date"
    required: bool = Field(default=False, strict=True)


class DateParameterRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    parameters: dict[str, StrictStr | None]


class QueryParameterError(ValueError):
    pass


_DATE_SCHEMA = TypeAdapter(list[DateParameterDefinition])
_ISO_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


def validate_date_parameters(
        schema,
        supplied: dict[str, str | None],
) -> dict[str, date | None]:
    try:
        definitions = _DATE_SCHEMA.validate_python(schema)
    except ValidationError as exc:
        raise QueryParameterError(
            "تعریف پارامترهای تاریخ کوئری معتبر نیست."
        ) from exc

    names = {parameter.name for parameter in definitions}
    if len(names) != len(definitions):
        raise QueryParameterError("نام پارامترهای تاریخ نباید تکراری باشد.")
    if supplied.keys() - names:
        raise QueryParameterError("پارامتر تاریخ ناشناخته ارسال شده است.")

    values: dict[str, date | None] = {}
    for parameter in definitions:
        value = supplied.get(parameter.name)
        if value is None or value == "":
            if parameter.required:
                raise QueryParameterError(
                    f"وارد کردن «{parameter.label}» اجباری است."
                )
            values[parameter.name] = None
            continue

        try:
            if not isinstance(value, str) or not _ISO_DATE.fullmatch(value):
                raise ValueError
            values[parameter.name] = date.fromisoformat(value)
        except ValueError as exc:
            raise QueryParameterError(
                f"«{parameter.label}» باید تاریخ معتبر میلادی "
                "با قالب YYYY-MM-DD باشد."
            ) from exc

    # فقط این دو نام قراردادی به‌عنوان ابتدا و انتهای بازه بررسی می‌شوند.
    start, end = values.get("from_date"), values.get("to_date")
    if start is not None and end is not None and start > end:
        raise QueryParameterError("تاریخ شروع نباید بعد از تاریخ پایان باشد.")

    return values
