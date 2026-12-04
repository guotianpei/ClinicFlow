"""Appointment verification D3b: the recovering worker. SYNTHETIC ONLY (not composed in
production).

`RecoveringVerificationWorker.run_question` keeps the D3a gate protocol (make the assessment
current -> advise -> claim, insert-or-join; a joiner never dispatches -> authorize, the
attempt COMMITTED `dispatched` before any port call) and adds recovery by attempt id
(D3b packet v1 section 2; Codex P1):

- One run resolves at most one attempt id at the port, then returns.
- A fresh `authorized` attempt is submitted ONCE. The result goes to `receive` (T14).
  `NotSent` (definite non-delivery) -> `fail_not_sent` -> `not_sent`. Any other port
  failure, or the call timeout, is ambiguous delivery: the attempt stays `dispatched` and
  the run returns `ambiguous` (nothing is retried in that run).
- A run that finds the attempt already past `claimed` (its own, via `already_dispatched`,
  or after a takeover) NEVER submits: begin_reconcile (T17) -> `lookup(original id)` ->
  reconciled (T18 received -> `settled`; T19 not_received -> `not_received`; T20 unknown ->
  `reconciling`, still open and joinable).
- A fresh attempt id is claimed only after a terminal state, on a later run (the D3a
  insert-or-join claim reopens only then).

Slice-1 corrections (Codex REVISE 2026-11-30T03:14:30Z; red 22a8a1d accepted 13:57:34Z):

- The port declares `transport_ref` and `guarantees`; the worker authorizes through
  `authorize_send`, which binds the sender's deadline (`submit_by`, database clock),
  transport and guarantees atomically with `authorized`.
- After `authorized` the worker awaits `before_submit(attempt_id)` (a TEST seam), then calls
  the port only if its clock is before `submit_by` (else `send_window_closed`, the attempt
  stays dispatched); the call is bounded by the remaining window and the request carries
  `submit_by`, which a guaranteeing port enforces at durable acceptance.
- `begin_reconcile` answering `send_window_open` returns `in_flight`: inside the window a
  live sender cannot be told from a dead one, so nothing is looked up.
- `reconciled` names the port's transport and whether its lookup is authoritative; the
  gateway decides whether absence is definite.
- A lookup whose `found` is not one of the three strings decides nothing (`reconciling`).

Slice 2 (classified recovery; red ca99b6a accepted 2026-11-30T14:56:22Z):

- Authorization goes through `authorize_send_v2` (t185): t179's binding plus a clean
  cancel when a connection issue or the retry deadline arrived after the claim.
- Claims go through `claim_v2`; a refusal (route_blocked, connection_issue,
  retry_exhausted, retry_deadline_passed, retry_not_due) is the run's outcome, with no row.
- An INT-02 `{status: "error", error: {class, code}}` - from submit, or from a received
  lookup after a lost reply - is classified through `fail`, never `receive`. An unknown class
  is `malformed` (code `error_class`); a non-error result that `receive`/`reconciled`
  refuses as `result_invalid` is `malformed` (code `result_invalid`). A classified run
  returns `failed:<class>`.

Slice 3 (targeted operations; red 358b099 accepted 2026-12-01T18:28:05Z):

- Claims go through `claim_v3`: the operation comes from the assessed question's D2 route and
  the BOUND request (authorized keys with their scope, the operation's inputs by digest) is
  written with the claim; `route_unavailable` and `missing_input` join the refusal outcomes
  (no row). A joined attempt's bound request is the one on its row.
- The port request carries the bound `request` and its `operation_ref`; the membership
  constants are gone from this worker (the D3a worker keeps them).
- Results settle through `receive_v2` / `reconciled_v2` (answers only for the bound keys,
  per-type findings, status consistency, conditions) and classify through `fail_v2` (the
  cumulative scope budget).

The D3a `AppointmentVerificationWorker` is unchanged. Only an `Exception` from the port, or
the call timeout, is a port failure; any other BaseException propagates.

Privacy: no member ids or response content are logged; logs carry outcome codes only.
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Awaitable, Callable, Mapping
from datetime import UTC, datetime
from typing import Any, Final

from haloflow.m05.av_worker import AppointmentVerificationWorker, VerificationRefused

__all__ = ["NotSent", "RecoveringVerificationWorker"]

_LOG: Final = logging.getLogger("haloflow.m05.av_recovery")
_FOUND: Final = frozenset({"received", "not_received", "unknown"})
_GUARANTEES: Final = frozenset({"authoritative_absence", "deadline_at_acceptance"})
_CLASSES: Final = frozenset({"transient", "permanent", "unsupported", "access_denied",
                             "malformed", "scope_mismatch"})
_REFUSALS: Final = frozenset({"route_blocked", "connection_issue", "retry_exhausted",
                              "retry_deadline_passed", "retry_not_due", "route_unavailable",
                              "missing_input",
                              # D3c-1 (additive): the appointment deadline and the C1 cap
                              "deadline_passed", "inconclusive_exhausted"})
_CODE: Final = re.compile(r"[a-z0-9_.-]{1,64}")


def _utc_now() -> datetime:
    return datetime.now(UTC)


class NotSent(Exception):
    """Raised by a port when the request never left (definite non-delivery)."""


class RecoveringVerificationWorker(AppointmentVerificationWorker):
    """One question per `run_question`, with reconciliation by attempt id."""

    __slots__ = ("_before_submit", "_clock", "_guarantees", "_transport")

    def __init__(self, service: Any, port: Any, *, worker_id: str,
                 call_timeout_s: float = 10.0,
                 clock: Callable[[], datetime] | None = None,
                 before_submit: Callable[[str], Awaitable[None]] | None = None) -> None:
        super().__init__(service, port, worker_id=worker_id, call_timeout_s=call_timeout_s)
        transport = getattr(port, "transport_ref", None)
        guarantees = getattr(port, "guarantees", None)
        if not isinstance(transport, str) or not isinstance(guarantees, (set, frozenset)) \
                or not guarantees <= _GUARANTEES:
            raise VerificationRefused("PORT_INVALID")
        self._transport = transport
        self._guarantees = frozenset(str(g) for g in guarantees)
        self._clock: Callable[[], datetime] = clock or _utc_now
        self._before_submit = before_submit

    def __repr__(self) -> str:
        return "RecoveringVerificationWorker()"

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
        claimed = await svc.call(context, "claim_v3", appointment_ref=ref,
                                 question_key=question_key, context_revision=revision,
                                 worker=self._worker)
        outcome = claimed.get("outcome")
        if outcome in ("deferred", "not_found") or outcome in _REFUSALS:
            return str(outcome)
        attempt = str(claimed["attempt_id"])
        epoch = int(claimed["lease_epoch"])
        bound = claimed.get("request")
        operation = str(claimed.get("operation_ref"))
        if outcome == "joined" and claimed.get("owner") != self._worker:
            taken = await svc.call(context, "take_over", attempt_id=attempt, worker=self._worker)
            if taken.get("outcome") != "taken_over":
                return "joined"                     # a joiner never dispatches
            epoch = int(taken["lease_epoch"])
            if taken.get("state") != "claimed":
                return await self._reconcile(context, attempt, epoch)
        granted = await svc.call(context, "authorize_send_v2", attempt_id=attempt,
                                 worker=self._worker, lease_epoch=epoch,
                                 expected_context_revision=revision,
                                 send_transport=self._transport,
                                 send_guarantees=sorted(self._guarantees))
        decision = granted.get("outcome")
        if decision == "already_dispatched":
            return await self._reconcile(context, attempt, epoch)
        if decision != "authorized":
            _LOG.info("verification gate outcome=%s", decision)
            return str(decision) if decision != "cancelled" else f"cancelled:{granted['reason']}"
        return await self._submit(context, attempt, epoch, ref, question_key,
                                  str(granted["submit_by"]), operation,
                                  bound if isinstance(bound, Mapping) else None)

    async def _submit(self, context: Any, attempt: str, epoch: int, ref: str,
                      question_key: str, submit_by: str, operation: str,
                      bound: Mapping[str, Any] | None) -> str:
        svc = self._service
        if self._before_submit is not None:
            await self._before_submit(attempt)
        deadline = datetime.fromisoformat(submit_by.replace("Z", "+00:00"))
        remaining = (deadline - self._clock()).total_seconds()
        if remaining <= 0:
            _LOG.info("verification send window closed before submit")
            return "send_window_closed"
        try:
            raw = await asyncio.wait_for(self._port.submit(attempt, {
                "attempt_id": attempt, "appointment_ref": ref, "question_key": question_key,
                "operation_ref": operation, "submit_by": submit_by,
                "request": dict(bound) if bound is not None else {}}),
                timeout=min(self._timeout_s, remaining))
        except NotSent:
            failed = await svc.call(context, "fail_not_sent", attempt_id=attempt,
                                    worker=self._worker, lease_epoch=epoch)
            _LOG.info("verification not sent outcome=%s", failed.get("outcome"))
            return "not_sent" if failed.get("outcome") == "failed" else str(failed["outcome"])
        except Exception as error:  # noqa: BLE001 - a port failure is ambiguous delivery
            _LOG.info("verification port failure class=%s", type(error).__name__)
            return "ambiguous"
        if not isinstance(raw, Mapping):
            _LOG.info("verification port result unreadable")
            return "ambiguous"
        if raw.get("status") == "error":
            return await self._classify(context, attempt, epoch, raw)
        done = await svc.call(context, "receive_v2", attempt_id=attempt, worker=self._worker,
                              lease_epoch=epoch, result=dict(raw))
        if done.get("outcome") == "result_invalid":
            return await self._fail(context, attempt, epoch, "malformed", "result_invalid")
        return str(done.get("outcome"))

    async def _classify(self, context: Any, attempt: str, epoch: int,
                        raw: Mapping[str, Any]) -> str:
        """An INT-02 error result: its class and code, else malformed."""
        error = raw.get("error")
        cls = error.get("class") if isinstance(error, Mapping) else None
        code = error.get("code") if isinstance(error, Mapping) else None
        if not isinstance(cls, str) or cls not in _CLASSES:
            return await self._fail(context, attempt, epoch, "malformed", "error_class")
        if not isinstance(code, str) or not _CODE.fullmatch(code):
            code = "error_code"
        return await self._fail(context, attempt, epoch, cls, code)

    async def _fail(self, context: Any, attempt: str, epoch: int, cls: str, code: str) -> str:
        done = await self._service.call(context, "fail_v2", attempt_id=attempt,
                                        worker=self._worker, lease_epoch=epoch,
                                        failure_class=cls, failure_code=code)
        _LOG.info("verification classified failure class=%s outcome=%s", cls,
                  done.get("outcome"))
        return f"failed:{cls}" if done.get("outcome") == "failed" else str(done.get("outcome"))

    async def _reconcile(self, context: Any, attempt: str, epoch: int) -> str:
        """Never submits: reconciliation by the ORIGINAL attempt id (AT-26)."""
        svc = self._service
        begun = await svc.call(context, "begin_reconcile", attempt_id=attempt,
                               worker=self._worker, lease_epoch=epoch)
        if begun.get("outcome") == "send_window_open":
            _LOG.info("verification reconcile deferred: send window open")
            return "in_flight"
        if begun.get("outcome") not in ("reconciling", "already_reconciling"):
            _LOG.info("verification reconcile not begun outcome=%s", begun.get("outcome"))
            return str(begun.get("outcome"))
        try:
            looked = await asyncio.wait_for(self._port.lookup(attempt), timeout=self._timeout_s)
        except Exception as error:  # noqa: BLE001 - an unanswered lookup decides nothing
            _LOG.info("verification lookup failure class=%s", type(error).__name__)
            return "reconciling"
        found = looked.get("found") if isinstance(looked, Mapping) else None
        if not isinstance(found, str) or found not in _FOUND:
            _LOG.info("verification lookup unreadable")
            return "reconciling"
        fields: dict[str, Any] = {"attempt_id": attempt, "worker": self._worker,
                                  "lease_epoch": epoch, "found": found,
                                  "send_transport": self._transport,
                                  "authoritative": "authoritative_absence" in self._guarantees}
        if found == "received":
            result = looked.get("result")
            if not isinstance(result, Mapping):
                _LOG.info("verification lookup result unreadable")
                return "reconciling"
            if result.get("status") == "error":     # a classified error after a lost reply
                return await self._classify(context, attempt, epoch, result)
            fields["result"] = dict(result)
        done = await svc.call(context, "reconciled_v2", **fields)
        got = str(done.get("outcome"))
        if got == "result_invalid":
            return await self._fail(context, attempt, epoch, "malformed", "result_invalid")
        if got == "failed":
            return "not_received"
        return got
