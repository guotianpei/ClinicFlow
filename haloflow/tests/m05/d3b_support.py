"""Appointment verification D3b test support (RED BY DESIGN until D3b source exists).

Governing: D3 architecture v2 (750fcbe9...) as amended by v2r1 (97594c3e...); D2 architecture
v2 (841317dc...); D3b test packet v1 (050647d7...), cleared for the first red slice (B01-B06,
B15) by Codex 2026-11-30T00:04:57Z (`codex_d3b-v1-test-plan-review.md`) with the four pins
recorded below. Builds on D3a (target 173, d0c015b). Synthetic only; no live connector, model
call or patient messaging.

CODEX PINS (2026-11-30T00:04:57Z), carried into every D3b slice
P1 Lookup has three outcomes: received(result) | not_received | unknown. The fixture payer
   keeps its receipts AND a separate count of submit invocations, and survives worker
   restarts (one payer object across fresh worker/runtime instances). unknown joins the
   unresolved attempt and never submits; a confirmed not_received allows a fresh attempt id;
   an accepted call whose response was lost reconciles by the ORIGINAL id with exactly one
   submit and one effect. Stale owners are fenced before any mutation. (Slice 1: B03-B06.)
P2 failed(transient) permits a fresh attempt id only when due, inside the deadline, and under
   a DURABLE retry budget that spans attempt ids: three retries = four attempts in total,
   never a fifth. With the deadline at T+90 the T+60 retry is allowed and the next (+300) is
   refused. Backoff [60, 300, 900] and the two-hour lead are configurable synthetic settings.
   (Slice 2: B08-B10.)
P3 access_denied is scoped to (tenant, payer connection, operation) and reuses the existing
   binding identity. Exercised for another question on that binding, a different binding and
   a different tenant; no credential substitution. resume clears a pause only, never a
   denial or a permission revocation. (Slice 2: B13; slice 3: B25.)
P4 T14's response_received and normalized are transaction-internal when committed atomically.
   B07 separates seeded-state/index coverage from a real two-session race at a transaction
   boundary. Partial results bind each accepted answer to an authorized question and the
   original context; unsolicited or mismatched answer keys are rejected. The exact status and
   evidence for each B29 variant are pinned before its slice. (Slices 2-3: B07, B16, B29.)

INTERFACE PINS (D3b red packet v1, section 2) - what the D3b source must provide:

Registry / catalogue
- `build_synthetic_registry(include_el1=True, include_el2=True, include_d3a=True,
  include_d3b=True)` and the same flag on `build_synthetic_catalog`; `include_d3b` without
  `include_d3a` is refused (ValueError). D3b units are numbered from t174; t174 is the
  additive recovery migration. The D3b target is measured at green and disclosed; the D3a
  units (t001..t173) are identical in both registries (asserted by B01). Production is
  unchanged.

Schema (t174, additive; no D3a column or state changes meaning)
- `m05_av_attempts` gains `retry_count integer NOT NULL DEFAULT 0`, `next_due_at
  timestamptz`, `failure_class text`, `failure_code text`, `reconcile_outcome text`,
  `answered_question_keys jsonb` (all NULL on existing rows except retry_count = 0).
- The `av_attempts_open` predicate is unchanged and still equals `av_states.UNRESOLVED`.
- The durable retry budget (P2) is keyed by the operation identity and spans attempt ids;
  its shape is disclosed at green and asserted behaviourally in slice 2.

Gateways (jsonb, runtime EXECUTE, timer workload attribution, schema_version 1, closed key
sets, statement keys `m05.verification.<name>` under the D3a worker capability). Every one is
fence-first (precedence visibility -> fence -> state), as D3a. Results are
`{"schema_version": 1, "outcome": ..., ...}`.
- `m05_av_acknowledge({attempt_id, worker, lease_epoch})` -> `acknowledged` |
  `already_acknowledged` | `not_dispatched` | `already_terminal` | `fenced`.
- `m05_av_receive({attempt_id, worker, lease_epoch, result})` (T14): `result` is the INT-02
  normalized result `{status: answered|partial|conditional|error, answers: [{question_key,
  finding, value, conditions?}], error?: {class, code}}` -> `settled` | `already_settled` |
  `result_conflict` | `result_invalid` | `not_dispatched` | `fenced`. One transaction:
  response_received -> normalized -> settled; evidence per answered key with lineage
  `av:<attempt_id>`, bound to the attempt's context revision.
- `m05_av_fail({attempt_id, worker, lease_epoch, failure_class, failure_code})` (T15/T16).
- `m05_av_begin_reconcile({attempt_id, worker, lease_epoch})` (T17) -> `reconciling` |
  `already_reconciling` | `not_dispatched` | `already_terminal` | `fenced`. Allowed from
  `dispatched` and `acknowledged` only.
- `m05_av_reconciled({attempt_id, worker, lease_epoch, found, result?})` (T18-T20):
  `found` received (with result) -> `settled`; not_received -> `failed` with reason
  `not_received`; unknown -> `reconciling` (the attempt stays open and joinable). Also
  `not_reconciling` | `already_terminal` | `fenced`. Each records `reconcile_outcome`
  (received | not_received | unknown) and appends audit kinds `reconcile_begun` (T17),
  `reconciled_not_received` (T19) and `reconcile_unknown` (T20). A settle records
  `answered_question_keys`.
- `m05_av_pause` / `m05_av_resume({operation_ref})` (slice 3).

Worker
- `haloflow.m05.av_recovery.RecoveringVerificationWorker(service, port, worker_id=...)` with
  `async run_question(context_factory, appointment_ref, question_key)`, over the D3a
  `AppointmentVerificationService` (whose key set gains the D3b names). The D3a
  `AppointmentVerificationWorker` is unchanged, so every D3a row stays a control.
- `haloflow.m05.av_recovery.NotSent`: the port raises it when the request never left
  (definite non-delivery).
- Port protocol: `submit(attempt_id, request)` returns an INT-02 result or raises `NotSent` /
  `TimeoutError`; `lookup(attempt_id)` returns `{"found": "received", "result": {...}}` |
  `{"found": "not_received"}` | `{"found": "unknown"}`.
- One run resolves at most one attempt id at the port. `run_question` outcomes:
  `settled` (submit or reconcile settled it); `not_sent` (failed(not_sent), zero receipts);
  `ambiguous` (timeout or other port failure after hand-off: the attempt stays
  `dispatched`, nothing is retried in that run); `not_received` (reconciled to
  failed(not_received)); `reconciling` (lookup unknown). A run that finds the attempt
  `dispatched`/`acknowledged` (its own after `already_dispatched`, or after a takeover)
  calls begin_reconcile then lookup, never submit; a run that finds it `reconciling`
  calls lookup again. A fresh attempt is claimed only after a terminal state (the next run).
  A run that finds the question answered after reassessment returns the D3a advisory
  `skip:adequate_evidence` and makes no port call.

Deviation from packet v1 section 2, accepted by Codex 2026-11-30T02:33:39Z: the scripted
payer used as the effect oracle is a TEST FIXTURE (`SimPayer` below), so the oracle is not
written by the implementation. The runnable synthetic payer (`m05/av_sim_payer.py`) remains
a D3b deliverable. Slice 1 has the fixture return INT-02 results directly; adapter
normalization is pinned with B29.

FIX v1r1 PINS (slice-1 REVISE, Codex 2026-11-30T03:14:30Z; design v1 13a1e491 as amended
by the v1r1 delta ebdc589e and Codex's review 2026-11-30T13:21:03Z). Rows B31-B40 in
test_d3b_fence_postgres.py.
- t179 (additive migrator): `m05_av_attempts` gains `submit_by timestamptz`,
  `send_transport text`, `send_guarantees jsonb` (array); a BEFORE UPDATE trigger REJECTS
  any change to them once set (it never sets them). `m05_av_test_hooks` gains the clock
  offset read by `av_now()` (= clock_timestamp() + offset); owner-only seam
  `m05_av_test_clock_offset(ms int8)`. av_now() is read only for the send-window decisions
  (submit_by, the begin_reconcile deferral, the absence rule); leases, evidence and every
  other timestamp keep clock_timestamp(), as D3a (green finding: an offset `v_now` stamped
  evidence in the future and D3a's advisory then ignored it).
- `m05_av_authorize_send({attempt_id, worker, lease_epoch, expected_context_revision,
  send_transport, send_guarantees})`: D3a authorize outcomes and precedence; on
  `authorized` it also binds submit_by = av_now() + SEND_WINDOW_S, send_transport and
  send_guarantees in the same transaction and returns `submit_by`. send_guarantees is a
  closed set (`deadline_at_acceptance`, `authoritative_absence`).
- `m05_av_begin_reconcile`: on a BOUND row while av_now() <= submit_by + SKEW_S ->
  `send_window_open`, no change, audit `reconcile_deferred`.
- `m05_av_reconciled` adds `send_transport` and `authoritative` (boolean) to its closed key
  sets. `not_received` becomes failed(not_received) only if the row is bound, holds both
  guarantees, the caller names the same transport with authoritative = true, and
  av_now() > submit_by + SKEW_S. Otherwise it is recorded exactly as `unknown` (outcome
  `reconciling`, reconcile_outcome `unknown`) plus audit `absence_not_authoritative` with
  versions.cause in {unbound, guarantee_missing, transport_changed, lookup_not_authoritative,
  window_open}, first match in that order. `received` settles whether or not the row is
  bound.
- Closed INT-02 settle (T14 and T18): top keys exactly {status, answers}; each answer keys
  {question_key, finding, value} plus optional conditions; value keys exactly {kind};
  kind and finding strings; conditions an array of 1-16 strings of 1-128 characters.
  Existing refusals keep their reasons (`shape` for status/answers, `answer_key` for a
  non-object answer, a non-string finding or a wrong/duplicate key); every other closed-shape
  refusal is reason `closed_shape` with `level` in {top, answer, value}. Audit versions of a
  refusal carry only reason (and level): no field names or values. The stored `result` is
  constructed from the validated fields; the digest is over that constructed form.
- Worker: `RecoveringVerificationWorker(service, port, worker_id=..., clock=...,
  before_submit=...)`. It calls authorize_send with the port's `transport_ref` and
  `guarantees`; after `authorized` it awaits `before_submit(attempt_id)` (if given), then
  calls the port only if clock() < submit_by, else returns `send_window_closed` (attempt
  left dispatched). The request carries `submit_by`. A begin_reconcile answer of
  `send_window_open` returns `in_flight` with no lookup. `reconciled` is called with the
  port's transport_ref and authoritative = ('authoritative_absence' in guarantees). A
  lookup whose `found` is not one of the three strings returns `reconciling` (no exception).

SLICE 2 PINS (B07-B14; pins v1 31bb53d2 accepted by Codex 2026-11-30T14:37:30Z with the
additions in `codex_d3b-slice2-interface-review.md`). Rows in test_d3b_classify_postgres.py.
- Settings (synthetic, configurable): `m05_av_settings.retry_backoff_s` [60, 300, 900],
  `max_retries` 3, `deadline_lead_s` 7200. Deadline = appointment start_at - lead.
- `m05_av_fail({attempt_id, worker, lease_epoch, failure_class, failure_code})` (T15/T16):
  fence-first; from dispatched, acknowledged or reconciling (a classified error recovered by
  lookup after a lost reply). Class in {transient, permanent, unsupported, access_denied,
  malformed, scope_mismatch}; code `^[a-z0-9_.-]{1,64}$`. -> `failed` with `retry`
  in {scheduled, refused}; replay of any failure on a failed row -> `already_failed` with no
  further effect (one staff item, budget consumed once). Sets failed(<class>),
  failure_class, failure_code, `failed_at` = av_now() (the anchored clock for retry
  arithmetic; audit/evidence times stay real); from reconciling also reconcile_outcome =
  received.
  transient: used = budget.used; if used < max_retries and failed_at + backoff[used] <=
  deadline -> next_due_at = failed_at + backoff[used] (attempt and budget), used + 1,
  retry scheduled. If used = max_retries -> exhausted (`budget`), next_due_at NULL (no
  fourth backoff element). If the candidate passes the deadline -> exhausted (`deadline`),
  next_due_at = the candidate. Refused retries create staff work.
  permanent, malformed, scope_mismatch: exhausted (reason = class), staff work.
  unsupported: route block (appointment_ref, context_revision, operation_ref) + staff work.
  access_denied: connection issue (payer_id, operation_ref) + staff work.
- `m05_av_retry_budget` keyed by the claim's operation_identity (spans attempt ids and
  restarts): used, next_due_at, exhausted, exhausted_reason. Read via `budget()` below.
- `m05_av_claim_v2` (same command and joins as D3a claim) refuses with NO row: retry_not_due
  (next_due_at > av_now()), retry_deadline_passed (a scheduled retry woken after the
  deadline), retry_exhausted, route_blocked, connection_issue. A shared BEFORE INSERT guard on
  m05_av_attempts raises RETRY_NOT_ELIGIBLE on the same conditions (D3a claim included).
  Competing claims and failure updates serialise on the appointment key row.
- `m05_av_authorize_send` also cancels (`cancelled`, reason connection_issue) a claimed
  attempt whose payer/operation gained a connection issue after the claim. The unchanged
  D3a `m05_av_authorize` cannot return that outcome, so a guard on the claimed ->
  dispatched transition raises CONNECTION_ISSUE and the attempt stays claimed (Codex
  14:53Z: the insertion guard cannot cover an already claimed attempt).
- `m05_av_staff_work` (work_id, appointment_ref, question_key, context_revision,
  attempt_id UNIQUE, reason, created_at, open); `m05_av_route_blocks`
  (appointment_ref, context_revision, operation_ref, attempt_id); `m05_av_connection_issues`
  (payer_id, operation_ref, attempt_id, created_at, cleared_at). Connection = the tenant
  schema + coverage payer_id + operation_ref: `av_routing` builds exactly one capability
  record per (payer, operation) (traced by B13).
- `m05_av_resume({operation_ref})` (existing restriction authority, kind `resume`): clears
  an earlier pause of that operation only; never a revocation or a connection issue.
- SLICE 2 r1 (Codex 2026-11-30T18:52:08Z, `codex_d3b-slice1-final-slice2-green-review.md`):
  t179 `m05_av_authorize_send` stays exactly as merged in #125 (template sha256 pinned
  below). A new versioned gateway `m05_av_authorize_send_v2` (after t181) has the same
  command, outcomes and binding, and additionally cancels a claimed attempt - `cancelled`
  with reason `connection_issue` or `retry_deadline_passed` (a retry whose deadline passed
  between claim and authorize: budget exhausted `deadline`, staff work for that attempt,
  once). The worker uses v2. The shared claimed -> dispatched guard covers every earlier
  caller (t179 and D3a authorize): it raises CONNECTION_ISSUE or RETRY_DEADLINE_PASSED and
  the attempt stays claimed.
  Settings are validated atomically at write (a BEFORE INSERT/UPDATE guard on
  m05_av_settings raising RETRY_SETTINGS_INVALID): retry_backoff_s an array of at least
  max_retries elements, every element a JSON number with 0 <= value <= 604800;
  max_retries 0..10. A refused write leaves the last valid settings.
  `build_synthetic_registry(..., include_d3b=True, include_d3b2=False)` is the slice-1
  baseline (target t180) from which a tenant upgrades to the full D3b registry.
- Worker: claim through claim_v2 (a refusal is returned as its outcome string); an INT-02
  `{status: error, error: {class, code}}` from submit or from a received lookup -> fail(class,
  code), never receive; a known class only, else fail(malformed, error_class); a result
  refused by receive as result_invalid -> fail(malformed, result_invalid). A fail run
  returns `failed:<class>`.
"""

from __future__ import annotations

import asyncio
import importlib
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any, Final

import d3a_support as d
import el2_support as e2
import m02_support
import sa_support as sa

UNRESOLVED: Final = d.UNRESOLVED
TERMINAL: Final = d.TERMINAL
RECOVERY_COLUMNS: Final = ("retry_count", "next_due_at", "failure_class", "failure_code",
                           "reconcile_outcome", "answered_question_keys")
FIRST_D3B_VERSION: Final = 174
ERROR_CLASSES: Final = ("transient", "permanent", "unsupported", "access_denied", "malformed",
                        "scope_mismatch")
BACKOFF_S: Final = (60, 300, 900)
MAX_RETRIES: Final = 3
DEADLINE_LEAD_S: Final = 7200
# FIX v1r1 (Codex 2026-11-30T13:21Z accepted 20/5/60 for the synthetic payer)
SEND_WINDOW_S: Final = 20
SKEW_S: Final = 5
SIM_TRANSPORT: Final = "sim.payer.v1"
GUARANTEES: Final = ("authoritative_absence", "deadline_at_acceptance")
BOUND_COLUMNS: Final = ("submit_by", "send_transport", "send_guarantees")
SENTINEL: Final = "D3B-RAW-SENTINEL-7f3a"


def d3b_registry() -> Any:
    from haloflow.synthetic.composition import build_synthetic_registry

    return build_synthetic_registry(include_el1=True, include_el2=True, include_d3a=True,
                                    include_d3b=True)


def d3b1_registry() -> Any:
    """The slice-1 baseline (t174..t180), as merged in #125."""
    from haloflow.synthetic.composition import build_synthetic_registry

    return build_synthetic_registry(include_el1=True, include_el2=True, include_d3a=True,
                                    include_d3b=True, include_d3b2=False)


T179_MERGED_SHA256: Final = "f0b3a47db289b4632aa14a30c4a36a7f70e134dd42a7bfde8e1df26c7ed95bf6"


def d3b_catalog() -> Any:
    from haloflow.synthetic.composition import build_synthetic_catalog

    return build_synthetic_catalog(include_el1=True, include_el2=True, include_d3a=True,
                                   include_d3b=True)


def unit_version(unit: Any) -> int:
    """The version number of a migration unit (`tNNN_...`)."""
    return int(str(unit.migration_id)[1:4])


def d3b_supported() -> frozenset[int]:
    """The D3b target, measured from the registry (disclosed at green)."""
    target = int(d3b_registry().target_version)
    assert target >= FIRST_D3B_VERSION, target
    return frozenset({target})


class D3BInstall(d.D3AInstall):
    """A synthetic tenant at the D3b target (S-I TEST + B5 + E1 + E2 + D3a + D3b)."""

    def require(self) -> None:
        if not self._attempted:
            self._attempted = True
            try:
                import sh2_support as sh2
                import si_support as si
                from staff_support import staff_manifest

                m02_support.provision_sync(self.ids, d3b_registry(), self.tenant,
                                           supported=d3b_supported(),
                                           manifest=staff_manifest())
                sa.admin(self, sa.SA_TEST_PROFILE_SQL.format(schema=self.schema))
                sa.admin(self, si.si_test_profile_sql().format(schema=self.schema))
                sh2.settings_raw(self, clinic_display_name=sh2.CLINIC, clinic_tz=e2.NY)
            except Exception as error:  # noqa: BLE001 - reported in each row's body
                self._error = error
        if self._error is not None:
            code = getattr(self._error, "reason_code", None)
            raise AssertionError(
                f"D3b test installation failed: {type(self._error).__name__}"
                + (f" ({code})" if code else "")
            ) from self._error


def module_install(request: Any, ids: m02_support.Identities,
                   reset: Callable[[tuple[str, str]], None], label: str) -> Iterator[D3BInstall]:
    tenant = m02_support.tenant_for(f"{request.module.__name__}:{label}")
    reset(tenant)
    try:
        yield D3BInstall(ids, tenant)
    finally:
        reset(tenant)


class D3B1Install(D3BInstall):
    """A synthetic tenant provisioned at the slice-1 baseline (t180), for upgrade rows."""

    def require(self) -> None:
        if not self._attempted:
            self._attempted = True
            try:
                import sh2_support as sh2
                import si_support as si
                from staff_support import staff_manifest

                registry = d3b1_registry()
                m02_support.provision_sync(self.ids, registry, self.tenant,
                                           supported=frozenset({int(registry.target_version)}),
                                           manifest=staff_manifest())
                sa.admin(self, sa.SA_TEST_PROFILE_SQL.format(schema=self.schema))
                sa.admin(self, si.si_test_profile_sql().format(schema=self.schema))
                sh2.settings_raw(self, clinic_display_name=sh2.CLINIC, clinic_tz=e2.NY)
            except Exception as error:  # noqa: BLE001 - reported in each row's body
                self._error = error
        if self._error is not None:
            raise AssertionError(f"D3b slice-1 baseline installation failed: "
                                 f"{type(self._error).__name__}") from self._error


def module_install_baseline(request: Any, ids: m02_support.Identities,
                            reset: Callable[[tuple[str, str]], None],
                            label: str) -> Iterator[D3B1Install]:
    tenant = m02_support.tenant_for(f"{request.module.__name__}:{label}")
    reset(tenant)
    try:
        yield D3B1Install(ids, tenant)
    finally:
        reset(tenant)


def upgrade_to_d3b(install: sa.SAInstall) -> None:
    """Apply the D3b registry to a tenant provisioned at the D3a target (B01)."""
    import asyncio

    from staff_support import staff_manifest

    from haloflow.m01.provisioning import TenantMigrationRunner

    runner = TenantMigrationRunner(m02_support._connection_factory(  # noqa: SLF001
        install.ids.logins[sa.MIGRATOR]), d3b_registry(), manifest=staff_manifest())
    asyncio.run(runner.apply(tenant_id=install.tenant_id, schema_key=install.schema))


# --- D3b gateway wrappers ------------------------------------------------------------------


def acknowledge(install: d.D3AInstall, attempt_id: str, worker: str,
                epoch: int) -> dict[str, Any]:
    return d.gw(install, "m05_av_acknowledge", attempt_id=attempt_id, worker=worker,
                lease_epoch=epoch)


def receive(install: d.D3AInstall, attempt_id: str, worker: str, epoch: int,
            result: dict[str, Any]) -> dict[str, Any]:
    return d.gw(install, "m05_av_receive", attempt_id=attempt_id, worker=worker,
                lease_epoch=epoch, result=result)


def begin_reconcile(install: d.D3AInstall, attempt_id: str, worker: str,
                    epoch: int) -> dict[str, Any]:
    return d.gw(install, "m05_av_begin_reconcile", attempt_id=attempt_id, worker=worker,
                lease_epoch=epoch)


def reconciled(install: d.D3AInstall, attempt_id: str, worker: str, epoch: int, found: str,
               result: dict[str, Any] | None = None, *, send_transport: str | None = None,
               authoritative: bool = True) -> dict[str, Any]:
    """T18-T20. FIX v1r1 A.4: the caller names the transport it looked up through and
    whether that lookup is authoritative for absence (closed key set)."""
    fields: dict[str, Any] = {"attempt_id": attempt_id, "worker": worker,
                              "lease_epoch": epoch, "found": found,
                              "send_transport": send_transport or SIM_TRANSPORT,
                              "authoritative": authoritative}
    if result is not None:
        fields["result"] = result
    return d.gw(install, "m05_av_reconciled", **fields)


def authorize_send(install: d.D3AInstall, attempt_id: str, worker: str, epoch: int,
                   context_revision: int, *, send_transport: str | None = None,
                   send_guarantees: tuple[str, ...] = GUARANTEES) -> dict[str, Any]:
    """FIX v1r1 A.1 (t179): D3a authorize semantics plus, atomically on `authorized`, the
    sender binding (submit_by = av_now() + SEND_WINDOW_S, send_transport, send_guarantees).
    `authorized` results carry `submit_by` (ISO-8601 UTC)."""
    return d.gw(install, "m05_av_authorize_send", attempt_id=attempt_id, worker=worker,
                lease_epoch=epoch, expected_context_revision=context_revision,
                send_transport=send_transport or SIM_TRANSPORT,
                send_guarantees=list(send_guarantees))


def fail(install: d.D3AInstall, attempt_id: str, worker: str, epoch: int, failure_class: str,
         failure_code: str = "sim_code") -> dict[str, Any]:
    return d.gw(install, "m05_av_fail", attempt_id=attempt_id, worker=worker,
                lease_epoch=epoch, failure_class=failure_class, failure_code=failure_code)


def authorize_send_v2(install: d.D3AInstall, attempt_id: str, worker: str, epoch: int,
                      context_revision: int) -> dict[str, Any]:
    return d.gw(install, "m05_av_authorize_send_v2", attempt_id=attempt_id, worker=worker,
                lease_epoch=epoch, expected_context_revision=context_revision,
                send_transport=SIM_TRANSPORT, send_guarantees=list(GUARANTEES))


SETTINGS_COLUMNS: Final = ("retry_backoff_s", "max_retries", "deadline_lead_s")


def retry_settings(install: d.D3AInstall) -> dict[str, Any]:
    got = d.q(install, "SELECT retry_backoff_s, max_retries, deadline_lead_s"
              " FROM {s}.m05_av_settings")
    assert len(got) == 1, got
    return dict(zip(SETTINGS_COLUMNS, got[0], strict=True))


def claim_v2(install: d.D3AInstall, ref: str, key: str, rev: int, worker: str, *,
             operation_ref: str = d.MEMBERSHIP_OP,
             request_digest: str = "0" * 64) -> dict[str, Any]:
    return d.gw(install, "m05_av_claim_v2", appointment_ref=ref, question_key=key,
                context_revision=rev, operation_ref=operation_ref,
                request_digest=request_digest, worker=worker)


def resume(install: d.D3AInstall, operation_ref: str) -> dict[str, Any]:
    return d.gw(install, "m05_av_resume", operation_ref=operation_ref)


def revoke(install: d.D3AInstall, permission: str) -> dict[str, Any]:
    return d.gw(install, "m05_av_restrict", operation_ref=permission, kind="revocation")


BUDGET_COLUMNS: Final = ("used", "next_due_at", "exhausted", "exhausted_reason")


def budget(install: d.D3AInstall, ref: str) -> dict[str, Any]:
    """The durable retry budget of the appointment's (single) operation identity."""
    got = d.q(install, "SELECT b.used, b.next_due_at, b.exhausted, b.exhausted_reason"
              " FROM {s}.m05_av_retry_budget AS b WHERE b.operation_identity IN"
              " (SELECT a.operation_identity FROM {s}.m05_av_attempts AS a"
              "   WHERE a.appointment_ref = %s)", (ref,))
    assert len(got) == 1, got
    return dict(zip(BUDGET_COLUMNS, got[0], strict=True))


def failure(install: d.D3AInstall, attempt_id: str) -> dict[str, Any]:
    cols = ("state", "reason", "failure_class", "failure_code", "failed_at", "next_due_at",
            "reconcile_outcome")
    got = d.q(install, "SELECT " + ", ".join(cols) + " FROM {s}.m05_av_attempts"
              " WHERE attempt_id = %s", (attempt_id,))
    assert len(got) == 1, got
    return dict(zip(cols, got[0], strict=True))


def staff_work(install: d.D3AInstall, ref: str) -> list[tuple[Any, ...]]:
    """(attempt_id, reason, open) in creation order."""
    return d.q(install, "SELECT attempt_id::text, reason, open FROM {s}.m05_av_staff_work"
               " WHERE appointment_ref = %s ORDER BY created_at, work_id", (ref,))


def connection_issues(install: d.D3AInstall) -> list[tuple[Any, ...]]:
    """(payer_id, operation_ref, attempt_id, cleared_at)."""
    return d.q(install, "SELECT payer_id, operation_ref, attempt_id::text, cleared_at"
               " FROM {s}.m05_av_connection_issues ORDER BY created_at")


def route_blocks(install: d.D3AInstall, ref: str) -> list[tuple[Any, ...]]:
    """(context_revision, operation_ref, attempt_id)."""
    return d.q(install, "SELECT context_revision, operation_ref, attempt_id::text"
               " FROM {s}.m05_av_route_blocks WHERE appointment_ref = %s", (ref,))


def set_db_offset(install: d.D3AInstall, seconds: float) -> None:
    """TEST seam (owner-only, FIX v1r1 C): the D3b gateways read av_now() =
    clock_timestamp() + this offset. The D3a gateways are untouched; no deadline is ever
    rewritten."""
    d.q(install, "SELECT {s}.m05_av_test_clock_offset(%s)", (round(seconds * 1000),))


def advance(install: d.D3AInstall, payer: SimPayer, seconds: float) -> None:
    """Move database time and the fixture clock's database time together."""
    payer.clock.db_offset += seconds
    set_db_offset(install, payer.clock.db_offset)


def binding(install: d.D3AInstall, attempt_id: str) -> dict[str, Any]:
    got = d.q(install, "SELECT submit_by, send_transport, send_guarantees"
              " FROM {s}.m05_av_attempts WHERE attempt_id = %s", (attempt_id,))
    assert len(got) == 1, got
    return dict(zip(BOUND_COLUMNS, got[0], strict=True))


def audit_rows(install: d.D3AInstall, attempt_id: str) -> list[tuple[str, Any]]:
    """(kind, versions) in order."""
    return [(str(r[0]), r[1]) for r in d.q(install, "SELECT kind, versions FROM"
                                           " {s}.m05_av_audit WHERE attempt_id = %s"
                                           " ORDER BY seq", (attempt_id,))]


def mentions(install: d.D3AInstall, needle: str) -> list[str]:
    """Tables among attempts, audit, evidence and alerts whose rows contain `needle`."""
    found = []
    for table in ("m05_av_attempts", "m05_av_audit", "m05_av_evidence", "m05_av_alerts"):
        got = d.q(install, "SELECT count(*) FROM {s}." + table
                  + " AS t WHERE pg_catalog.to_jsonb(t)::text LIKE %s", (f"%{needle}%",))
        if int(got[0][0]):
            found.append(table)
    return found


def answered(question_key: str, kind: str = "active") -> dict[str, Any]:
    """An INT-02 `answered` result for one question."""
    return {"status": "answered",
            "answers": [{"question_key": question_key, "finding": kind,
                         "value": {"kind": kind}}]}


# --- reads -----------------------------------------------------------------------------------


def attempts_of(install: d.D3AInstall, ref: str) -> list[tuple[Any, ...]]:
    """(attempt_id, state, reason, owner, lease_epoch) in creation order."""
    return d.q(install, "SELECT attempt_id::text, state, reason, owner, lease_epoch"
               " FROM {s}.m05_av_attempts WHERE appointment_ref = %s"
               " ORDER BY created_at, attempt_id", (ref,))


def recovery(install: d.D3AInstall, attempt_id: str) -> dict[str, Any]:
    cols = ", ".join(RECOVERY_COLUMNS)
    got = d.q(install, f"SELECT {cols} FROM {{s}}.m05_av_attempts WHERE attempt_id = %s",
              (attempt_id,))
    assert len(got) == 1, got
    return dict(zip(RECOVERY_COLUMNS, got[0], strict=True))


def evidence_for(install: d.D3AInstall, attempt_id: str) -> list[tuple[Any, ...]]:
    """(question_key, context_revision, content) of evidence written for an attempt."""
    return d.q(install, "SELECT question_key, context_revision, content"
               " FROM {s}.m05_av_evidence WHERE lineage_key = %s ORDER BY seq",
               (f"av:{attempt_id}",))


def audit_kinds(install: d.D3AInstall, attempt_id: str) -> list[str]:
    return [str(r[0]) for r in d.q(install, "SELECT kind FROM {s}.m05_av_audit"
                                   " WHERE attempt_id = %s ORDER BY seq", (attempt_id,))]


def index_states(install: d.D3AInstall) -> set[str]:
    """The literal state names in the `av_attempts_open` predicate."""
    import re

    got = d.q(install, "SELECT pg_get_indexdef(i.indexrelid) FROM pg_index i"
              " JOIN pg_class c ON c.oid = i.indexrelid JOIN pg_namespace n"
              " ON n.oid = c.relnamespace WHERE n.nspname = %s AND c.relname ="
              " 'av_attempts_open'", (install.schema,))
    assert len(got) == 1, got
    return set(re.findall(r"'([a-z_]+)'", str(got[0][0])))


# --- worker ----------------------------------------------------------------------------------


def recovery_module() -> Any:
    return importlib.import_module("haloflow.m05.av_recovery")


@asynccontextmanager
async def worker_runtime(install: d.D3AInstall) -> AsyncIterator[tuple[Any, Any]]:
    """As `d3a_support.worker_runtime`, on the D3b registry, catalogue and target."""
    from uuid import NAMESPACE_URL, uuid5

    import service_support as sv

    from haloflow.m01.activation import ActivationPolicy
    from haloflow.m01.context import CorrelationSource, Principal, PrincipalKind, TrustedSource
    from haloflow.m01.control_store import PsycopgControlStore
    from haloflow.m01.pool import TenantPool
    from haloflow.m01.runtime import TenantRuntimeDependencies, compose_tenant_runtime
    from haloflow.m02.observation import EventFoundation
    from haloflow.m05.av_statements import WORKER_CAPABILITY
    from haloflow.m05.av_worker import AppointmentVerificationService

    caps = frozenset({WORKER_CAPABILITY})
    pool = TenantPool(install.ids.logins[sa.RUNTIME], min_size=1, max_size=3)
    await pool.open()
    try:
        rt = compose_tenant_runtime(
            TenantRuntimeDependencies(
                pool=pool, control_store=PsycopgControlStore(pool),
                migrator_connect=sv._factory(install.ids.logins[sa.MIGRATOR]),
                provisioner_connect=sv._factory(install.ids.logins["haloflow_provisioner"])),
            # D3c-1 (disclosed, additive): an install that composes its own registry (the
            # E3a precedent) runs its worker on it; the D3b tenants are unchanged
            registry=(install.runtime_registry() if hasattr(install, "runtime_registry")
                      else d3b_registry()),
            catalog=(install.runtime_catalog() if hasattr(install, "runtime_catalog")
                     else d3b_catalog()),
            supported_schema_versions=(frozenset({int(install.runtime_target)})
                                       if hasattr(install, "runtime_target")
                                       else d3b_supported()),
            activation_policy=ActivationPolicy.ENFORCE)

        async def context() -> Any:
            return await rt.resolver.resolve(
                principal=Principal(kind=PrincipalKind.WORKLOAD, id=sa.W_TIMER,
                                    auth_method="test",
                                    authorized_tenant_ids=frozenset({install.tenant[0]}),
                                    capabilities=caps),
                tenant_hint=install.tenant[0], purpose="operations", capabilities=caps,
                source=TrustedSource.WORKER,
                execution_id=uuid5(NAMESPACE_URL, f"haloflow-test:d3b:{uuid.uuid4()}"),
                correlation_id=uuid.uuid4(),
                correlation_source=CorrelationSource.TRUSTED_INFRASTRUCTURE)

        yield AppointmentVerificationService(EventFoundation(rt.gateway,
                                                             producer_service=sa.PRODUCER)), \
            context
    finally:
        await pool.close()


async def run_once(install: d.D3AInstall, payer: SimPayer, ref: str, key: str,
                   worker_id: str, *,
                   before_submit: Callable[[str], Awaitable[None]] | None = None) -> str:
    """One run on a FRESH worker and runtime (a worker restart between runs); the payer
    object persists, so its receipts and submit count span restarts (P1).

    FIX v1r1: the worker reads the fixture clock's database time (`clock=`), and
    `before_submit` (TEST seam) is awaited after `authorized` is committed and before the
    worker's deadline check and `port.submit` (B31/B32)."""
    mod = recovery_module()
    async with worker_runtime(install) as (service, context):
        worker = mod.RecoveringVerificationWorker(service, payer, worker_id=worker_id,
                                                  clock=payer.clock.worker_now,
                                                  before_submit=before_submit)
        try:
            return str(await worker.run_question(context, ref, key))
        except e2.Crash:
            return "crashed"


class FixtureClock:
    """FIXTURE time. `db_offset` mirrors the database test offset (set together by
    `advance`); the payer may run `payer_skew` seconds ahead of (+) or behind (-) the
    database, within SKEW_S (skew is defined relative to the database, Codex 13:21Z).
    `payer_pinned`, when set, fixes the payer's clock to an absolute instant (B39)."""

    def __init__(self) -> None:
        self.db_offset = 0.0
        self.payer_skew = 0.0
        self.payer_pinned: datetime | None = None

    def worker_now(self) -> datetime:
        return datetime.now(UTC) + timedelta(seconds=self.db_offset)

    def payer_now(self) -> datetime:
        if self.payer_pinned is not None:
            return self.payer_pinned
        return datetime.now(UTC) + timedelta(seconds=self.db_offset + self.payer_skew)


class SimPayer:
    """FIXTURE: the scripted, deterministic simulated payer (the receipt oracle).

    `script[(operation_ref, n)]` (n = 1-based submit ordinal for that operation) is one of:
    `ok` (default: receipt, INT-02 answered result echoing the request's question key),
    `timeout_before_send` (no receipt; raises NotSent), `timeout_after_accept` (receipt;
    raises TimeoutError), `timeout_not_received` (no receipt; raises TimeoutError).
    A crash before the port is NOT a payer fault: B03 commits `dispatched` through the real
    claim/authorize gateways and never invokes submit (Codex 2026-11-30T02:33:39Z).
    `lookup_script` is consumed one entry per lookup (`unknown` forces an unknown answer; a
    dict is returned as-is, B38); when it is exhausted lookup answers truthfully from the
    receipt log.
    `submits` counts every submit invocation; `receipts` maps accepted attempt ids to the
    result the payer produced; `lookups` lists every looked-up attempt id.

    SLICE 2: `transient`, `permanent`, `unsupported`, `access_denied`, `scope_mismatch` are
    accepted (a durable receipt) and answered `{status: error, error: {class, code:
    sim_<class>}}`; `malformed` is accepted and answered with a result the closed INT-02
    validation refuses; `<kind>_reply_lost` records the same receipt and raises TimeoutError.
    `requests` keeps every accepted request (B13: no credential, same transport).

    FIX v1r1 (Codex 2026-11-30T13:21Z):
    - declares `transport_ref` and `guarantees` (the port side of the sender binding);
    - with `deadline_at_acceptance`, the deadline check and the receipt write happen under
      ONE lock, against the payer's clock: a request whose `submit_by` is missing or has
      passed is refused (NotSent, no receipt); equality is accepted;
    - `lookup` takes the same lock, so an absence answer observes every acceptance that
      preceded it;
    - `before_accept` (TEST seam) is awaited immediately before the locked check (B32b)."""

    def __init__(self, script: dict[tuple[str, int], str] | None = None,
                 lookup_script: list[Any] | None = None, *,
                 clock: FixtureClock | None = None, transport_ref: str | None = None,
                 guarantees: tuple[str, ...] = GUARANTEES) -> None:
        self.script = dict(script or {})
        self.lookup_script = list(lookup_script or [])
        self.submits: list[str] = []
        self.receipts: dict[str, dict[str, Any]] = {}
        self.refused: list[str] = []
        self.requests: list[tuple[str, dict[str, Any]]] = []
        self.lookups: list[str] = []
        self.clock = clock or FixtureClock()
        self.transport_ref = transport_ref or SIM_TRANSPORT
        self.guarantees = frozenset(guarantees)
        self.before_accept: Callable[[str], Awaitable[None]] | None = None
        self._per_op: dict[str, int] = {}
        self._lock = asyncio.Lock()

    async def submit(self, attempt_id: str, request: Any) -> Any:
        self.submits.append(str(attempt_id))
        op = str(request["operation_ref"])
        self._per_op[op] = self._per_op.get(op, 0) + 1
        kind = self.script.get((op, self._per_op[op]), "ok")
        if kind == "timeout_before_send":
            raise recovery_module().NotSent()
        if self.before_accept is not None:
            await self.before_accept(str(attempt_id))
        async with self._lock:
            if "deadline_at_acceptance" in self.guarantees:
                raw = request.get("submit_by") if isinstance(request, dict) else None
                if not isinstance(raw, str) or self.clock.payer_now() > _instant(raw):
                    self.refused.append(str(attempt_id))
                    raise recovery_module().NotSent()
            if kind == "timeout_not_received":
                raise TimeoutError()
            self.requests.append((str(attempt_id), dict(request)))
            base = kind.removesuffix("_reply_lost")
            if base in ERROR_CLASSES and base != "malformed":
                result = {"status": "error", "error": {"class": base, "code": f"sim_{base}"}}
            elif base == "malformed":
                result = {**answered(str(request["question_key"])), "raw": "unexpected"}
            else:
                result = answered(str(request["question_key"]))
            self.receipts[str(attempt_id)] = result
        if kind == "timeout_after_accept" or kind.endswith("_reply_lost"):
            raise TimeoutError()
        assert kind == "ok" or kind in ERROR_CLASSES, kind
        return dict(result)

    async def lookup(self, attempt_id: str) -> Any:
        async with self._lock:
            self.lookups.append(str(attempt_id))
            if self.lookup_script:
                forced = self.lookup_script.pop(0)
                if isinstance(forced, dict):
                    return forced
                assert forced == "unknown", forced
                return {"found": "unknown"}
            if str(attempt_id) in self.receipts:
                return {"found": "received", "result": dict(self.receipts[str(attempt_id)])}
            return {"found": "not_received"}


def _instant(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


MEMBERSHIP_OP: Final = d.MEMBERSHIP_OP
W1: Final = d.W1
W2: Final = d.W2
W3: Final = "worker-3"
