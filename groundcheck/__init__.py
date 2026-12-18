"""groundcheck: does a reference document support each claim in an answer?"""
from .checker import (
    CONTRADICTED,
    PARTIAL,
    SUPPORTED,
    UNSUPPORTED,
    ClaimResult,
    Report,
    check,
)

__all__ = ["check", "Report", "ClaimResult",
           "SUPPORTED", "PARTIAL", "UNSUPPORTED", "CONTRADICTED"]
