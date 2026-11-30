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
"""

from __future__ import annotations

import importlib
import uuid
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager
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


def d3b_registry() -> Any:
    from haloflow.synthetic.composition import build_synthetic_registry

    return build_synthetic_registry(include_el1=True, include_el2=True, include_d3a=True,
                                    include_d3b=True)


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
               result: dict[str, Any] | None = None) -> dict[str, Any]:
    fields: dict[str, Any] = {"attempt_id": attempt_id, "worker": worker,
                              "lease_epoch": epoch, "found": found}
    if result is not None:
        fields["result"] = result
    return d.gw(install, "m05_av_reconciled", **fields)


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
            registry=d3b_registry(), catalog=d3b_catalog(),
            supported_schema_versions=d3b_supported(),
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
                   worker_id: str) -> str:
    """One run on a FRESH worker and runtime (a worker restart between runs); the payer
    object persists, so its receipts and submit count span restarts (P1)."""
    mod = recovery_module()
    async with worker_runtime(install) as (service, context):
        worker = mod.RecoveringVerificationWorker(service, payer, worker_id=worker_id)
        try:
            return str(await worker.run_question(context, ref, key))
        except e2.Crash:
            return "crashed"


class SimPayer:
    """FIXTURE: the scripted, deterministic simulated payer (the receipt oracle).

    `script[(operation_ref, n)]` (n = 1-based submit ordinal for that operation) is one of:
    `ok` (default: receipt, INT-02 answered result echoing the request's question key),
    `timeout_before_send` (no receipt; raises NotSent), `timeout_after_accept` (receipt;
    raises TimeoutError), `timeout_not_received` (no receipt; raises TimeoutError).
    A crash before the port is NOT a payer fault: B03 commits `dispatched` through the real
    claim/authorize gateways and never invokes submit (Codex 2026-11-30T02:33:39Z).
    `lookup_script` is consumed one entry per lookup (`unknown` forces an unknown answer);
    when it is exhausted lookup answers truthfully from the receipt log.
    `submits` counts every submit invocation; `receipts` maps accepted attempt ids to the
    result the payer produced; `lookups` lists every looked-up attempt id."""

    def __init__(self, script: dict[tuple[str, int], str] | None = None,
                 lookup_script: list[str] | None = None) -> None:
        self.script = dict(script or {})
        self.lookup_script = list(lookup_script or [])
        self.submits: list[str] = []
        self.receipts: dict[str, dict[str, Any]] = {}
        self.lookups: list[str] = []
        self._per_op: dict[str, int] = {}

    async def submit(self, attempt_id: str, request: Any) -> Any:
        self.submits.append(str(attempt_id))
        op = str(request["operation_ref"])
        self._per_op[op] = self._per_op.get(op, 0) + 1
        kind = self.script.get((op, self._per_op[op]), "ok")
        if kind == "timeout_before_send":
            raise recovery_module().NotSent()
        if kind == "timeout_not_received":
            raise TimeoutError()
        result = answered(str(request["question_key"]))
        self.receipts[str(attempt_id)] = result
        if kind == "timeout_after_accept":
            raise TimeoutError()
        assert kind == "ok", kind
        return dict(result)

    async def lookup(self, attempt_id: str) -> Any:
        self.lookups.append(str(attempt_id))
        if self.lookup_script:
            forced = self.lookup_script.pop(0)
            assert forced == "unknown", forced
            return {"found": "unknown"}
        if str(attempt_id) in self.receipts:
            return {"found": "received", "result": dict(self.receipts[str(attempt_id)])}
        return {"found": "not_received"}


MEMBERSHIP_OP: Final = d.MEMBERSHIP_OP
W1: Final = d.W1
W2: Final = d.W2
W3: Final = "worker-3"
