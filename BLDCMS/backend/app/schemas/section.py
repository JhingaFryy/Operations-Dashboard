from typing import Optional

from pydantic import BaseModel, Field, field_validator


def _clean_code(value: str) -> str:
    """Codes are compared case-insensitively after trimming across both applications (see
    Operations Dashboard's app/core/authz._normalize), so they are stored trimmed and upper-cased.
    Storing " ppio " would otherwise create a section that authorization rules could not match."""
    cleaned = (value or "").strip().upper()
    if not cleaned:
        raise ValueError("Section code is required")
    return cleaned


class SectionCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    # REQUIRED, not defaulted from the name. sections.code is NOT NULL UNIQUE in the database and
    # is the identity Operations Dashboard keys its own authorization on, so inventing one here
    # (slugifying the name, say) would mean this application silently choosing a value that
    # another application's access rules are matched against.
    code: str = Field(..., min_length=1, max_length=50)

    _normalize_code = field_validator("code")(_clean_code)


class SectionUpdate(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    # OPTIONAL on update, and omitting it leaves the stored code alone. Renaming a section must
    # not be able to change its code by accident: a code change can move a section in or out of
    # Operations Dashboard's locomotive-movement list, which is a privilege change, not a label
    # change. Callers that genuinely mean to re-code a section must say so explicitly.
    code: Optional[str] = Field(default=None, min_length=1, max_length=50)

    @field_validator("code")
    @classmethod
    def _normalize_optional_code(cls, value: Optional[str]) -> Optional[str]:
        return None if value is None else _clean_code(value)


class SectionResponse(BaseModel):
    id: int
    name: str
    code: str

    class Config:
        from_attributes = True
