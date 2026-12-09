"""Field types shared by UserSense messages."""

from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, BeforeValidator, ConfigDict, Field


class MessageModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


def integral_number(value):
    # JSON numbers such as 1 and 1.0 represent the same integer.
    return int(value) if isinstance(value, float) and value.is_integer() else value


def unique_names(values: list[str]) -> list[str]:
    if len(values) != len(set(values)):
        raise ValueError("Entries must be unique")
    return values


Text = Annotated[str, Field(min_length=1)]
NonnegativeInt = Annotated[int, Field(ge=0), BeforeValidator(integral_number)]
VersionOne = Annotated[int, Field(ge=1, le=1), BeforeValidator(integral_number)]
Names = Annotated[list[Text], Field(min_length=1), AfterValidator(unique_names)]
Urgency = Literal["now", "can_wait"]
