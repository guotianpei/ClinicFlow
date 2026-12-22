"""Connected booking P1a (vbc): the pure contract, pinned. SYNTHETIC ONLY, no database.

These rows pass at red by design: `vbc_contract` holds only constants and the two pure functions
`client_op_id` and `end_kind_for_report`, and the red packet freezes them here so a later change
fails a test.

- K1 `client_op_id`: an independent known-answer vector (computed with `openssl dgst -sha256` over
  the 24-byte material `vapi-call-0001` 0x1f `tc-book-1`); the separator is part of the material
  (no concatenation collision); the value fits VB1's accepted form (a JSON string of 1-128
  characters, `vb_units.py` table CHECK and `_BOOK_INTENT_BODY`) and is ASCII.
- K2 `end_kind_for_report`: exactly two reasons map to `done`; every other value, an unknown value
  and none map to `disconnect`.
- K3 the completion predicates and the state, pause-point and tool tables are the exact sets the
  design (v1r3 section 2b) fixes.
- K4 MISMATCH_TEXT is the approved BUDGET_TEXT wording (F3), and the request budget ends inside
  one recovery lease (F1: WAIT_POLL_S < BUDGET_S < LEASE_S).
- K5 (v1r23, Codex 57805b99 F2 / ALIGN 571a1558) NO_OFFERS_TEXT, the stored reply of an empty
  offer generation, is exactly the pinned literal and differs from every other fixed reply (the
  unavailable, latest, holding, budget and ended texts), so an empty availability can never be
  answered with another branch's wording. The literal is the lead's recommendation A, PENDING
  OWNER APPROVAL (`claude_owner-question-no-open-times-wording-2026-12-22.md`); the package does
  not freeze until the owner approves it (a different approved wording changes this row only).
  v1r24: the owner chose option A ("option A, plus provide the earliest availability").
- K6 (v1r24, C2-E1/E2, Codex ALIGN 6e6e9254) EARLIEST_WINDOW_DAYS is 90 and inside VB1's accepted
  window 1..400 and longer than VB1's default 14; EARLIEST_LEAD is "earliest"; EARLIEST_LEAD_TEXT
  is the pinned literal, differs from every other fixed reply and, composed after NO_OFFERS_TEXT,
  never starts a reply with "Option ". The window and lead wording are PENDING OWNER CONFIRMATION
  (`claude_owner-question-earliest-availability-2026-12-22.md`); a confirmed different value
  changes this row only. K3 pins the new `between_searches` pause point.
"""

from __future__ import annotations

import hashlib
import re

import pytest

from haloflow.m05 import vbc_contract as k

K1_PCID = "vapi-call-0001"
K1_TCID = "tc-book-1"
#: openssl dgst -sha256 of b"vapi-call-0001\x1ftc-book-1" (24 bytes), recorded 2026-12-18:
#: 93992a7ba3e82b2c7d34e5998e08a4e89099d68e88d014e6b7f36a47b1a90588
K1_EXPECTED = "vbc-93992a7ba3e82b2c7d34e5998e08a4e89099d68e"


def test_vbc_k1_client_op_id_known_answer_vector() -> None:
    assert k.client_op_id(K1_PCID, K1_TCID) == K1_EXPECTED


def test_vbc_k1_vector_matches_its_recorded_material() -> None:
    """Guards the literal: the recorded hex is sha256 of exactly the 24-byte material."""
    material = K1_PCID.encode() + b"\x1f" + K1_TCID.encode()
    assert len(material) == 24
    assert "vbc-" + hashlib.sha256(material).hexdigest()[:40] == K1_EXPECTED


def test_vbc_k1_separator_prevents_concatenation_collisions() -> None:
    assert k.client_op_id("ab", "c") != k.client_op_id("a", "bc")
    assert k.client_op_id("call", "tc") != k.client_op_id("tc", "call")


def test_vbc_k1_deterministic_and_distinct_per_tool_call() -> None:
    assert k.client_op_id(K1_PCID, K1_TCID) == k.client_op_id(K1_PCID, K1_TCID)
    assert k.client_op_id(K1_PCID, "tc-book-2") != k.client_op_id(K1_PCID, K1_TCID)
    assert k.client_op_id("vapi-call-0002", K1_TCID) != k.client_op_id(K1_PCID, K1_TCID)


@pytest.mark.parametrize("pcid,tcid", [(K1_PCID, K1_TCID), ("x" * 512, "y" * 512),
                                       ("appel-é", "日本")])
def test_vbc_k1_value_fits_vb1_accepted_form(pcid: str, tcid: str) -> None:
    out = k.client_op_id(pcid, tcid)
    assert re.fullmatch(r"vbc-[0-9a-f]{40}", out), out
    assert 1 <= len(out) <= 128 and out.isascii()


@pytest.mark.parametrize("reason", sorted(k.REPORT_DONE_REASONS))
def test_vbc_k2_done_reasons(reason: str) -> None:
    assert k.end_kind_for_report(reason) == "done"


@pytest.mark.parametrize("reason", [None, "", "silence-timed-out", "customer-did-not-answer",
                                    "pipeline-error", "Customer-Ended-Call", "customer-ended-call ",
                                    "assistant-forwarded-call", "unknown-new-reason"])
def test_vbc_k2_every_other_reason_is_disconnect(reason: str | None) -> None:
    assert k.end_kind_for_report(reason) == "disconnect"


def test_vbc_k2_done_reason_table_is_exact() -> None:
    assert frozenset({"customer-ended-call", "assistant-ended-call"}) == k.REPORT_DONE_REASONS


def test_vbc_k3_completion_predicates_are_exact() -> None:
    assert frozenset({"HANDOFF"}) == k.HANDOFF_DONE
    assert frozenset({"END_RECORDED", "SESSION_ENDED", "HANDOFF", "BOOKED"}) == k.END_DONE
    for not_done in ("HANDOFF_QUEUED", "TEMPORARILY_UNAVAILABLE", "SESSION_CLOSED", "REFUSED"):
        assert not_done not in k.HANDOFF_DONE and not_done not in k.END_DONE


def test_vbc_k3_state_tool_and_pause_tables_are_exact() -> None:
    assert k.BINDING_STATES == ("BOUND", "ENDING", "ENDED")
    assert k.LEDGER_STATES == ("CLAIMED", "DONE", "RECOVERY_PENDING", "RECOVERED")
    assert k.TOOLS == ("lookup", "verify", "availability", "book", "decline", "handoff")
    assert k.ALLOWED_EVENTS == ("tool-calls", "status-update", "end-of-call-report")
    assert k.PAUSE_POINTS == ("before_claim", "after_claim", "between_searches", "after_effect",
                              "after_recovery_pending", "after_handoff_return",
                              "before_end_begin")


def test_vbc_k4_mismatch_text_reuses_the_approved_budget_wording() -> None:
    """F3: the payload-mismatch reply introduces no new patient-facing wording."""
    assert k.MISMATCH_TEXT == k.BUDGET_TEXT == "Sorry, I need a moment; please ask me again."
    assert k.MISMATCH_TEXT != k.HOLDING_TEXT
    assert "MISMATCH_TEXT" in k.__all__


def test_vbc_k4_request_budget_ends_inside_one_recovery_lease() -> None:
    """F1: a WAIT on a RECOVERY_PENDING row whose recovery lease is live exhausts the request
    budget (injected clock) before that lease expires, so the ledger rows can observe the holding
    reply and then, after the lease, an eligible retry."""
    assert (k.WAIT_POLL_S, k.BUDGET_S, k.LEASE_S) == (0.25, 15.0, 30)
    assert k.WAIT_POLL_S < k.BUDGET_S < k.LEASE_S


#: PENDING OWNER APPROVAL (lead recommendation A); see the module docstring, K5.
K5_NO_OFFERS: str = "I don't see any open times for that visit in the next two weeks."


def test_vbc_k5_no_offers_text_is_the_pinned_literal_and_distinct() -> None:
    """K5: the empty-generation reply is pinned and is no other branch's wording."""
    from haloflow.m05 import vb_text

    assert k.NO_OFFERS_TEXT == K5_NO_OFFERS
    assert "NO_OFFERS_TEXT" in k.__all__
    others = {vb_text.temporarily_unavailable_text(), vb_text.ENDED_TEXT, k.LATEST_TEXT,
              k.HOLDING_TEXT, k.BUDGET_TEXT, k.ENDED_TEXT, k.MISMATCH_TEXT}
    assert k.NO_OFFERS_TEXT not in others
    assert not k.NO_OFFERS_TEXT.startswith("Option ")


#: PENDING OWNER CONFIRMATION (lead recommendation); see the module docstring, K6.
K6_WINDOW_DAYS: int = 90
K6_LEAD_TEXT: str = "The earliest open time is"


def test_vbc_k6_earliest_window_and_lead_are_pinned() -> None:
    """K6: the second search's window and the earliest-option lead are pinned and distinct."""
    from haloflow.m05 import vb_text

    assert k.EARLIEST_WINDOW_DAYS == K6_WINDOW_DAYS
    assert type(k.EARLIEST_WINDOW_DAYS) is int and 14 < k.EARLIEST_WINDOW_DAYS <= 400
    assert k.EARLIEST_LEAD == "earliest"
    assert k.EARLIEST_LEAD_TEXT == K6_LEAD_TEXT
    for name in ("EARLIEST_WINDOW_DAYS", "EARLIEST_LEAD", "EARLIEST_LEAD_TEXT"):
        assert name in k.__all__
    others = {vb_text.temporarily_unavailable_text(), vb_text.ENDED_TEXT, k.LATEST_TEXT,
              k.HOLDING_TEXT, k.BUDGET_TEXT, k.ENDED_TEXT, k.MISMATCH_TEXT, k.NO_OFFERS_TEXT}
    assert k.EARLIEST_LEAD_TEXT not in others
    composed = f"{k.NO_OFFERS_TEXT} {k.EARLIEST_LEAD_TEXT} Option 1: x."
    assert composed.startswith(k.NO_OFFERS_TEXT + " ") and not composed.startswith("Option ")
