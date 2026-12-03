"""Appointment verification D3c-1: the staff resolution service. SYNTHETIC ONLY.

One gateway transaction per call over the `m05.staff` statement keys, as an actor context
holding the staff capability (the gateways decide authorisation again: FORBIDDEN before any
read unless the actor is active with read and act). An accepted `apply` appends its
`m05_av_staff_action` observation in the SAME transaction as the gateway call (the E3a
precedent; the SQL gateway cannot append, M02's append is runtime-only), so the record and
its event commit or roll back together. Database refusals are re-raised unchanged.

Privacy: no limitation text, reason text or member identifiers are logged.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any, Final
from uuid import UUID

from psycopg.types.json import Jsonb

from haloflow.m01.context import PrincipalKind, TenantContext
from haloflow.m02.observation import EventFoundation, Observation, TransactionBinding
from haloflow.m05.av_statements import STAFF_CAPABILITY, STAFF_KEYS
from haloflow.m05.intake import _attribution

__all__ = ["AppointmentVerificationStaffService", "StaffRefused"]

_ISO: Final = "%Y-%m-%dT%H:%M:%S.%fZ"


class StaffRefused(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class AppointmentVerificationStaffService:
    __slots__ = ("__foundation",)

    def __init__(self, foundation: EventFoundation) -> None:
        self.__foundation = foundation

    def __repr__(self) -> str:
        return "AppointmentVerificationStaffService()"

    def _admit(self, context: TenantContext) -> None:
        if context.principal.kind is not PrincipalKind.ACTOR:
            raise StaffRefused("PRINCIPAL_NOT_ACTOR")
        if STAFF_CAPABILITY not in context.capabilities:
            raise StaffRefused("CAPABILITIES_INVALID")

    async def _call(self, binding: TransactionBinding, key: str,
                    fields: Mapping[str, Any]) -> dict[str, Any]:
        command = {"schema_version": 1, **fields, "attribution": _attribution(binding.context)}
        rows = await binding.handle.fetch_all(key, {"command": Jsonb(command)})
        if len(rows) != 1 or not isinstance(rows[0][0], Mapping):
            raise StaffRefused("RESULT_INVALID")
        return dict(rows[0][0])

    async def prepare(self, context: TenantContext, **fields: Any) -> dict[str, Any]:
        self._admit(context)
        return await self.__foundation.run_in_transaction(
            context, lambda b: self._call(b, STAFF_KEYS["prepare"], fields))

    async def packet(self, context: TenantContext, **fields: Any) -> dict[str, Any]:
        self._admit(context)
        return await self.__foundation.run_in_transaction(
            context, lambda b: self._call(b, STAFF_KEYS["packet"], fields))

    async def indicator(self, context: TenantContext, **fields: Any) -> dict[str, Any]:
        self._admit(context)
        return await self.__foundation.run_in_transaction(
            context, lambda b: self._call(b, STAFF_KEYS["indicator"], fields))

    async def apply(self, context: TenantContext, **fields: Any) -> dict[str, Any]:
        """The staff action and, when accepted, its observation - one transaction."""
        self._admit(context)

        async def body(binding: TransactionBinding) -> dict[str, Any]:
            result = await self._call(binding, STAFF_KEYS["apply"], fields)
            event = result.get("event")
            if result.get("outcome") == "ok" and isinstance(event, Mapping):
                occurred = event.get("occurred_at")
                await self.__foundation.append_observation_in(binding, Observation(
                    event_id=UUID(str(event["event_id"])), event_type=str(event["event_type"]),
                    contract_version=1, correlation_id=UUID(str(fields["appointment_ref"])),
                    producer_dedupe_key=str(event["dedupe_key"]), links=(),
                    metadata=dict(event["metadata"]),
                    patient_id=UUID(str(event["patient_id"])) if event.get("patient_id") else None,
                    occurred_at=(datetime.strptime(str(occurred), _ISO).replace(tzinfo=UTC)
                                 if isinstance(occurred, str) else None),
                    source_time_quality="trusted"))
            return result

        return await self.__foundation.run_in_transaction(context, body)
