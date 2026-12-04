"""Appointment verification D3c-1: the fixed staff-facing label table (GOV-04). SYNTHETIC ONLY.

Every user-facing string of the staff packet and the indicator comes from this closed table
(W17 asserts no label matches the payment / coverage wording the governance rule forbids, and
that every packet label key is one of these). No clinical or payment wording; the labels name
the verification work, never an entitlement.
"""

from __future__ import annotations

from types import MappingProxyType
from typing import Final

LABELS: Final = MappingProxyType({
    "obligation.verification": "Verification needed",
    "obligation.clarification": "Clarification needed",
    "obligation.disposition": "Clinic decision needed",
    "obligation.handoff_auth": "Authorization hand-off",
    "obligation.documentation": "Documentation needed",
    "state.open": "Open",
    "state.waiting": "Waiting",
    "state.closed": "Closed",
    "route.staff_only": "Staff check",
    "route.automatic_available": "Automatic check",
    "route.none": "No route",
    "route.unavailable": "Route unavailable",
    "channel.payer_phone": "Payer phone",
    "channel.payer_portal": "Payer portal",
    "channel.payer_fax": "Payer fax",
    "channel.patient_provided": "Patient provided",
    "channel.emr_record": "EMR record",
    "channel.other": "Other channel",
    "evidence.accepted": "Recorded",
    "evidence.rejected": "Not usable",
    "indicator.verified": "Verified",
    "indicator.disposition_based": "Clinic decision recorded",
    "indicator.follow_up": "Follow-up needed",
    "question.M": "Membership",
    "question.B": "Service benefit",
    "question.N": "Network participation",
    "question.A": "Authorization requirement",
    "question.policy": "Service category",
    "capture.finding": "Finding",
    "capture.observed_at": "Observed at",
    "capture.channel": "Channel",
    "capture.scope.provider": "Provider",
    "capture.scope.procedure_code": "Procedure code",
    "capture.reference": "Reference",
    "capture.type": "Decision",
    "capture.reason": "Reason",
    "capture.remaining": "Remaining questions",
    "capture.dim": "Clarified item",
    "capture.value": "Clarified value",
    "disposition.proceed_self_pay_acknowledged": "Proceed, self-pay acknowledged",
    "disposition.proceed_clinic_risk": "Proceed at clinic risk",
    "disposition.reschedule": "Reschedule",
    "disposition.cancel_visit": "Cancel visit",
})

__all__ = ["LABELS"]
