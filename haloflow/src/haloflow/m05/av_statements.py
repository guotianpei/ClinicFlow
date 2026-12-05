"""Appointment verification D3a/D3b statement keys (synthetic; `include_d3a` / `include_d3b`).

One capability, held only by the appointment-verification worker's timer-workload context.
Not activation-protected (the E2 worker keys precedent).
"""

from __future__ import annotations

from types import MappingProxyType
from typing import Final

from haloflow.m01.statements import StatementDefinitions, StatementMode

WORKER_CAPABILITY: Final = "m05.verification.worker"
_FUNCTIONS: Final = ("context_sync", "evidence_append", "inputs", "publish", "advise", "claim",
                     "authorize", "complete", "fail_not_sent", "take_over", "restrict",
                     "questions", "snapshot", "backfill", "services_put")
KEYS: Final = MappingProxyType({name: f"m05.verification.{name}" for name in _FUNCTIONS})
# D3b (behind `include_d3b`): the recovery transitions T13, T14, T17-T20 and authorize_send
# (D3a authorize plus the durable sender binding), same capability.
_D3B_FUNCTIONS: Final = ("acknowledge", "receive", "begin_reconcile", "reconciled",
                         "authorize_send",
                         # slice 2 (t182..t184): classified failure, eligible claim, resume
                         "fail", "claim_v2", "resume", "authorize_send_v2",
                         # slice 3 (t187..t190): route-derived bound claim, settle v2, scope
                         # budget (the worker v3 keys; t176/t178/t182 stay for their pins)
                         "claim_v3", "receive_v2", "reconciled_v2", "fail_v2")
D3B_KEYS: Final = MappingProxyType({name: f"m05.verification.{name}" for name in _D3B_FUNCTIONS})
ALL_KEYS: Final = MappingProxyType({**KEYS, **D3B_KEYS})
DUE_V2_KEY: Final = "m05.eligibility.due_v2"
DISPATCH_V2_KEY: Final = "m05.eligibility.dispatch_v2"

D3A_STATEMENTS: Final[StatementDefinitions] = MappingProxyType({
    **{KEYS[name]: (StatementMode.WRITE, WORKER_CAPABILITY,
                    f"SELECT m05_av_{name}(%(command)s)") for name in _FUNCTIONS},
    DUE_V2_KEY: (StatementMode.WRITE, "m05.eligibility.worker",
                 "SELECT m05_el_due_v2(%(command)s)"),
    DISPATCH_V2_KEY: (StatementMode.WRITE, "m05.eligibility.worker",
                      "SELECT m05_el_dispatch_v2(%(command)s)"),
})

D3B_STATEMENTS: Final[StatementDefinitions] = MappingProxyType({
    D3B_KEYS[name]: (StatementMode.WRITE, WORKER_CAPABILITY, f"SELECT m05_av_{name}(%(command)s)")
    for name in _D3B_FUNCTIONS})

# D3c-1 (behind `include_d3c`): the publisher's two keys under the publish capability (held
# only by the appointment-verification publisher's workload context, beside the worker and
# append capabilities), the review tick under the worker capability, and the staff keys
# under `m05.staff` (an authorised staff actor context).
PUBLISH_CAPABILITY: Final = "m05.verification.publish"
STAFF_CAPABILITY: Final = "m05.staff"
PUBLISH_V2_KEY: Final = "m05.verification.publish_v2"
CREATE_ITEM_KEY: Final = "m05.verification.create_item"
REVIEW_TICK_KEY: Final = "m05.verification.review_tick"
STAFF_KEYS: Final = MappingProxyType({
    "prepare": "m05.staff.av_prepare", "apply": "m05.staff.av_apply",
    "packet": "m05.staff.av_packet", "indicator": "m05.staff.av_indicator"})
D3C_STATEMENTS: Final[StatementDefinitions] = MappingProxyType({
    PUBLISH_V2_KEY: (StatementMode.WRITE, PUBLISH_CAPABILITY,
                     "SELECT m05_av_publish_v2(%(command)s)"),
    CREATE_ITEM_KEY: (StatementMode.WRITE, PUBLISH_CAPABILITY,
                      "SELECT m05_create_item_v4(%(command)s)"),
    REVIEW_TICK_KEY: (StatementMode.WRITE, WORKER_CAPABILITY,
                      "SELECT m05_av_review_tick(%(command)s)"),
    STAFF_KEYS["prepare"]: (StatementMode.WRITE, STAFF_CAPABILITY,
                            "SELECT m05_av_staff_prepare(%(command)s)"),
    STAFF_KEYS["apply"]: (StatementMode.WRITE, STAFF_CAPABILITY,
                          "SELECT m05_av_staff_apply(%(command)s)"),
    STAFF_KEYS["packet"]: (StatementMode.READ, STAFF_CAPABILITY,
                           "SELECT m05_av_packet(%(command)s)"),
    STAFF_KEYS["indicator"]: (StatementMode.READ, STAFF_CAPABILITY,
                              "SELECT m05_av_indicator(%(command)s)"),
})
# OD-D3C1-4: the E3b staff action keys (capability = key) re-bound to the D3c-aware v5 gateways.
D3C_REBOUND: Final[StatementDefinitions] = MappingProxyType({
    "m05.followup.prepare": (StatementMode.WRITE, "m05.followup.prepare",
                             "SELECT m05_prepare_action_v5(%(command)s)"),
    "m05.followup.apply": (StatementMode.WRITE, "m05.followup.apply",
                           "SELECT m05_apply_action_v5(%(command)s)"),
})

# D3c-2 (behind `include_d3c2`): ingest under the publish capability, claim / settle under the
# worker capability, the documents READ and the document review under `m05.staff`.
INGEST_KEY: Final = "m05.verification.document_ingest"
EXTRACT_CLAIM_KEY: Final = "m05.verification.extract_claim"
EXTRACT_SETTLE_KEY: Final = "m05.verification.extract_settle"
DOCUMENTS_KEY: Final = "m05.verification.documents"
DOCUMENT_REVIEW_KEY: Final = "m05.verification.document_review"
D3C2_STATEMENTS: Final[StatementDefinitions] = MappingProxyType({
    INGEST_KEY: (StatementMode.WRITE, PUBLISH_CAPABILITY,
                 "SELECT m05_av_document_ingest(%(command)s)"),
    EXTRACT_CLAIM_KEY: (StatementMode.WRITE, WORKER_CAPABILITY,
                        "SELECT m05_av_extract_claim(%(command)s)"),
    EXTRACT_SETTLE_KEY: (StatementMode.WRITE, WORKER_CAPABILITY,
                         "SELECT m05_av_extract_settle(%(command)s)"),
    DOCUMENTS_KEY: (StatementMode.READ, STAFF_CAPABILITY,
                    "SELECT m05_av_documents_read(%(command)s)"),
    DOCUMENT_REVIEW_KEY: (StatementMode.WRITE, STAFF_CAPABILITY,
                          "SELECT m05_av_document_review(%(command)s)"),
})

# D3c-3 (behind `include_d3c3`): the simulated CGM eMDs import under the publish capability
# (the D3c-1 / D3c-2 ingest precedent).
EMR_IMPORT_KEY: Final = "m05.verification.emr_import"
D3C3_STATEMENTS: Final[StatementDefinitions] = MappingProxyType({
    EMR_IMPORT_KEY: (StatementMode.WRITE, PUBLISH_CAPABILITY,
                     "SELECT m05_av_emr_import(%(command)s)"),
})
