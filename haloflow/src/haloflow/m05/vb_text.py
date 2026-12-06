"""VB1 synthetic DRAFT wording (v1r5 section 8): read-back-only confirmation, the pending text
with the clinic's configured callback time, and the staff text for `may_land_late` items.

SYNTHETIC DRAFT ONLY: none of this wording is approved patient-facing or staff-facing text.
Approval of real wording is an owner decision before any live use (holds: no live calls).

CP0 skeleton: every function raises `NotImplementedError('VB1 skeleton')`.
"""

from __future__ import annotations

from typing import Final

from haloflow.m05.vb_contract import Appointment

SKELETON: Final = "VB1 skeleton"
DRAFT_LABEL: Final = "SYNTHETIC DRAFT"


def confirmation_text(read_back: Appointment, time_zone: str) -> str:
    """R10: built from the READ-BACK record only (display fields included), never the request."""
    raise NotImplementedError(SKELETON)


def pending_text(callback_text: str | None) -> str:
    """PENDING_STAFF: the configured callback time only when configured (T25), and only after
    the item has committed (the caller guarantees the order)."""
    raise NotImplementedError(SKELETON)


def temporarily_unavailable_text() -> str:
    """No promise, no time, no booking claim (v1r5 5.4)."""
    raise NotImplementedError(SKELETON)


def staff_item_text(reason: str, *, may_land_late: bool, appointment_ref: str | None) -> str:
    """Staff-facing item text; `may_land_late` says a write may still appear in the EMR."""
    raise NotImplementedError(SKELETON)
