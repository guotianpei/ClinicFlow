"""The voice profile's synthetic fixtures (VB1 CP7b, design v1r4 4.1). SYNTHETIC ONLY.

The single production source of the voice install's clinic: its binding row, its one line, the
two synthetic patients and the unknown caller, display fields and slot generation. Every phone,
name, date of birth, practice and slot below is invented. The installer writes `binding_row()`
and `line()` (never a credential); the voice runtime builds its per-lifespan simulator from
`sim_clinic(now)` and resolves callers with `sim_caller`.

Slot identity is `(start_utc, department_id, provider_id)`; `slot_ref` is derived from it, so
two lifespans generate the same ref for the same slot (the restart taint keys on identity).
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, time, timedelta
from typing import Any, Final
from zoneinfo import ZoneInfo

from haloflow.m05.vb_contract import ClinicBinding, DepartmentBinding, Slot, VisitBinding
from haloflow.synthetic.vb_scheduler_sim import SimClinic, SimPatient
from haloflow.synthetic.vb_simulator import SimCaller

CLINIC_ID: Final = "syn-voice-clinic"
PRACTICE_ID: Final = "SYN-VOICE-P"
SIM_PROFILE: Final = "athena-sim"          # owner decision 2026-12-05: athenahealth first
LINE_ID: Final = "LINE-SYN-VOICE-1"
DEPARTMENT_ID: Final = "D-SYN"
TIME_ZONE: Final = "America/New_York"
PROVIDER_ID: Final = "PR-SYN-1"
LOCATION_ID: Final = "L-SYN-1"
VISIT_TYPE_ID: Final = "VT-1"
VENDOR_VISIT_TYPE_ID: Final = "VVT-1"
PROVIDER_DISPLAY: Final = "Dr. Synthetic Voice"
LOCATION_DISPLAY: Final = "Synthetic Voice Clinic"
CALLBACK_TEXT: Final = "within one business day"
#: the binding's `updated_at` (a fixed instant, so the installed state is deterministic)
CONFIGURED_AT: Final = "2026-12-01T00:00:00Z"

#: caller key -> (patient_ref, phone, display name, date of birth); UNKNOWN has no record
_CALLERS: Final = {"P1": ("P-SYN-1", "+15550110001", "Synthetic Voice One", "1970-01-01"),
                   "P2": ("P-SYN-2", "+15550110002", "Synthetic Voice Two", "1971-02-02")}
UNKNOWN_PHONE: Final = "+15550110099"
UNKNOWN_DOB: Final = "1980-08-08"
CALLERS: Final = ("P1", "P2", "UNKNOWN")
PATIENTS: Final = {key: ref for key, (ref, _p, _n, _d) in _CALLERS.items()}

SLOT_DAYS: Final = 14
SLOT_FROM: Final = time(9, 0)
SLOT_TO: Final = time(16, 0)
SLOT_MINUTES: Final = 30

#: open hours admit ONE slot per weekday (09:00 local), about ten offers per availability step.
#: Measured at CP7b: the frozen R6 rule predicate in m05_vb_offer_mint probes
#: pg_timezone_names once per offer (~85 ms each on macOS), so minting all ~140 generated slots
#: took ~12 s and an in-flight call could not drain within t_http. Slot generation (4.4) is
#: unchanged; only the clinic's synthetic rules narrow what is offered.
RULES: Final = {"open_hours": {DEPARTMENT_ID: ["09:00", "09:30"]}, "lead_time_minutes": 60,
                "horizon_days": 400, "eligible_providers": [PROVIDER_ID],
                "departments": [DEPARTMENT_ID], "locations": [LOCATION_ID],
                "offer_ttl_seconds": 600}


def slot_ref(start_utc: datetime, department_id: str, provider_id: str) -> str:
    """`S-<dept>-<provider>-<YYYYmmddTHHMMZ>` of the slot identity (start in UTC)."""
    if start_utc.tzinfo is None:
        raise ValueError("start_utc must be timezone-aware")
    return f"S-{department_id}-{provider_id}-{start_utc.astimezone(UTC):%Y%m%dT%H%MZ}"


def generate_slots(now: datetime) -> dict[str, Slot]:
    """Weekday slots of SLOT_MINUTES from 09:00 to 16:00 local, on the SLOT_DAYS calendar days
    after `now`'s local date (today included), keyed by slot_ref."""
    zone = ZoneInfo(TIME_ZONE)
    today = now.astimezone(zone).date()
    out: dict[str, Slot] = {}
    for d in range(SLOT_DAYS + 1):
        day = today + timedelta(days=d)
        if day.weekday() >= 5:
            continue
        local = datetime.combine(day, SLOT_FROM, tzinfo=zone)
        end_of_day = datetime.combine(day, SLOT_TO, tzinfo=zone)
        while local < end_of_day:
            start = local.astimezone(UTC)
            ref = slot_ref(start, DEPARTMENT_ID, PROVIDER_ID)
            out[ref] = Slot(ref, PRACTICE_ID, start, start + timedelta(minutes=SLOT_MINUTES),
                            DEPARTMENT_ID, PROVIDER_ID, LOCATION_ID, (VENDOR_VISIT_TYPE_ID,))
            local += timedelta(minutes=SLOT_MINUTES)
    return out


def clinic_binding() -> ClinicBinding:
    return ClinicBinding(CLINIC_ID, PRACTICE_ID, (DepartmentBinding(DEPARTMENT_ID, TIME_ZONE),),
                         (VisitBinding(VISIT_TYPE_ID, VENDOR_VISIT_TYPE_ID),))


def binding() -> dict[str, Any]:
    """The m05_vb_clinic_bindings row the installer writes (column -> value)."""
    return {"clinic_id": CLINIC_ID, "practice_id": PRACTICE_ID, "profile": SIM_PROFILE,
            "binding": json.dumps({"departments": {DEPARTMENT_ID: TIME_ZONE},
                                   "visit_types": {VISIT_TYPE_ID: VENDOR_VISIT_TYPE_ID}},
                                  sort_keys=True),
            "rules": json.dumps(RULES, sort_keys=True), "callback_text": CALLBACK_TEXT,
            "updated_at": CONFIGURED_AT}


def line() -> dict[str, str]:
    """The single m05_vb_lines row the installer writes."""
    return {"line_id": LINE_ID, "clinic_id": CLINIC_ID}


def sim_clinic(now: datetime) -> SimClinic:
    """A fresh in-memory clinic for one lifespan (slots generated from `now`)."""
    return SimClinic(CLINIC_ID, PRACTICE_ID, generate_slots(now),
                     {ref: SimPatient(ref, phone, name, dob)
                      for ref, phone, name, dob in _CALLERS.values()},
                     provider_display={PROVIDER_ID: PROVIDER_DISPLAY},
                     location_display={LOCATION_ID: LOCATION_DISPLAY})


def sim_caller(key: str) -> SimCaller:
    """The server-side caller resolution of the served simulator route (P1, P2, UNKNOWN)."""
    if type(key) is not str or key not in CALLERS:
        raise ValueError("unknown synthetic caller")
    if key == "UNKNOWN":
        return SimCaller(UNKNOWN_PHONE, UNKNOWN_DOB, VISIT_TYPE_ID)
    _ref, phone, _name, dob = _CALLERS[key]
    return SimCaller(phone, dob, VISIT_TYPE_ID)
