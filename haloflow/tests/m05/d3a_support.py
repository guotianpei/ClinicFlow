"""Appointment verification D3a test support (RED BY DESIGN until D3a source exists).

Governing: requirements v1.4 (e16585e8...); D3 architecture v2 (750fcbe9...) amended by v2r1
(97594c3e...); D3a test packet v1 (5a93c10a...) and v1r1 delta (c65f2222...), cleared for red
tests by Codex 2026-11-29T03:39Z with the fixture interpretations recorded below; D2
architecture v2 (841317dc...). Builds on E2 (target 117). Synthetic only; no live connector,
model call or patient messaging.

INTERFACE PINS (D3a red packet v1, section 2) - what the D3a source must provide:

Registry / catalogue
- `build_synthetic_registry(include_el1=True, include_el2=True, include_d3a=True)` and the
  same flag on `build_synthetic_catalog`; `include_d3a` without `include_el2` is refused
  (ValueError). The D3a target is measured at green and disclosed (as E1/E2 did); the
  production registry and catalogue are unchanged.

Schema (owner `haloflow_m05_owner`; runtime has no table privilege; tenant RLS)
- `m05_av_contexts`, `m05_av_evidence`, `m05_av_assessments`, `m05_av_current`
  (appointment_ref PK, assessment_revision, input_fingerprint, evaluation_instant,
  generation bigint, stale boolean), `m05_av_obligations`, `m05_av_restrictions`,
  `m05_av_attempts` (attempt_id, appointment_ref, question_key, context_revision,
  operation_ref, operation_identity char(64), owner, lease_epoch, lease_until, state,
  reason, result_digest, terminal_owner, terminal_epoch), `m05_av_alerts`, `m05_av_audit`.
- Partial unique index `av_attempts_open` on (operation_identity) WHERE state IN UNRESOLVED.
- `m05_el_triggers.status` gains `skipped_assessed`, with `skip_assessment_revision` and
  `skip_until`.

Gateways (jsonb, runtime EXECUTE, timer workload attribution, schema_version 1, closed key
sets). Results are `{"schema_version": 1, "outcome": ..., ...}`.
- `m05_av_context_sync({appointment_ref})` -> outcome `created` (new revision) | `unchanged`,
  `revision`. Derives the material context from the appointment, coverage and intake.
- `m05_av_evidence_append({appointment_ref, coverage_version, question_key, lineage_key,
  source_version, content})` -> `appended` (sequence) | `unchanged` | `lineage_conflict`;
  marks `m05_av_current.stale` in the same transaction.
- `m05_av_inputs({appointment_ref})` -> {fingerprint, generation, context_revision,
  evidence_high_water, evaluation_instant (current assessment's or null)}.
- `m05_av_publish({appointment_ref, assessment, input_fingerprint, evaluation_instant,
  read_generation})` -> `published` | `already_current` | `discarded_stale_inputs` |
  `discarded_stale_generation` | `discarded_older_instant` | `nondeterministic_result`,
  plus `requeue_instant` (or null). Check order: fingerprint, generation, instant.
- `m05_av_advise({appointment_ref, question_key})` -> `proceed` | `skip` with `reason`.
- `m05_av_claim({appointment_ref, question_key, context_revision, operation_ref,
  request_digest, worker})` -> `inserted` | `joined` | `deferred` | `not_found`, attempt_id,
  owner, lease_epoch. At most CLAIM_RETRY_LIMIT total tries.
- `m05_av_authorize({attempt_id, worker, lease_epoch, expected_context_revision})`,
  `m05_av_complete({attempt_id, worker, lease_epoch, result})`,
  `m05_av_fail_not_sent({attempt_id, worker, lease_epoch})`,
  `m05_av_take_over({attempt_id, worker})`: precedence visibility -> fence -> state.
- `m05_av_restrict({operation_ref, kind})`, `m05_av_backfill({limit})`.
- `m05_av_questions({appointment_ref})` -> {questions: [{key, type, scope}]} for the current
  context revision (D1 `question_instances`; tests never derive keys themselves).
- `m05_av_snapshot({appointment_ref})` -> {request (D1 v2 evaluator input built from the
  current context, evidence, effective config and restrictions), fingerprint, generation}.
- E2 v2: `m05_el_due_v2({limit})` (advisory gate at every trigger),
  `m05_el_dispatch_v2({verification_id, epoch})` (calls the authoritative gate).
- `m05_av_services_put({appointment_ref, intake_version, services})` -> `applied`: the
  intake revision fixture (A17); `m05_av_contexts` carries `intake_version` and
  `services[]` with `added_in_version`.
- Test seams (owner-only, absent in production): `m05_av_test_claim_contention(n)` makes the
  next claim observe a resolved conflicting row on its first n loops, each loop audited as
  `claim_try` (A32); `m05_av_test_set_policy(bundle jsonb)` sets the tenant's D1 policy
  bundle (A05: a second, dependent question type).
- Audit (`m05_av_audit`): seq, kind (`evidence_appended`, `published`, `claim`, `claim_try`,
  `claim_deferred`, `gate_fenced`, ...), actor, attempt_id, context_revision, generation,
  versions jsonb. Evidence content may carry `upstream_txn` and `origin`; the E2
  projection carries the E2 attempt id as `upstream_txn` (A12).

Runner
- `haloflow.m05.av_runner.evaluate_snapshot(snapshot, evaluation_instant) -> assessment`
  (pure; D1 `evaluate` over the snapshot's request at the given instant).

Worker (receipts are counted only on a port the production worker calls)
- `haloflow.m05.av_worker.AppointmentVerificationWorker(service, port, worker_id=...)` with
  `async run_question(context_factory, appointment_ref, question_key)`; the port receives
  `submit(attempt_id, request)`.
"""

from __future__ import annotations

import hashlib
import importlib
import json
import sys
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Final

import el1_support as el
import el2_support as e2
import m02_support
import psycopg
import sa_support as sa

D3A_TARGET: Final = 173      # measured at green (t154..t173 on the E2 registry)
D3A_SUPPORTED: Final = frozenset({D3A_TARGET})
# A05 builds its policy with the D1 test support (tests/m05/assessment), as D2 does.
_D1_SUPPORT: Final = str(Path(__file__).resolve().parent / "assessment")
if _D1_SUPPORT not in sys.path:
    sys.path.append(_D1_SUPPORT)

UNRESOLVED: Final = ("claimed", "dispatched", "acknowledged", "response_received",
                     "normalized", "reconciling")
TERMINAL: Final = ("settled", "failed", "superseded", "cancelled")
CLAIM_RETRY_LIMIT: Final = 3
LEASE_S: Final = 60
D3A_TABLES: Final = ("m05_av_contexts", "m05_av_evidence", "m05_av_assessments",
                     "m05_av_current", "m05_av_obligations", "m05_av_restrictions",
                     "m05_av_attempts", "m05_av_alerts", "m05_av_audit")
MEMBERSHIP_OP: Final = "SIM.membership.v1"
W1: Final = "worker-1"
W2: Final = "worker-2"


def d3a_registry() -> Any:
    from haloflow.synthetic.composition import build_synthetic_registry

    return build_synthetic_registry(include_el1=True, include_el2=True,
                                    include_d3a=True)


def d3a_catalog() -> Any:
    from haloflow.synthetic.composition import build_synthetic_catalog

    return build_synthetic_catalog(include_el1=True, include_el2=True,
                                   include_d3a=True)


class D3AInstall(e2.EL2Install):
    """A synthetic tenant at the D3a target (S-I TEST + B5 + E1 + E2 + D3a)."""

    def require(self) -> None:
        if not self._attempted:
            self._attempted = True
            try:
                import sh2_support as sh2
                import si_support as si
                from staff_support import staff_manifest

                m02_support.provision_sync(self.ids, d3a_registry(), self.tenant,
                                           supported=D3A_SUPPORTED,
                                           manifest=staff_manifest())
                sa.admin(self, sa.SA_TEST_PROFILE_SQL.format(schema=self.schema))
                sa.admin(self, si.si_test_profile_sql().format(schema=self.schema))
                sh2.settings_raw(self, clinic_display_name=sh2.CLINIC, clinic_tz=e2.NY)
            except Exception as error:  # noqa: BLE001 - reported in each row's body
                self._error = error
        if self._error is not None:
            code = getattr(self._error, "reason_code", None)
            raise AssertionError(
                f"D3a test installation failed: {type(self._error).__name__}"
                + (f" ({code})" if code else "")
            ) from self._error


def module_install(request: Any, ids: m02_support.Identities,
                   reset: Callable[[tuple[str, str]], None], label: str) -> Iterator[D3AInstall]:
    tenant = m02_support.tenant_for(f"{request.module.__name__}:{label}")
    reset(tenant)
    try:
        yield D3AInstall(ids, tenant)
    finally:
        reset(tenant)


def ready(install: D3AInstall, **settings: Any) -> D3AInstall:
    el.ready(install, **settings)
    return install


# --- gateway wrappers ------------------------------------------------------------------


def cmd(**fields: Any) -> dict[str, Any]:
    return {"schema_version": 1, **fields, "attribution": sa.attribution(sa.W_TIMER)}


def gw(install: D3AInstall, function: str, **fields: Any) -> dict[str, Any]:
    return sa.call(install, function, cmd(**fields))


def gw_in(conn: psycopg.Connection[Any], install: D3AInstall, function: str,
          **fields: Any) -> dict[str, Any]:
    """Inside an OPEN transaction on `conn` (held-lock / two-session seam)."""
    return sa.call_in(conn, install, function, cmd(**fields))


def sync(install: D3AInstall, ref: str) -> dict[str, Any]:
    return gw(install, "m05_av_context_sync", appointment_ref=ref)


def append(install: D3AInstall, ref: str, *, question_key: str, lineage_key: str,
           source_version: int, content: dict[str, Any],
           coverage_version: int = 1) -> dict[str, Any]:
    return gw(install, "m05_av_evidence_append", appointment_ref=ref,
              coverage_version=coverage_version, question_key=question_key,
              lineage_key=lineage_key, source_version=source_version, content=content)


def inputs(install: D3AInstall, ref: str) -> dict[str, Any]:
    return gw(install, "m05_av_inputs", appointment_ref=ref)


def publish(install: D3AInstall, ref: str, assessment: dict[str, Any], *, fingerprint: str,
            instant: str, generation: int) -> dict[str, Any]:
    return gw(install, "m05_av_publish", appointment_ref=ref, assessment=assessment,
              input_fingerprint=fingerprint, evaluation_instant=instant,
              read_generation=generation)


def advise(install: D3AInstall, ref: str, question_key: str) -> dict[str, Any]:
    return gw(install, "m05_av_advise", appointment_ref=ref, question_key=question_key)


def claim(install: D3AInstall, ref: str, question_key: str, context_revision: int,
          worker: str, *, operation_ref: str = MEMBERSHIP_OP,
          request_digest: str = "0" * 64) -> dict[str, Any]:
    return gw(install, "m05_av_claim", appointment_ref=ref, question_key=question_key,
              context_revision=context_revision, operation_ref=operation_ref,
              request_digest=request_digest, worker=worker)


def authorize(install: D3AInstall, attempt_id: str, worker: str, epoch: int,
              context_revision: int) -> dict[str, Any]:
    return gw(install, "m05_av_authorize", attempt_id=attempt_id, worker=worker,
              lease_epoch=epoch, expected_context_revision=context_revision)


def complete(install: D3AInstall, attempt_id: str, worker: str, epoch: int,
             result: dict[str, Any]) -> dict[str, Any]:
    return gw(install, "m05_av_complete", attempt_id=attempt_id, worker=worker,
              lease_epoch=epoch, result=result)


def fail_not_sent(install: D3AInstall, attempt_id: str, worker: str,
                  epoch: int) -> dict[str, Any]:
    return gw(install, "m05_av_fail_not_sent", attempt_id=attempt_id, worker=worker,
              lease_epoch=epoch)


def take_over(install: D3AInstall, attempt_id: str, worker: str) -> dict[str, Any]:
    return gw(install, "m05_av_take_over", attempt_id=attempt_id, worker=worker)


def restrict(install: D3AInstall, operation_ref: str) -> dict[str, Any]:
    return gw(install, "m05_av_restrict", operation_ref=operation_ref, kind="pause")


def backfill(install: D3AInstall, limit: int) -> dict[str, Any]:
    return gw(install, "m05_av_backfill", limit=limit)


def due_v2(install: D3AInstall, limit: int = 100) -> dict[str, Any]:
    return gw(install, "m05_el_due_v2", limit=limit)


def services_put(install: D3AInstall, ref: str, intake_version: int,
                 services: list[dict[str, Any]]) -> dict[str, Any]:
    return gw(install, "m05_av_services_put", appointment_ref=ref,
              intake_version=intake_version, services=services)


def set_policy(install: D3AInstall, bundle: dict[str, Any]) -> None:
    from psycopg.types.json import Jsonb
    q(install, "SELECT {s}.m05_av_test_set_policy(%s)", (Jsonb(bundle),))


def outcome(result: dict[str, Any]) -> str:
    return str(result["outcome"])


# --- fixtures ------------------------------------------------------------------------------

MEMBER_Q: Final = "membership"   # question-key alias resolved by the D3a key derivation


def appointment(install: D3AInstall, *, days: float = 4, **cov: Any) -> tuple[str, str, int]:
    """Enrol a booked appointment, sync its context; returns (ref, patient, revision)."""
    ref, patient = e2.enrol(install, e2.future(days), **cov)
    got = sync(install, ref)
    assert outcome(got) == "created", got
    return ref, patient, int(got["revision"])


def membership_key(install: D3AInstall, ref: str) -> str:
    """The D1 question key of the appointment's membership question (from D3a's current
    question set, so tests never derive keys themselves)."""
    got = gw(install, "m05_av_questions", appointment_ref=ref)
    keys = [q["key"] for q in got["questions"] if q["type"] == "M"]
    assert len(keys) == 1, got
    return str(keys[0])


def active_evidence(observed_at: str) -> dict[str, Any]:
    return {"value": {"kind": "active"}, "observed_at": observed_at,
            "source_class": "emr", "environment": "simulated"}


def digest_of(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"))
                          .encode()).hexdigest()


def q(install: D3AInstall, text: str, params: Any = None) -> list[tuple[Any, ...]]:
    return e2.q(install, text, params)


def attempt_row(install: D3AInstall, attempt_id: str) -> tuple[Any, ...]:
    got = q(install, "SELECT state, owner, lease_epoch, reason, result_digest"
            " FROM {s}.m05_av_attempts WHERE attempt_id = %s", (attempt_id,))
    assert len(got) == 1, got
    return got[0]


def attempt_count(install: D3AInstall, ref: str) -> int:
    return int(q(install, "SELECT count(*) FROM {s}.m05_av_attempts WHERE appointment_ref = %s",
                 (ref,))[0][0])


def current(install: D3AInstall, ref: str) -> tuple[Any, ...]:
    got = q(install, "SELECT assessment_revision, generation, stale, evaluation_instant"
            " FROM {s}.m05_av_current WHERE appointment_ref = %s", (ref,))
    assert len(got) == 1, got
    return got[0]


def expire_lease(install: D3AInstall, attempt_id: str) -> None:
    """FIXTURE: lease_until := now - 1 s (the E2 age pattern)."""
    q(install, "UPDATE {s}.m05_av_attempts SET lease_until = clock_timestamp()"
      " - interval '1 second' WHERE attempt_id = %s", (attempt_id,))


def reassess(install: D3AInstall, ref: str, instant: str,
             *, mutate: Callable[[dict[str, Any]], None] | None = None) -> dict[str, Any]:
    """The runner path: snapshot -> evaluate off-lock -> publish (mutate = fault injection
    on the computed assessment before publication)."""
    runner = importlib.import_module("haloflow.m05.av_runner")
    snap = gw(install, "m05_av_snapshot", appointment_ref=ref)
    assessment = runner.evaluate_snapshot(snap, instant)
    if mutate is not None:
        mutate(assessment)
    return publish(install, ref, assessment, fingerprint=snap["fingerprint"],
                   instant=instant, generation=int(snap["generation"]))


def snapshot(install: D3AInstall, ref: str) -> dict[str, Any]:
    return gw(install, "m05_av_snapshot", appointment_ref=ref)


def evaluate(snap: dict[str, Any], instant: str) -> dict[str, Any]:
    runner = importlib.import_module("haloflow.m05.av_runner")
    result: dict[str, Any] = runner.evaluate_snapshot(snap, instant)
    return result


@asynccontextmanager
async def worker_runtime(install: D3AInstall) -> AsyncIterator[tuple[Any, Any]]:
    """Yields (AppointmentVerificationService over the real gateway, async context factory)
    for the timer workload holding only the verification worker capability, on the D3a
    registry and catalogue (green-time fixture; the E2 runtime pins target 117)."""
    import uuid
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
            registry=d3a_registry(), catalog=d3a_catalog(),
            supported_schema_versions=D3A_SUPPORTED,
            activation_policy=ActivationPolicy.ENFORCE)

        async def context() -> Any:
            return await rt.resolver.resolve(
                principal=Principal(kind=PrincipalKind.WORKLOAD, id=sa.W_TIMER,
                                    auth_method="test",
                                    authorized_tenant_ids=frozenset({install.tenant[0]}),
                                    capabilities=caps),
                tenant_hint=install.tenant[0], purpose="operations", capabilities=caps,
                source=TrustedSource.WORKER,
                execution_id=uuid5(NAMESPACE_URL, f"haloflow-test:d3a:{uuid.uuid4()}"),
                correlation_id=uuid.uuid4(),
                correlation_source=CorrelationSource.TRUSTED_INFRASTRUCTURE)

        yield AppointmentVerificationService(EventFoundation(rt.gateway,
                                                             producer_service=sa.PRODUCER)), \
            context
    finally:
        await pool.close()


def worker_module() -> Any:
    return importlib.import_module("haloflow.m05.av_worker")


class ReceiptPort:
    """FIXTURE port: records every submit that reached it, keyed by attempt id (the receipt
    log). `crash_before` / `crash_after` (1-based submit ordinals) raise e2.Crash before the
    request is handed to the transport / after the provider recorded it."""

    def __init__(self, *, crash_before: int = 0, crash_after: int = 0,
                 answer: dict[str, Any] | None = None) -> None:
        self.crash_before, self.crash_after = crash_before, crash_after
        self.entries: list[str] = []
        self.receipts: list[str] = []
        self.answer = answer or {"class": "active", "reason": "coverage_active"}

    async def submit(self, attempt_id: str, request: Any) -> Any:
        self.entries.append(attempt_id)
        if len(self.entries) == self.crash_before:
            raise e2.Crash()
        self.receipts.append(attempt_id)
        if len(self.entries) == self.crash_after:
            raise e2.Crash()
        return dict(self.answer)
