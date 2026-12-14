"""Canonical knowledge records shared by source mappers and the module API."""

from typing import Literal

from pydantic import Field

from tumnis.core.canonical import CanonicalRecord
from tumnis.core.schemas import versioned


@versioned("entities", "document", 1)
class DocumentRecord(CanonicalRecord):
    schema_version: Literal[1] = 1
    record_type: Literal["document"] = "document"
    title: str
    kind: str = "file"
    path: str | None = None
    source_revision: str | None = None
    tags: list[str] = Field(default_factory=list)
