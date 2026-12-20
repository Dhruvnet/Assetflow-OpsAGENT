from typing import Annotated, Literal, Union

from pydantic import BaseModel, Field

MAX_OPERATIONS = 6

AssetStatus = Literal["AVAILABLE", "CHECKED_OUT", "MAINTENANCE"]
AssetCategory = Literal["CAMERA", "LAPTOP", "SENSOR", "VEHICLE"]

# Fields the model sees. Numeric ids and timestamps stay out: tools use tags and codes.
ASSET_FIELDS = ("asset_tag", "name", "category", "status")
EMPLOYEE_FIELDS = ("employee_code", "full_name", "is_active")


class CheckoutOp(BaseModel):
    op: Literal["checkout"]
    asset_tag: str
    employee_code: str
    due_at: str = Field(
        description="ISO 8601 datetime, e.g. 2030-03-15T18:00:00. Future, at most 30 days ahead."
    )


class ReturnOp(BaseModel):
    op: Literal["return"]
    asset_tag: str = Field(description="Tag of the asset coming back. The system finds the current holder; never ask the user for it.")
    condition_note: str = ""
    needs_maintenance: bool = False


Operation = Annotated[Union[CheckoutOp, ReturnOp], Field(discriminator="op")]


def pick(row, fields):
    return {name: row[name] for name in fields if name in row}