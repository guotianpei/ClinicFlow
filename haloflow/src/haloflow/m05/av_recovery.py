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

The D3a `AppointmentVerificationWorker` is unchanged. Only an `Exception` from the port, or
the call timeout, is a port failure; any other BaseException propagates.

Privacy: no member ids or response content are logged; logs carry outcome codes only.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Mapping
from typing import Any, Final

from haloflow.m05.av_states import MEMBERSHIP_OPERATION
from haloflow.m05.av_worker import MEMBERSHIP_REQUEST_DIGEST, AppointmentVerificationWorker

__all__ = ["NotSent", "RecoveringVerificationWorker"]

_LOG: Final = logging.getLogger("haloflow.m05.av_recovery")
_FOUND: Final = frozenset({"received", "not_received", "unknown"})


class NotSent(Exception):
    """Raised by a port when the request never left (definite non-delivery)."""


class RecoveringVerificationWorker(AppointmentVerificationWorker):
    """One question per `run_question`, with reconciliation by attempt id."""

    __slots__ = ()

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
                return await self._reconcile(context, attempt, epoch)
        granted = await svc.call(context, "authorize", attempt_id=attempt, worker=self._worker,
                                 lease_epoch=epoch, expected_context_revision=revision)
        decision = granted.get("outcome")
        if decision == "already_dispatched":
            return await self._reconcile(context, attempt, epoch)
        if decision != "authorized":
            _LOG.info("verification gate outcome=%s", decision)
            return str(decision) if decision != "cancelled" else f"cancelled:{granted['reason']}"
        return await self._submit(context, attempt, epoch, ref, question_key)

    async def _submit(self, context: Any, attempt: str, epoch: int, ref: str,
                      question_key: str) -> str:
        svc = self._service
        try:
            raw = await asyncio.wait_for(self._port.submit(attempt, {
                "attempt_id": attempt, "appointment_ref": ref, "question_key": question_key,
                "operation_ref": MEMBERSHIP_OPERATION}), timeout=self._timeout_s)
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
        done = await svc.call(context, "receive", attempt_id=attempt, worker=self._worker,
                              lease_epoch=epoch, result=dict(raw))
        return str(done.get("outcome"))

    async def _reconcile(self, context: Any, attempt: str, epoch: int) -> str:
        """Never submits: reconciliation by the ORIGINAL attempt id (AT-26)."""
        svc = self._service
        begun = await svc.call(context, "begin_reconcile", attempt_id=attempt,
                               worker=self._worker, lease_epoch=epoch)
        if begun.get("outcome") not in ("reconciling", "already_reconciling"):
            _LOG.info("verification reconcile not begun outcome=%s", begun.get("outcome"))
            return str(begun.get("outcome"))
        try:
            looked = await asyncio.wait_for(self._port.lookup(attempt), timeout=self._timeout_s)
        except Exception as error:  # noqa: BLE001 - an unanswered lookup decides nothing
            _LOG.info("verification lookup failure class=%s", type(error).__name__)
            return "reconciling"
        found = looked.get("found") if isinstance(looked, Mapping) else None
        if found not in _FOUND:
            _LOG.info("verification lookup unreadable")
            return "reconciling"
        fields: dict[str, Any] = {"attempt_id": attempt, "worker": self._worker,
                                  "lease_epoch": epoch, "found": found}
        if found == "received":
            result = looked.get("result")
            if not isinstance(result, Mapping):
                _LOG.info("verification lookup result unreadable")
                return "reconciling"
            fields["result"] = dict(result)
        done = await svc.call(context, "reconciled", **fields)
        got = str(done.get("outcome"))
        if got == "failed":
            return "not_received"
        return got
