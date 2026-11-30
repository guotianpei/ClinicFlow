"""Appointment verification D3a: service and worker. SYNTHETIC ONLY (not composed in production).

- `AppointmentVerificationService` runs one gateway transaction per call over the D3a statement
  keys, as a workload holding exactly the verification worker capability.
- `AppointmentVerificationWorker.run_question` is the gate protocol for one question: make the
  assessment current (snapshot -> evaluate off-lock -> compare-and-set publish) -> advise ->
  claim (insert-or-join; a joiner never dispatches) -> authorize (the attempt is COMMITTED as
  `dispatched` before the port is called) -> ONE bounded port call -> complete. An attempt id
  reaches the port at most once: a re-run that finds its own attempt already dispatched gets
  `already_dispatched` and makes no call; a takeover of a dispatched attempt never re-sends
  (the E2 R1 rule; D3b adds reconciliation by attempt id). Only an `Exception` from the port,
  or the call timeout, is a port failure; any other BaseException propagates.

Privacy: no member ids or response content are logged; logs carry outcome codes only.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Mapping
from datetime import UTC, datetime
from typing import Any, Final

import psycopg
from psycopg.types.json import Jsonb

from haloflow.m01.context import PrincipalKind, TenantContext
from haloflow.m02.observation import EventFoundation, TransactionBinding
from haloflow.m05.av_runner import evaluate_snapshot
from haloflow.m05.av_statements import ALL_KEYS, WORKER_CAPABILITY
from haloflow.m05.av_states import MEMBERSHIP_OPERATION
from haloflow.m05.intake import _attribution, _code

__all__ = ["CAPABILITIES", "AppointmentVerificationService", "AppointmentVerificationWorker",
           "VerificationFailed", "VerificationRefused"]

_LOG: Final = logging.getLogger("haloflow.m05.av_worker")
CAPABILITIES: Final = frozenset({WORKER_CAPABILITY})
# The membership inquiry carries no request content beyond the identity fields in D3a.
MEMBERSHIP_REQUEST_DIGEST: Final = "0" * 64
_REASSESS_TRIES: Final = 3


class VerificationRefused(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class VerificationFailed(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


class AppointmentVerificationService:
    __slots__ = ("__foundation",)

    def __init__(self, foundation: EventFoundation) -> None:
        self.__foundation = foundation

    def __repr__(self) -> str:
        return "AppointmentVerificationService()"

    async def call(self, context: TenantContext, name: str, **fields: Any) -> dict[str, Any]:
        """One gateway transaction for the D3a/D3b function `name` (a closed key set)."""
        if name not in ALL_KEYS:
            raise VerificationRefused("FUNCTION_UNKNOWN")
        if context.principal.kind is not PrincipalKind.WORKLOAD:
            raise VerificationRefused("PRINCIPAL_NOT_WORKLOAD")
        if context.capabilities != CAPABILITIES:
            raise VerificationRefused("CAPABILITIES_INVALID")
        key = ALL_KEYS[name]

        async def body(binding: TransactionBinding) -> dict[str, Any]:
            payload = {"schema_version": 1, **fields, "attribution": _attribution(context)}
            failure: str | None = None
            try:
                rows = await binding.handle.fetch_all(key, {"command": Jsonb(payload)})
            except psycopg.Error as error:
                failure = _code(error)
                rows = []
            if failure is not None:
                raise VerificationFailed(failure)
            if len(rows) != 1 or not isinstance(rows[0][0], Mapping):
                raise VerificationFailed("RESULT_INVALID")
            return dict(rows[0][0])

        return await self._run(context, body)

    async def _run(self, context: TenantContext,
                   body: Callable[[TransactionBinding], Awaitable[dict[str, Any]]]
                   ) -> dict[str, Any]:
        return await self.__foundation.run_in_transaction(context, body)


class AppointmentVerificationWorker:
    """One question per `run_question`."""

    __slots__ = ("_port", "_service", "_timeout_s", "_worker")

    def __init__(self, service: Any, port: Any, *, worker_id: str,
                 call_timeout_s: float = 10.0) -> None:
        if not isinstance(worker_id, str) or not 1 <= len(worker_id) <= 64:
            raise VerificationRefused("WORKER_INVALID")
        if not call_timeout_s > 0:
            raise VerificationRefused("TIMEOUT_INVALID")
        self._service = service
        self._port = port
        self._worker = worker_id
        self._timeout_s = float(call_timeout_s)

    def __repr__(self) -> str:
        return "AppointmentVerificationWorker()"

    async def run_question(self, context_factory: Callable[[], Awaitable[Any]],
                           appointment_ref: str, question_key: str) -> str:
        context = await context_factory()
        svc, ref = self._service, str(appointment_ref)
        inputs = await svc.call(context, "inputs", appointment_ref=ref)
        if inputs.get("outcome") == "not_found":
            return "not_found"
        if inputs.get("stale") is True or inputs.get("evaluation_instant") is None:
            await self._reassess(context, ref)
            inputs = await svc.call(context, "inputs", appointment_ref=ref)
        advice = await svc.call(context, "advise", appointment_ref=ref,
                                question_key=question_key)
        if advice.get("outcome") != "proceed":
            _LOG.info("verification advisory skip reason=%s", advice.get("reason"))
            return f"skip:{advice.get('reason')}"
        revision = int(inputs["context_revision"])
        claimed = await svc.call(context, "claim", appointment_ref=ref,
                                 question_key=question_key, context_revision=revision,
                                 operation_ref=MEMBERSHIP_OPERATION,
                                 request_digest=MEMBERSHIP_REQUEST_DIGEST, worker=self._worker)
        outcome = claimed.get("outcome")
        if outcome in ("deferred", "not_found"):
            return str(outcome)
        attempt = str(claimed["attempt_id"])
        epoch = int(claimed["lease_epoch"])
        if outcome == "joined" and claimed.get("owner") != self._worker:
            taken = await svc.call(context, "take_over", attempt_id=attempt, worker=self._worker)
            if taken.get("outcome") != "taken_over":
                return "joined"                     # a joiner never dispatches
            epoch = int(taken["lease_epoch"])
            if taken.get("state") != "claimed":
                # A dispatched attempt is never re-sent by a new owner (E2 R1; D3b reconciles).
                _LOG.info("verification takeover of a dispatched attempt: no resend")
                return "taken_over_in_flight"
        granted = await svc.call(context, "authorize", attempt_id=attempt, worker=self._worker,
                                 lease_epoch=epoch, expected_context_revision=revision)
        decision = granted.get("outcome")
        if decision != "authorized":
            _LOG.info("verification gate outcome=%s", decision)
            return str(decision) if decision != "cancelled" else f"cancelled:{granted['reason']}"
        try:
            raw = await asyncio.wait_for(self._port.submit(attempt, {
                "attempt_id": attempt, "appointment_ref": ref, "question_key": question_key,
                "operation_ref": MEMBERSHIP_OPERATION}), timeout=self._timeout_s)
        except Exception as error:  # noqa: BLE001 - a port failure is ambiguous delivery
            _LOG.info("verification port failure class=%s", type(error).__name__)
            return "ambiguous"
        result = {"class": str((raw or {}).get("class", "inconclusive")),
                  "reason": str((raw or {}).get("reason", "response_unreadable"))}
        done = await svc.call(context, "complete", attempt_id=attempt, worker=self._worker,
                              lease_epoch=epoch, result=result)
        return str(done.get("outcome"))

    async def _reassess(self, context: Any, ref: str) -> str:
        instant = _now()
        outcome = "not_run"
        for _ in range(_REASSESS_TRIES):
            snap = await self._service.call(context, "snapshot", appointment_ref=ref)
            assessment = evaluate_snapshot(snap, instant)
            got = await self._service.call(
                context, "publish", appointment_ref=ref, assessment=assessment,
                input_fingerprint=snap["fingerprint"], evaluation_instant=instant,
                read_generation=int(snap["generation"]))
            outcome = str(got.get("outcome"))
            if outcome in ("published", "already_current"):
                return outcome
            requeue = got.get("requeue_instant")
            if not isinstance(requeue, str):
                return outcome
            instant = max(requeue, instant)
        return outcome
