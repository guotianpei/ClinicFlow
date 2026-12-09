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

CP0 skeleton: every function raised `NotImplementedError('VB1 skeleton')`. CP5 implements
`confirmation_text` and `staff_item_text` (design claude_vb1-cp5-design-v1r1 sections 7-8).
"""

from __future__ import annotations

from typing import Final
from zoneinfo import ZoneInfo

from haloflow.m05.vb_contract import Appointment

SKELETON: Final = "VB1 skeleton"
DRAFT_LABEL: Final = "SYNTHETIC DRAFT"

#: v1r6 A2 fixed draft texts for the retryable F-fail (iv) responses (Codex ALIGN, section 6
#: item 10; real wording stays with the owner before live use)
CONFLICT_RETRY_TEXT: Final = "That time was just taken. I can look for other times."
REJECTED_RETRY_TEXT: Final = "I couldn't book that time. I can look for other times."
#: v1r6 A2 not-booked sentence of the non-retryable F-fail branches (CP4: (i), (ii), (iii));
#: the same bytes as the test-owned pinned table
NOT_BOOKED_TEXT: Final = "I couldn't book that time."
#: v1r6 A2 F-ok `confirmation` object: read-back fields only (R10), keys in this order;
#: `start_local` is RFC 3339 local wall time with the read-back instant's own offset
CONFIRMATION_KEYS: Final = ("appointment_ref", "start_local", "time_zone", "provider_display",
                            "location_display")


#: CP5 (design claude_vb1-cp5-design-v1r1 sections 7-8): the F-ok and F-unres synthetic
#: sentences; the same bytes as the test-owned pinned table. The F-ok gateway generates its text
#: from these constants as SQL literals at build time (vb_units).
BOOKED_SENTENCE: Final = "You're booked with {provider} at {location}, {day} at {time}."
BOOKED_CALLBACK_SENTENCE: Final = "A staff member will also call you back {callback}."
UNRESOLVED_TEXT: Final = "I couldn't confirm whether that time was booked."
#: English day and month words, independent of the process locale (PostgreSQL's plain, non-TM
#: `Day` / `Month` to_char patterns are English too)
DAY_NAMES: Final = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday",
                    "Sunday")
MONTH_NAMES: Final = ("January", "February", "March", "April", "May", "June", "July", "August",
                      "September", "October", "November", "December")


def confirmation_text(read_back: Appointment, time_zone: str) -> str:
    """R10: built from the READ-BACK record only (display fields included), never the request.
    The wall time is the read-back instant in `time_zone` (the binding's zone of the read-back
    department); the base sentence equals the F-ok gateway's text without a callback."""
    local = read_back.start_utc.astimezone(ZoneInfo(time_zone))
    day = f"{DAY_NAMES[local.weekday()]} {MONTH_NAMES[local.month - 1]} {local.day}"
    return BOOKED_SENTENCE.format(provider=read_back.provider_display,
                                  location=read_back.location_display, day=day,
                                  time=f"{local.hour:02d}:{local.minute:02d}")


#: CP2 synthetic draft sentences (the same bytes the test-owned table pins for op responses)
CALLBACK_SENTENCE: Final = "A staff member will call you back {callback}."
NO_TIME_SENTENCE: Final = "A staff member will call you back."
UNAVAILABLE_TEXT: Final = "Sorry, I can't complete that right now. Please try again shortly."
VERIFY_PROMPT_TEXT: Final = "Please confirm your date of birth."
NOT_VERIFIED_TEXT: Final = "I need to confirm who you are first."
VERIFIED_TEXT: Final = "Thank you, you're confirmed."
ENDED_TEXT: Final = "Thank you for calling. Goodbye."
QUEUED_TEXT: Final = "I've noted your request."


def pending_text(callback_text: str | None) -> str:
    """PENDING_STAFF: the configured callback time only when configured (T25), and only after
    the item has committed (the caller guarantees the order)."""
    if callback_text is None:
        return NO_TIME_SENTENCE
    return CALLBACK_SENTENCE.format(callback=callback_text)


def temporarily_unavailable_text() -> str:
    """No promise, no time, no booking claim (v1r5 5.4)."""
    return UNAVAILABLE_TEXT


#: CP5 (v1r5 5.5, R19; design v1r1 section 7): the staff sentence of a `may_land_late` item. The
#: same sentence for every unresolved cause; no reference value ever enters it.
STAFF_MAY_LAND_LATE_TEXT: Final = ("booking unconfirmed; an appointment may still appear in the"
                                   " EMR; check before rebooking")
STAFF_FOLLOW_UP_TEXT: Final = "staff follow-up requested"


def staff_item_text(reason: str, *, may_land_late: bool, appointment_ref: str | None) -> str:
    """Staff-facing item text; `may_land_late` says a write may still appear in the EMR. The
    reason and the appointment reference are item fields, never part of the sentence."""
    del reason, appointment_ref  # carried by the item row, not by the text
    return STAFF_MAY_LAND_LATE_TEXT if may_land_late else STAFF_FOLLOW_UP_TEXT
