"""Shared classification enums used by policy, tools and the model gateway."""

from enum import StrEnum


class DataClass(StrEnum):
    """Data sensitivity levels, ordered from least to most sensitive."""

    PUBLIC = "public"
    INTERNAL = "internal"
    PERSONAL = "personal"
    CONFIDENTIAL = "confidential"
    RESTRICTED = "restricted"

    @property
    def rank(self) -> int:
        return _DATA_CLASS_ORDER.index(self)

    def allows(self, other: "DataClass") -> bool:
        """True if data of class ``other`` may be sent where ``self`` is the ceiling."""
        return other.rank <= self.rank


_DATA_CLASS_ORDER = list(DataClass)


class ToolCategory(StrEnum):
    READ_ONLY = "read_only"
    REVERSIBLE_WRITE = "reversible_write"
    EXTERNAL_COMM = "external_comm"
    SENSITIVE_READ = "sensitive_read"
    FINANCIAL = "financial"
    DESTRUCTIVE = "destructive"
    PRIVILEGED = "privileged"
