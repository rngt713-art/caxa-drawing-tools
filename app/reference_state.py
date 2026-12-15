"""Strict three-state CAXA relation reference parsing."""

from __future__ import annotations

from enum import Enum
import math
from typing import Any


class ReferenceState(str, Enum):
    OWNER = "owner"
    BORROW = "borrow"
    UNKNOWN = "unknown"


def parse_reference_state(raw: Any) -> ReferenceState:
    """Strictly parse a CAXA relation reference flag into three states."""
    if isinstance(raw, ReferenceState):
        return raw
    if raw is None:
        return ReferenceState.UNKNOWN
    if isinstance(raw, bool):
        return ReferenceState.BORROW if raw else ReferenceState.OWNER
    if isinstance(raw, int):
        if raw == 0:
            return ReferenceState.OWNER
        if raw == 1:
            return ReferenceState.BORROW
        return ReferenceState.UNKNOWN
    if isinstance(raw, float):
        if not math.isfinite(raw):
            return ReferenceState.UNKNOWN
        if raw == 0.0:
            return ReferenceState.OWNER
        if raw == 1.0:
            return ReferenceState.BORROW
        return ReferenceState.UNKNOWN
    if isinstance(raw, str):
        text = raw.strip().casefold()
        if not text:
            return ReferenceState.UNKNOWN
        if text in ("false", "no", "n", "0", "否", "owner"):
            return ReferenceState.OWNER
        if text in ("true", "yes", "y", "1", "是", "borrow"):
            return ReferenceState.BORROW
        return ReferenceState.UNKNOWN
    return ReferenceState.UNKNOWN


def parse_optional_bool(raw: Any) -> bool | None:
    """Convert strict ReferenceState to bool or None when unknown."""
    state = parse_reference_state(raw)
    if state == ReferenceState.OWNER:
        return False
    if state == ReferenceState.BORROW:
        return True
    return None
