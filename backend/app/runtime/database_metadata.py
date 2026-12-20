"""Validate descriptive metadata from app settings and the local image catalog."""

from typing import Any

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, field_validator

from app.runtime.failures import AppFailed

MAX_DATABASE_BYTES = 16 * 1024


class DatabaseSummary(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True, str_max_length=512)

    engine: str = Field(min_length=1, max_length=64)
    purpose: str = Field(min_length=1)
    database: str | None = Field(default=None, min_length=1)
    path: str | None = Field(default=None, min_length=1)
    port: int | None = Field(default=None, ge=1, le=65535)

    @field_validator("engine", "purpose", "database", "path")
    @classmethod
    def valid_text(cls, value: str | None) -> str | None:
        if value is not None and ("\x00" in value or "://" in value):
            raise ValueError("Invalid database description")
        return value


catalog_entries = TypeAdapter(list[DatabaseSummary])


def validate_databases(value: object) -> list[dict[str, Any]]:
    try:
        entries = catalog_entries.validate_python(value, strict=True)
        if len(catalog_entries.dump_json(entries, exclude_none=True)) > MAX_DATABASE_BYTES:
            raise ValueError
    except ValueError as exc:
        raise AppFailed(422, "invalid_databases", "Проверьте описания баз данных.") from exc
    return [entry.model_dump(exclude_none=True) for entry in entries]
