"""Voice booking V1 (VB1): the frozen gateway COMMAND contract. SYNTHETIC ONLY. CP0.

Codex CP0 review F1 (relay d141b50c): every gateway is called with actual ids, a valid worker
and lease, so a refusal can only mean scope. This module freezes, for each of the eighteen
`m05_vb_<name>(p_command jsonb) RETURNS jsonb` gateways, the exact command keys. The
orchestrator (CP2+) and the tests build commands from the same table.

Identity:
- REQUEST-path gateways carry `auth` = {"token_sha256", "line_id"}; the gateway derives the
  clinic from the line (R1) and never trusts a body clinic.
- WORKER-path gateways carry `clinic_id` and `worker_id` (internal workers run per clinic).
- Every command carries `now` (ISO-8601 UTC, the service clock; leases derive from it).
- Gateways that insert items also carry `attempt` (1-based). B2 and the finalizers (F-ok,
  F-unres) retry in place with attempts 1, 2, 3 on BOTH the request path and recovery (R shares
  the `_Resolver` B2/finalizer code). LP-finish is called once per observation claim with
  attempt 1; a retry is a later LP-claim, and the observation's `attempts` counter (set by the
  claim) carries the history and drives the backoff. H2 is called once with attempt 1 from the
  request path and once per candidate from SW handoff; SW abandon calls with attempt 1 per
  candidate. The stateless item-fault seam compares `attempt` with `m05_vb_test_hooks` (Codex
  CP0 F3).

Scope refusal (one specified error for every out-of-scope or unknown id; foreign and unknown
are indistinguishable): SQLSTATE `P0002`, message `VB_NOT_FOUND`. A refused call changes no row.
LR relationship (v1r2, Codex CP0 v1r1 R5): LR is refused with the same P0002 VB_NOT_FOUND when
`session_id` is not the session of `op_id` (another session of the same clinic, or a foreign
session), or when `worker_id` is not the op's `origin_worker`.

Targets of the recovery / sweep / late-claim gateways are OPTIONAL: null selects the next
eligible candidate in `clinic_id` only; a given id must belong to `clinic_id` or the call is
refused. LP-claim's result carries `aged_pending`: the clinic's PENDING observations received
more than LATE_PENDING_AGED_SECONDS before `now` (the `vb_late_pending_aged` health metric).
Stale-lease refusal (L, observation lease check, B2, F-ok, F-unres, LP-finish): SQLSTATE
`P0003`, message `VB_STALE_LEASE`.
"""

from __future__ import annotations

from types import MappingProxyType
from typing import Final

NOT_FOUND_SQLSTATE: Final = "P0002"
NOT_FOUND_MESSAGE: Final = "VB_NOT_FOUND"
#: CP2: request-path authentication refusals, raised in this order, each matched by its exact
#: (SQLSTATE, message) pair (Codex CP2 design review, pin 3)
AUTH_REFUSALS: Final = MappingProxyType({
    ("P0002", "VB_UNAUTHENTICATED"): (401, "UNAUTHENTICATED"),
    ("P0002", "VB_UNKNOWN_LINE"): (401, "UNKNOWN_LINE"),
    ("P0002", "VB_LINE_NOT_PERMITTED"): (403, "LINE_NOT_PERMITTED"),
    ("P0002", "VB_CLINIC_MISMATCH"): (403, "CLINIC_MISMATCH"),
    ("P0002", "VB_NOT_FOUND"): (404, "SESSION_NOT_FOUND"),
})
MALFORMED_MESSAGE: Final = "VB_COMMAND_MALFORMED"
ITEM_FAULT_MESSAGE: Final = "VB_ITEM_FAULT"
STALE_LEASE_SQLSTATE: Final = "P0003"
STALE_LEASE_MESSAGE: Final = "VB_STALE_LEASE"

REQUEST_PATH: Final = ("m05_vb_session_open", "m05_vb_verify_record", "m05_vb_offer_mint",
                       "m05_vb_book_intent", "m05_vb_handoff_request", "m05_vb_session_end")

#: gateway -> exact top-level command keys (order is documentation only)
COMMAND_KEYS: Final = MappingProxyType({
    "m05_vb_session_open": ("auth", "now", "provider_call_id", "body_clinic_id"),
    # result.kind in CANDIDATES | UNKNOWN_CALLER | SHARED_PHONE | VERIFIED | VERIFY_FAILED |
    # VERIFY_DECLINED | NEW_PATIENT; patient_ref set for VERIFIED only
    # CP2 AMENDMENT (Codex ALIGN 74ddd8a8; keys unchanged, result kinds additive):
    # - LOOKUP {kind}: the read-only scope check before any adapter call; writes nothing (not
    #   even last_activity_at). CP5 amendment L1 (Codex ALIGN): it reads the session row
    #   WITHOUT the row lock (advisory; B1 rechecks under its lock); every other kind keeps it;
    # - CANDIDATES {kind, patient_ref, verify_digest}: the SINGLE lookup candidate, stored as an
    #   UNVERIFIED hint with verify_digest = sha256("vb1-v1" US session_id US patient_ref US dob)
    #   (US = 0x1f; null when the search returned no DOB);
    # - DOB_CHECK {kind, digest}: SYNTHETIC VERIFIER FIXTURE, not a verification policy; the
    #   gateway compares digests under the lock: equal on an OPEN session with a hint -> VERIFIED
    #   (patient_ref = the hint), otherwise verification_failed is committed;
    # - VERIFIED {kind, patient_ref}: the trusted internal result (direct-gateway contract); the
    #   HTTP verifier never produces it from untrusted input.
    # Reason kinds commit the handoff reason only (H1 effect); items and PENDING_STAFF are H2's.
    # The result carries the internal scope (clinic, binding, rules, callback_text, status,
    # patient_ref, pending, done, active_op_id); it is never forwarded in a reply or logged.
    "m05_vb_verify_record": ("auth", "now", "session_id", "result"),
    # offers: [{handle_sha256, slot_ref, provider_id, department_id, location_id, start_utc,
    # end_utc, time_zone}] minted for the session's verified patient
    "m05_vb_offer_mint": ("auth", "now", "session_id", "visit_type_id", "offers"),
    "m05_vb_book_intent": ("auth", "now", "session_id", "client_op_id", "handle_sha256",
                           "canonical", "digest", "worker_id"),
    "m05_vb_lease_check": ("clinic_id", "now", "op_id", "worker_id"),
    # normalised: {kind: BOOKED|CONFLICT|REJECTED|UNKNOWN, appointment_ref}
    "m05_vb_book_record": ("clinic_id", "now", "op_id", "worker_id", "attempt", "normalised"),
    # readback: {appointment_ref, start_utc, time_zone, provider_display, location_display}
    "m05_vb_book_finalize_ok": ("clinic_id", "now", "op_id", "worker_id", "attempt",
                                "readback"),
    # cause: write_unconfirmed_none_found | write_unconfirmed_ambiguous (from INTENT / UNKNOWN)
    # | write_unconfirmed_readback (from WRITTEN). CP5 correction: temporarily_unavailable is
    # transient and never stored (v1r5 5.4), so the gateway refuses it as malformed (P0001)
    "m05_vb_book_finalize_unresolved": ("clinic_id", "now", "op_id", "worker_id", "attempt",
                                        "cause"),
    "m05_vb_handoff_request": ("auth", "now", "session_id", "reason"),
    "m05_vb_handoff_process": ("clinic_id", "now", "session_id", "worker_id", "attempt"),
    "m05_vb_session_end": ("auth", "now", "session_id", "kind"),
    "m05_vb_recover_claim": ("clinic_id", "now", "op_id", "worker_id"),
    # the six aligned LR keys (Codex CP0 section 6 item 7) plus now
    "m05_vb_late_receive": ("clinic_id", "session_id", "op_id", "worker_id", "kind",
                            "appointment_ref", "now"),
    "m05_vb_late_claim": ("clinic_id", "now", "obs_id", "worker_id"),
    "m05_vb_late_lease_check": ("clinic_id", "now", "obs_id", "worker_id"),
    "m05_vb_late_finish": ("clinic_id", "now", "obs_id", "worker_id", "attempt", "evidence"),
    "m05_vb_sweep_abandon": ("clinic_id", "now", "session_id", "worker_id", "attempt"),
    "m05_vb_sweep_handoff": ("clinic_id", "now", "session_id", "worker_id", "attempt"),
})

#: gateways whose transaction may insert an item (each calls `vb_item_fault` first)
#: (handoff items are created by H2 `handoff_process`, never by verify_record / H1; F-ok
#: inserts items for all pending reasons, v1r5 5.2 - added in v1r2, Codex CP0 v1r1 R1;
#: sweep_abandon inserts none by its precondition but keeps the seam call)
ITEM_INSERTING: Final = ("m05_vb_book_record", "m05_vb_book_finalize_ok",
                         "m05_vb_book_finalize_unresolved", "m05_vb_handoff_process",
                         "m05_vb_late_finish", "m05_vb_sweep_abandon", "m05_vb_sweep_handoff")
assert all("attempt" in COMMAND_KEYS[g] for g in ITEM_INSERTING)

__all__ = ["AUTH_REFUSALS", "COMMAND_KEYS", "ITEM_FAULT_MESSAGE", "ITEM_INSERTING",
           "MALFORMED_MESSAGE", "NOT_FOUND_MESSAGE",
           "NOT_FOUND_SQLSTATE", "REQUEST_PATH", "STALE_LEASE_MESSAGE",
           "STALE_LEASE_SQLSTATE"]
