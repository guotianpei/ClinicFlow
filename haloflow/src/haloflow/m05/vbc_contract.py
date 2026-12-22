"""Connected booking P1a (vbc): pure constants, types and functions. SYNTHETIC / TEST ONLY.

Governing: design `claude_connected-booking-p1-design-v1r3-2026-12-18.md` (C1-C3, C4s) and the
P1a interface contract (`claude_vbc-p1a-red-plan-2026-12-18.md`). Nothing here has behaviour
beyond the two pure functions `end_kind_for_report` and `client_op_id`.
"""

from __future__ import annotations

import hashlib
from typing import Final

# --- listener (C1) -------------------------------------------------------------------------------

ROUTE: Final = "/vbc/v1/vapi"
MAX_BODY: Final = 65536
WINDOW_MS: Final = 300_000
BUDGET_S: Final = 15.0
LEASE_S: Final = 30
WAIT_POLL_S: Final = 0.25

ALLOWED_EVENTS: Final = ("tool-calls", "status-update", "end-of-call-report")
TOOLS: Final = ("lookup", "verify", "availability", "book", "decline", "handoff")

# --- states (C2 binding, C3 ledger) --------------------------------------------------------------

BINDING_STATES: Final = ("BOUND", "ENDING", "ENDED")
LEDGER_STATES: Final = ("CLAIMED", "DONE", "RECOVERY_PENDING", "RECOVERED")

# --- completion predicates (section 2b) ----------------------------------------------------------

#: a VB1 `handoff(staff_request)` reply kind that proves every reason has a committed item
HANDOFF_DONE: Final = frozenset({"HANDOFF"})
#: a VB1 `end(kind)` reply kind that proves the end committed
END_DONE: Final = frozenset({"END_RECORDED", "SESSION_ENDED", "HANDOFF", "BOOKED"})

#: the closed table of end-of-call-report reasons that map to VB1 end kind `done`
REPORT_DONE_REASONS: Final = frozenset({"customer-ended-call", "assistant-ended-call"})


def end_kind_for_report(reason: str | None) -> str:
    """The VB1 end kind for an end-of-call-report `endedReason`: `done` for the two reasons in
    REPORT_DONE_REASONS, `disconnect` for every other value, an unknown value or none."""
    return "done" if reason in REPORT_DONE_REASONS else "disconnect"


# --- the pinned client_op_id derivation (C2 `book`) ----------------------------------------------
#
# VB1 accepts a `client_op_id` that is a JSON string with char_length 1..128
# (vb_units.py `_BOOK_INTENT_BODY` type and length check; table CHECK on
# m05_vb_operations.client_op_id) and places it in the ASCII canonical request. The derived
# value is "vbc-" plus 40 lowercase hex characters: 44 ASCII characters.

CLIENT_OP_PREFIX: Final = "vbc-"
CLIENT_OP_HEX: Final = 40
_SEP: Final = "\x1f"


def client_op_id(provider_call_id: str, tool_call_id: str) -> str:
    """The fixed VB1 `client_op_id` of one vbc book tool call."""
    material = (provider_call_id + _SEP + tool_call_id).encode("utf-8")
    return CLIENT_OP_PREFIX + hashlib.sha256(material).hexdigest()[:CLIENT_OP_HEX]


# --- Translator pause seam (tests only; `pause=None` in production) ------------------------------
#
# `Translator(..., pause=p)` awaits `p(name)` at exactly these named points. A test pause may hold
# there, or raise to simulate a worker death there.

PAUSE_POINTS: Final = (
    # bind/attach committed for a tool call, m05_vbc_claim not yet called
    "before_claim",
    # m05_vbc_claim committed EXECUTE (binding lock released), the VB1 call not yet made
    "after_claim",
    # availability only (v1r24 C2-E1): VB1's FIRST offers reply was OFFERS with no offer, the
    # second (EARLIEST_WINDOW_DAYS) offers call not yet made
    "between_searches",
    # the LAST VB1 call of the execution RETURNED (its effects committed), m05_vbc_finish /
    # _publish_offers not yet called (after the second search when there is one: C2-E6)
    "after_effect",
    # claim moved an expired CLAIMED row to RECOVERY_PENDING, VB1 handoff not yet called
    "after_recovery_pending",
    # the recovery VB1 handoff RETURNED (any kind) or raised, neither m05_vbc_recovered nor
    # m05_vbc_recovery_attempt yet called
    "after_handoff_return",
    # bind committed for an end signal, m05_vbc_end_begin not yet called
    "before_end_begin",
)

# --- fixed texts ---------------------------------------------------------------------------------

HOLDING_TEXT: Final = "One moment please, I'm still checking."
BUDGET_TEXT: Final = "Sorry, I need a moment; please ask me again."
ENDED_TEXT: Final = "This call has ended."
LATEST_TEXT: Final = "Please choose from the latest options."
#: The stored reply of an availability whose VB1 reply is OFFERS with NO offer (VB1's genuine
#: empty availability over its default 14-day window): `m05_vbc_publish_offers` stores it as the
#: reply of the empty generation (shared contract in `tests/m05/vbc_support.py`). PATIENT-FACING
#: WORDING PENDING OWNER APPROVAL (`claude_owner-question-no-open-times-wording-2026-12-22.md`,
#: lead recommendation A); the package is not frozen until the owner has approved this literal.
NO_OFFERS_TEXT: Final = "I don't see any open times for that visit in the next two weeks."
#: v1r24 C2-E1..E6 (Codex ALIGN 6e6e9254; owner decision "option A, plus provide the earliest
#: availability"): when VB1's first offers reply is OFFERS with no offer, the Translator makes
#: exactly ONE more VB1 offers call with this window (days); the earliest offer it returns is
#: published alone as one bookable option with the lead `EARLIEST_LEAD`, and the gateway
#: composes NO_OFFERS_TEXT + " " + EARLIEST_LEAD_TEXT + " Option {n}: {display_text}.".
#: EARLIEST_WINDOW_DAYS and EARLIEST_LEAD_TEXT are PENDING OWNER CONFIRMATION
#: (`claude_owner-question-earliest-availability-2026-12-22.md`); no freeze before she confirms.
EARLIEST_WINDOW_DAYS: Final = 90
EARLIEST_LEAD_TEXT: Final = "The earliest open time is"
#: the `lead` member value of `m05_vbc_publish_offers` for the earliest-availability publication
EARLIEST_LEAD: Final = "earliest"
#: The Translator's model-facing reply when `m05_vbc_claim` raises VBC_PAYLOAD_MISMATCH (the same
#: toolCallId with another tool name or other arguments). It REUSES the approved BUDGET_TEXT
#: wording, so no new patient-facing wording is introduced; a re-ask from the model carries a new
#: toolCallId. It is never the stored reply of the row: no VB1 call is made, and the stored row is
#: unchanged.
MISMATCH_TEXT: Final = BUDGET_TEXT

# --- SQL error messages (P0001 unless noted) -----------------------------------------------------

VBC_BINDING_CONFLICT: Final = "VBC_BINDING_CONFLICT"
VBC_NOT_COMPLETE: Final = "VBC_NOT_COMPLETE"
VBC_PAYLOAD_MISMATCH: Final = "VBC_PAYLOAD_MISMATCH"
VBC_NOT_FOUND: Final = "VBC_NOT_FOUND"            # SQLSTATE P0002
VBC_FENCED: Final = "VBC_FENCED"                  # a returned status, never raised
VBC_SKELETON: Final = "VBC skeleton"

SQLSTATE: Final = {VBC_BINDING_CONFLICT: "P0001", VBC_NOT_COMPLETE: "P0001",
                   VBC_PAYLOAD_MISMATCH: "P0001", VBC_NOT_FOUND: "P0002",
                   VBC_SKELETON: "P0001"}

__all__ = ["ALLOWED_EVENTS", "BINDING_STATES", "BUDGET_S", "BUDGET_TEXT", "CLIENT_OP_HEX",
           "CLIENT_OP_PREFIX", "EARLIEST_LEAD", "EARLIEST_LEAD_TEXT", "EARLIEST_WINDOW_DAYS",
           "END_DONE", "ENDED_TEXT", "HANDOFF_DONE", "HOLDING_TEXT",
           "LATEST_TEXT", "LEASE_S", "LEDGER_STATES", "MAX_BODY", "MISMATCH_TEXT",
           "NO_OFFERS_TEXT", "PAUSE_POINTS",
           "REPORT_DONE_REASONS", "ROUTE",
           "SQLSTATE", "TOOLS", "VBC_BINDING_CONFLICT", "VBC_FENCED", "VBC_NOT_COMPLETE",
           "VBC_NOT_FOUND", "VBC_PAYLOAD_MISMATCH", "VBC_SKELETON", "WAIT_POLL_S", "WINDOW_MS",
           "client_op_id", "end_kind_for_report"]
