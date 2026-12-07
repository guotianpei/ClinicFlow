"""VB1 synthetic DRAFT wording (v1r5 section 8): read-back-only confirmation, the pending text
with the clinic's configured callback time, and the staff text for `may_land_late` items.

SYNTHETIC DRAFT ONLY: none of this wording is approved patient-facing or staff-facing text.
Approval of real wording is an owner decision before any live use (holds: no live calls).

Frozen CP0 v1r3 contract (Codex CP0 v1r2 R6): every stored op response `text` equals, byte for
byte, the pinned synthetic text for its branch and callback state in the test-owned table
`tests/m05/vb1_support.py::expected_text` (OP_BOOKED: the read-back confirmation sentence plus
the callback sentence exactly when `callback` is set; PENDING_STAFF: the not-booked sentence plus
the callback promise with the configured callback text, or the no-time promise when none is
configured; F-fail (ii) DECLINED / ABANDONED and retryable (iv): no promise).

CP0 skeleton: every function raises `NotImplementedError('VB1 skeleton')`.
"""

from __future__ import annotations

from typing import Final

from haloflow.m05.vb_contract import Appointment

SKELETON: Final = "VB1 skeleton"
DRAFT_LABEL: Final = "SYNTHETIC DRAFT"

#: v1r6 A2 fixed draft texts for the retryable F-fail (iv) responses (Codex ALIGN, section 6
#: item 10; real wording stays with the owner before live use)
CONFLICT_RETRY_TEXT: Final = "That time was just taken. I can look for other times."
REJECTED_RETRY_TEXT: Final = "I couldn't book that time. I can look for other times."
#: v1r6 A2 F-ok `confirmation` object: read-back fields only (R10), keys in this order;
#: `start_local` is RFC 3339 local wall time with the read-back instant's own offset
CONFIRMATION_KEYS: Final = ("appointment_ref", "start_local", "time_zone", "provider_display",
                            "location_display")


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
