"""Appointment verification D3c-2: the extractor worker. SYNTHETIC ONLY.

`AppointmentVerificationExtractor.run_once(context, owner)`: one claim transaction (t211) ->
for each claimed document, in process: the minimal `CanonicalInput` built from the claim
result as returned (NFR-02: no member id, no provenance reaches an adapter), every adapter of
the PINNED set run in position order under the deadline (`AdapterFailure` and timeouts caught
per adapter), `validate_candidates` -> one settle transaction (t212) with, when committed, the
`m05_av_extraction` observation appended in the SAME transaction (the D3c-1 publisher
precedent). Owner-only fault seams (t215): `crash_before_settle`, `force_adapter_failure`,
`force_timeout`, `pause_after_claim`. Admitted only to a workload holding the worker, publish
and append capabilities (the publisher's set).

Privacy: nothing of the document text is logged; the canonical input lives in this process
for the duration of one document and is handed to adapters only.
"""

from __future__ import annotations

import concurrent.futures
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any, Final
from uuid import UUID

import psycopg
from psycopg.types.json import Jsonb

from haloflow.m01.context import PrincipalKind, TenantContext
from haloflow.m02.observation import EventFoundation, Observation, TransactionBinding
from haloflow.m05 import av_extract as ax
from haloflow.m05.av_extract_units import DEFAULT_DEADLINE_S
from haloflow.m05.av_statements import EXTRACT_CLAIM_KEY, EXTRACT_SETTLE_KEY
from haloflow.m05.intake import _attribution

__all__ = ["EXTRACTOR_CALLS", "AppointmentVerificationExtractor", "ExtractorRefused"]

_ISO: Final = "%Y-%m-%dT%H:%M:%S.%fZ"
EXTRACTOR_CALLS: int = 0          # counted test seam


class ExtractorRefused(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _now() -> str:
    return datetime.now(UTC).strftime(_ISO)


def _code(error: psycopg.Error) -> str:
    diag = getattr(error, "diag", None)
    message = getattr(diag, "message_primary", None)
    return str(message or type(error).__name__)


class AppointmentVerificationExtractor:
    __slots__ = ("__deadline", "__foundation")

    def __init__(self, foundation: EventFoundation, *,
                 deadline_seconds: float = float(DEFAULT_DEADLINE_S)) -> None:
        self.__foundation = foundation
        self.__deadline = float(deadline_seconds)

    def __repr__(self) -> str:
        return "AppointmentVerificationExtractor()"

    def _admit(self, context: TenantContext) -> None:
        from haloflow.m05.av_staff_units import PUBLISH_CAPABILITIES

        if context.principal.kind is not PrincipalKind.WORKLOAD:
            raise ExtractorRefused("PRINCIPAL_NOT_WORKLOAD")
        if context.capabilities != PUBLISH_CAPABILITIES:
            raise ExtractorRefused("CAPABILITIES_INVALID")

    async def _call(self, binding: TransactionBinding, key: str, payload: Mapping[str, Any]
                    ) -> dict[str, Any]:
        command = {"schema_version": 1, **payload, "attribution": _attribution(binding.context)}
        try:
            rows = await binding.handle.fetch_all(key, {"command": Jsonb(command)})
        except psycopg.Error as error:
            raise ExtractorRefused(_code(error)) from None
        if len(rows) != 1 or not isinstance(rows[0][0], Mapping):
            raise ExtractorRefused("RESULT_INVALID")
        return dict(rows[0][0])

    async def run_once(self, context: TenantContext, *, owner: str = "extractor",
                       limit: int = 10, lease_seconds: int = 60) -> dict[str, Any]:
        global EXTRACTOR_CALLS  # noqa: PLW0603 - a counted test seam
        EXTRACTOR_CALLS += 1
        self._admit(context)

        async def claim(binding: TransactionBinding) -> dict[str, Any]:
            return await self._call(binding, EXTRACT_CLAIM_KEY, {
                "limit": int(limit), "lease_seconds": int(lease_seconds), "owner": owner})

        claimed = await self.__foundation.run_in_transaction(context, claim)
        documents = [dict(d) for d in (claimed.get("documents") or [])]
        fault = claimed.get("test_fault")
        out: dict[str, Any] = {"claimed": len(documents), "settled": []}
        if fault == "pause_after_claim":
            return out
        for doc in documents:
            result = self._extract(doc, fault)
            if fault == "crash_before_settle":
                raise ExtractorRefused("TEST_FAULT_CRASH_BEFORE_SETTLE")
            payload = {"document_id": str(doc["document_id"]),
                       "source_version": int(doc["source_version"]),
                       "claim_id": str(doc["claim_id"]), "candidates": result["candidates"],
                       "owner": owner}

            async def settle(binding: TransactionBinding, payload: dict[str, Any] = payload
                             ) -> dict[str, Any]:
                got = await self._call(binding, EXTRACT_SETTLE_KEY, payload)
                event = got.get("event")
                if got.get("outcome") == "committed" and isinstance(event, Mapping):
                    occurred = event.get("occurred_at")
                    await self.__foundation.append_observation_in(binding, Observation(
                        event_id=UUID(str(event["event_id"])),
                        event_type=str(event["event_type"]), contract_version=1,
                        correlation_id=UUID(str(payload["document_id"])),
                        producer_dedupe_key=str(event["dedupe_key"]), links=(),
                        metadata=dict(event["metadata"]),
                        patient_id=(UUID(str(event["patient_id"]))
                                    if event.get("patient_id") else None),
                        occurred_at=(datetime.strptime(str(occurred), _ISO).replace(tzinfo=UTC)
                                     if isinstance(occurred, str) else None),
                        source_time_quality="trusted"))
                return got

            got = await self.__foundation.run_in_transaction(context, settle)
            got.pop("event", None)
            out["settled"].append(got)
        return out

    def _extract(self, doc: Mapping[str, Any], fault: Any) -> dict[str, Any]:
        """Adapters (pinned set, position order, each under the deadline) and the validator."""
        canonical = {"document": {"document_id": str(doc["document_id"]),
                                  "source_version": int(doc["source_version"]),
                                  "source_class": str(doc["source_class"]),
                                  "text": str(doc["text"]), "text_digest": str(doc["text_digest"])},
                     "questions": [dict(q) for q in (doc.get("questions") or [])]}
        trusted = {"source_class": str(doc["source_class"]), "observed_at": doc.get("observed_at"),
                   "provenance": dict(doc.get("provenance") or {}),
                   "environment": doc.get("environment")}
        outputs: list[dict[str, Any]] = []
        for member in (doc.get("adapter_set") or []):
            adapter_id, version = str(member["adapter_id"]), str(member["adapter_version"])
            output: dict[str, Any] = {"adapter_id": adapter_id, "adapter_version": version,
                                      "template_version": member.get("template_version"),
                                      "items": [], "abstain": None, "failure": None}
            if fault == "force_adapter_failure":
                output["failure"] = "raise"
            elif fault == "force_timeout":
                output["failure"] = "timeout"
            else:
                try:
                    adapter = ax.adapter_for(adapter_id, version)
                    got = _with_deadline(adapter, canonical, self.__deadline)
                    output["items"] = [dict(i) for i in got.items]
                    output["abstain"] = got.abstain
                except ax.AdapterFailure:
                    output["failure"] = "raise"
                except concurrent.futures.TimeoutError:
                    output["failure"] = "timeout"
            outputs.append(output)
        return ax.validate_candidates(canonical, outputs, trusted=trusted, now=_now())


def _with_deadline(adapter: ax.ExtractionAdapter, canonical: Mapping[str, Any],
                   deadline: float) -> ax.AdapterOutput:
    """Run one adapter in a worker thread; a result past the deadline is a timeout (the
    thread is abandoned - the stubs are pure and hold nothing)."""
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    try:
        future = pool.submit(adapter.extract, ax.CanonicalInput.from_mapping(canonical),
                             deadline_seconds=deadline)
        return future.result(timeout=deadline)
    finally:
        pool.shutdown(wait=False)
