"""P1b CP-B / CP-C: pure athenahealth mapping helpers (no I/O). SYNTHETIC / FIXTURES ONLY.

Governing: `claude_p1b-cpbc-plan-v1r4-2026-12-30.md` (Codex ALIGN 88f2a3fb) sections 2.5-2.8:
strict athena ids, local date/time to UTC in the bound department zone (DST gap/fold refused),
duration, status, the slot-reference codec `ath1.<practice>.<department>.<appointmentid>`, the
pagination limits and caps (2.6/2.6a) and the field inventory F01-F39 (2.7).
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Final, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

#: the four provenance labels of plan 2.7 (exactly one per entry; `export:p<N>` carries a page)
PROVENANCE_KINDS: Final = ("export", "binding", "design", "synthetic fixture / unverified")

#: literal limits and page caps of plan 2.6a (no override)
LIMITS: Final[Mapping[str, tuple[int, int]]] = {
    "open": (500, 10),
    "patients": (50, 2),
    "patient_appointments": (500, 4),
}
#: duration bound of plan 2.7 F38, minutes
MAX_DURATION: Final = 480

_ID: Final = re.compile(r"[1-9][0-9]{0,9}", re.ASCII)
_DATE: Final = re.compile(r"([0-9]{2})/([0-9]{2})/([0-9]{4})", re.ASCII)
_TIME: Final = re.compile(r"([01][0-9]|2[0-3]):([0-5][0-9])", re.ASCII)
_DURATION: Final = re.compile(r"[1-9][0-9]{0,2}", re.ASCII)
_SLOT_REF: Final = re.compile(r"ath1\.([1-9][0-9]{0,9})\.([1-9][0-9]{0,9})\.([1-9][0-9]{0,9})",
                              re.ASCII)
_ACTIVE: Final = frozenset({"f"})
_INACTIVE: Final = frozenset({"x", "o", "2", "3", "4"})
_U: Final = "synthetic fixture / unverified"


@dataclass(frozen=True)
class FieldEntry:
    """One (endpoint, source field) entry of the plan 2.7 inventory."""

    entry_id: str
    endpoint: str
    source: str
    target: str
    provenance: str
    frozen: bool


def _f(entry_id: str, endpoint: str, source: str, target: str, provenance: str) -> FieldEntry:
    return FieldEntry(entry_id, endpoint, source, target, provenance, provenance != _U)


#: the plan 2.7 inventory F01-F39 (`frozen` is False exactly for the unverified fixture shapes)
FIELD_MAP: Final[tuple[FieldEntry, ...]] = (
    _f("F01", "p1 open item", "appointmentid", "Slot.slot_ref", _U),
    _f("F02", "p1 open item", "departmentid", "Slot.department_id", _U),
    _f("F03", "p1 open item", "date+starttime", "Slot.start_utc", _U),
    _f("F04", "p1 open item", "duration", "Slot.end_utc", _U),
    _f("F05", "p1 open item", "providerid", "Slot.provider_id", _U),
    _f("F06", "p1 open item", "appointmenttypeid", "Slot.visit_type_ids", _U),
    _f("F07", "p1 envelope", "appointments,totalcount,next", "pagination", "export:p1"),
    _f("F08", "p3 GET detail", "appointmentid", "Appointment.appointment_ref", "export:p3"),
    _f("F09", "p3 GET detail", "patientid", "Appointment.patient_ref", "export:p3"),
    _f("F10", "p3 GET detail", "appointmentstatus", "Appointment.status", "export:p3"),
    _f("F11", "p3 GET detail", "date+starttime", "Appointment.start_utc", "export:p3"),
    _f("F12", "p3 GET detail", "duration", "Appointment.end_utc", "export:p3"),
    _f("F13", "p3 GET detail", "departmentid", "Appointment.department_id", "export:p3"),
    _f("F14", "p3 GET detail", "providerid", "Appointment.provider_id", "export:p3"),
    _f("F15", "p3 GET detail", "appointmenttypeid", "Appointment.visit_type_ids", "export:p3"),
    _f("F16", "p3 GET reply", "envelope", "parse precondition", _U),
    _f("F17", "p5 item", "appointmentid", "Appointment.appointment_ref", _U),
    _f("F18", "p5 item", "patientid", "Appointment.patient_ref", _U),
    _f("F19", "p5 item", "appointmentstatus", "Appointment.status", _U),
    _f("F20", "p5 item", "date+starttime", "Appointment.start_utc", _U),
    _f("F21", "p5 item", "duration", "Appointment.end_utc", _U),
    _f("F22", "p5 item", "departmentid", "Appointment.department_id", _U),
    _f("F23", "p5 item", "providerid", "Appointment.provider_id", _U),
    _f("F24", "p5 item", "appointmenttypeid", "Appointment.visit_type_ids", _U),
    _f("F25", "p5 envelope", "appointments,totalcount,next", "pagination", "export:p5"),
    _f("F26", "p6 patients item", "patientid", "Candidate.patient_ref", _U),
    _f("F27", "p6 patients item", "dob", "Candidate.dob", _U),
    _f("F28", "p6 patients envelope", "patients,totalcount,next", "pagination", "export:p6"),
    _f("F29", "p2 PUT reply", "appointmentid", "BookRaw.appointment_ref", "export:p2"),
    _f("F30", "p2 PUT reply", "envelope", "parse precondition", _U),
    _f("F31", "p11 status values", "f,x,o,2,3,4", "status transform", "export:p11"),
    _f("F32", "binding", "ClinicBinding.practice_id", "practice_id", "binding"),
    _f("F33", "binding", "athena.sites", "location_id,location_display", "binding"),
    _f("F34", "binding", "athena.provider_display", "provider_display", "binding"),
    _f("F35", "binding", "athena.reasons", "PUT reasonid", "binding"),
    _f("F36", "adapter", "slot_ref codec", "Slot.slot_ref format", "design"),
    _f("F37", "adapter", "location rule", "location_id", "design"),
    _f("F38", "adapter", "duration bound 1..480", "end_utc check", "design"),
    _f("F39", "adapter", "correlation_ref None", "Appointment.correlation_ref", "design"),
)


def parse_id(value: object) -> str | None:
    """Strict athena id: str fullmatching [1-9][0-9]{0,9}, or int (not bool) in 1..9999999999."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return str(value) if 1 <= value <= 9_999_999_999 else None
    if isinstance(value, str) and _ID.fullmatch(value):
        return value
    return None


def zone(name: str) -> ZoneInfo | None:
    """An IANA zone by exact name, or None."""
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return None


def local_to_utc(date: object, time: object, zone_name: str) -> datetime | None:
    """`mm/dd/yyyy` + 24 h `HH:MM` in `zone_name`; None when malformed or in a DST gap or fold."""
    if not isinstance(date, str) or not isinstance(time, str):
        return None
    d, t, z = _DATE.fullmatch(date), _TIME.fullmatch(time), zone(zone_name)
    if d is None or t is None or z is None:
        return None
    try:
        naive = datetime(int(d.group(3)), int(d.group(1)), int(d.group(2)),
                         int(t.group(1)), int(t.group(2)))
    except ValueError:
        return None
    first, second = naive.replace(tzinfo=z, fold=0), naive.replace(tzinfo=z, fold=1)
    if first.utcoffset() != second.utcoffset():
        return None  # a gap (nonexistent) or a fold (ambiguous): refused, never shifted or guessed
    try:
        return first.astimezone(UTC)
    except OverflowError:
        return None  # the UTC instant is not representable (BC-GREEN-3)


def end_utc(start: datetime, minutes: int) -> datetime | None:
    """`start + minutes`, or None when the end instant is not representable (BC-GREEN-3)."""
    try:
        return start + timedelta(minutes=minutes)
    except OverflowError:
        return None


def parse_date(value: object) -> str | None:
    """`mm/dd/yyyy` (a real date) as ISO `yyyy-mm-dd`; else None."""
    if not isinstance(value, str):
        return None
    d = _DATE.fullmatch(value)
    if d is None:
        return None
    try:
        return datetime(int(d.group(3)), int(d.group(1)), int(d.group(2))).date().isoformat()
    except ValueError:
        return None


def parse_duration(value: object) -> int | None:
    """Minutes 1..MAX_DURATION from an int (not bool) or a string [1-9][0-9]{0,2}; else None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        minutes = value
    elif isinstance(value, str) and _DURATION.fullmatch(value):
        minutes = int(value)
    else:
        return None
    return minutes if 1 <= minutes <= MAX_DURATION else None


def map_status(value: object) -> Literal["active", "inactive"] | None:
    """`f` active; `x`, `o`, `2`, `3`, `4` inactive; anything else None (uninterpretable)."""
    if not isinstance(value, str):
        return None
    if value in _ACTIVE:
        return "active"
    if value in _INACTIVE:
        return "inactive"
    return None


def encode_slot_ref(practice_id: str, department_id: str, appointment_id: str) -> str:
    ref = f"ath1.{practice_id}.{department_id}.{appointment_id}"
    if _SLOT_REF.fullmatch(ref) is None:
        raise ValueError("slot reference components must be strict athena ids")
    return ref


def decode_slot_ref(slot_ref: object) -> tuple[str, str, str] | None:
    """(practice, department, appointment id) or None when it does not fullmatch the codec."""
    if not isinstance(slot_ref, str):
        return None
    m = _SLOT_REF.fullmatch(slot_ref)
    return None if m is None else (m.group(1), m.group(2), m.group(3))


def local_date(instant: datetime, zone_name: str) -> str:
    """The `mm/dd/yyyy` local date of an aware instant in a (validated) zone."""
    z = zone(zone_name)
    assert z is not None, zone_name
    return instant.astimezone(z).strftime("%m/%d/%Y")


__all__ = ["FIELD_MAP", "LIMITS", "MAX_DURATION", "PROVENANCE_KINDS", "FieldEntry",
           "decode_slot_ref", "encode_slot_ref", "end_utc", "local_date", "local_to_utc",
           "map_status", "parse_date", "parse_duration", "parse_id", "zone"]
