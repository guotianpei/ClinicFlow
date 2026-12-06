"""VB1 test support: a REAL t238 tenant, synthetic fixtures (v1r5 section 10), gateway calls as
the runtime role, owner-role DML for the storage controls, and the simulator clinics.

SYNTHETIC ONLY: every phone, name, DOB, patient, credential and slot below is invented.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any, Final

import d3c3_support as z
import hx1_support as h
import m02_support
import psycopg
import sa_support as sa
from psycopg import sql

from haloflow.m05.vb_contract import ClinicBinding, DepartmentBinding, Slot, VisitBinding
from haloflow.synthetic.vb_scheduler_sim import SimClinic, SimPatient, VbSchedulerSim

VB1_TARGET: Final = 238
OWNER: Final = "haloflow_m05_owner"
SKELETON: Final = "VB1 skeleton"

# --- synthetic fixtures (v1r5 section 10) ------------------------------------------------------

CLINIC_A: Final = "syn-clinic-a"
CLINIC_B: Final = "syn-clinic-b"
PRACTICE_A: Final = "SYN-PA"
PRACTICE_B: Final = "SYN-PB"
NY: Final = "America/New_York"
AZ: Final = "America/Phoenix"
LINES: Final = {"LINE-A1": CLINIC_A, "LINE-A2": CLINIC_A, "LINE-B1": CLINIC_B}
#: raw synthetic bearer tokens (test-only); only their SHA-256 is stored (R1)
TOKENS: Final = {"CRED-A": "vb1-syn-token-a-" + "a1" * 24, "CRED-A-OLD": "vb1-syn-token-a-old-"
                 + "a0" * 22, "CRED-B": "vb1-syn-token-b-" + "b1" * 24}
CRED_IDS: Final = {"CRED-A": "00000000-0000-4000-8000-0000000c0001",
                   "CRED-A-OLD": "00000000-0000-4000-8000-0000000c0000",
                   "CRED-B": "00000000-0000-4000-8000-0000000c0002"}
PROVIDER_DISPLAY: Final = "Dr. Synthetic Rivera"
LOCATION_DISPLAY: Final = "Synthetic Clinic A, Suite 2"
PATIENTS_A: Final = (("P1", "+15550100001", "Synthetic Alex One", "1970-01-01"),
                     ("P2", "+15550100002", "Synthetic Blair Two", "1971-02-02"),
                     ("P3", "+15550100002", "Synthetic Casey Three", "1972-03-03"))
PATIENTS_B: Final = (("P9", "+15550100009", "Synthetic Drew Nine", "1979-09-09"),)
UNKNOWN_PHONE: Final = "+15550100099"


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _utc(y: int, mo: int, d: int, hh: int, mm: int) -> datetime:
    return datetime(y, mo, d, hh, mm, tzinfo=UTC)


def _slots(clinic: str) -> dict[str, Slot]:
    """Ordinary day, spring-forward, fall-back (both 01:30 instants) and D-AZ slots."""
    if clinic == CLINIC_B:
        return {"SLOT-B-0001": Slot("SLOT-B-0001", PRACTICE_B, _utc(2027, 3, 15, 15, 0),
                                    _utc(2027, 3, 15, 15, 30), "D-B", "PR-B", "L-B",
                                    ("VVT-1",))}
    spec = (
        ("SLOT-NY-0001", 2027, 3, 15, 14, 30, "D-NY", "PR-1"),   # 10:30 EDT ordinary day
        ("SLOT-NY-0002", 2027, 3, 15, 15, 0, "D-NY", "PR-1"),
        ("SLOT-NY-0003", 2027, 3, 15, 14, 30, "D-NY", "PR-2"),   # PR-2 not eligible
        ("SLOT-NY-SPRING", 2027, 3, 14, 14, 0, "D-NY", "PR-1"),  # spring-forward day
        ("SLOT-NY-FOLD1", 2027, 11, 7, 5, 30, "D-NY", "PR-1"),   # 01:30 EDT (-04:00)
        ("SLOT-NY-FOLD2", 2027, 11, 7, 6, 30, "D-NY", "PR-1"),   # 01:30 EST (-05:00)
        ("SLOT-AZ-0001", 2027, 3, 15, 17, 0, "D-AZ", "PR-1"),    # 10:00 MST, no DST
    )
    return {ref: Slot(ref, PRACTICE_A, _utc(y, mo, d, hh, mm),
                      _utc(y, mo, d, hh, mm) + timedelta(minutes=30), dept, prov, "L-1",
                      ("VVT-1",))
            for ref, y, mo, d, hh, mm, dept, prov in spec}


def sim_clinics() -> dict[str, SimClinic]:
    a = SimClinic(CLINIC_A, PRACTICE_A, _slots(CLINIC_A),
                  {p: SimPatient(p, ph, n, dob) for p, ph, n, dob in PATIENTS_A},
                  provider_display={"PR-1": PROVIDER_DISPLAY, "PR-2": "Dr. Synthetic Second"},
                  location_display={"L-1": LOCATION_DISPLAY})
    b = SimClinic(CLINIC_B, PRACTICE_B, _slots(CLINIC_B),
                  {p: SimPatient(p, ph, n, dob) for p, ph, n, dob in PATIENTS_B},
                  provider_display={"PR-B": "Dr. Synthetic B"},
                  location_display={"L-B": "Synthetic Clinic B"})
    return {CLINIC_A: a, CLINIC_B: b}


def simulator(profile: str) -> VbSchedulerSim:
    assert profile in ("athena-sim", "generic-sim")
    return VbSchedulerSim(profile, sim_clinics())  # type: ignore[arg-type]


def binding(clinic: str = CLINIC_A) -> ClinicBinding:
    if clinic == CLINIC_B:
        return ClinicBinding(CLINIC_B, PRACTICE_B, (DepartmentBinding("D-B", NY),),
                             (VisitBinding("VT-1", "VVT-1"),))
    return ClinicBinding(CLINIC_A, PRACTICE_A,
                         (DepartmentBinding("D-NY", NY), DepartmentBinding("D-AZ", AZ)),
                         (VisitBinding("VT-1", "VVT-1"),))


RULES_A: Final = {"open_hours": {"D-NY": ["08:00", "17:00"], "D-AZ": ["08:00", "17:00"]},
                  "lead_time_minutes": 60, "horizon_days": 400,
                  "eligible_providers": ["PR-1"], "departments": ["D-NY", "D-AZ"],
                  "locations": ["L-1"], "offer_ttl_seconds": 600}


def seed_sql(profile: str = "athena-sim") -> str:
    """Admin-applied synthetic configuration: bindings, lines, credentials (hashes only)."""
    now = "2027-01-01T00:00:00Z"
    b_a = {"departments": {"D-NY": NY, "D-AZ": AZ}, "visit_types": {"VT-1": "VVT-1"}}
    b_b = {"departments": {"D-B": NY}, "visit_types": {"VT-1": "VVT-1"}}
    rules_b = {**RULES_A, "eligible_providers": ["PR-B"], "departments": ["D-B"],
               "locations": ["L-B"], "open_hours": {"D-B": ["08:00", "17:00"]}}

    def j(v: object) -> str:
        return json.dumps(v, sort_keys=True).replace("'", "''")

    rows = [
        "INSERT INTO {schema}.m05_vb_clinic_bindings (clinic_id, practice_id, profile, binding,"
        f" rules, callback_text, updated_at) VALUES ('{CLINIC_A}', '{PRACTICE_A}', '{profile}',"
        f" '{j(b_a)}'::jsonb, '{j(RULES_A)}'::jsonb, 'within one business day', '{now}'),"
        f" ('{CLINIC_B}', '{PRACTICE_B}', '{profile}', '{j(b_b)}'::jsonb,"
        f" '{j(rules_b)}'::jsonb, NULL, '{now}');",
        "INSERT INTO {schema}.m05_vb_lines (line_id, clinic_id) VALUES "
        + ", ".join(f"('{line}', '{clinic}')" for line, clinic in LINES.items()) + ";",
        "INSERT INTO {schema}.m05_vb_integrations (credential_id, token_sha256, line_ids,"
        " valid_from, valid_until, replaces_credential_id, created_at) VALUES"
        f" ('{CRED_IDS['CRED-A-OLD']}', '{sha(TOKENS['CRED-A-OLD'])}', ARRAY['LINE-A1','LINE-A2'],"
        f" '2026-06-01T00:00:00Z', '2027-06-01T00:00:00Z', NULL, '{now}'),"
        f" ('{CRED_IDS['CRED-A']}', '{sha(TOKENS['CRED-A'])}', ARRAY['LINE-A1'],"
        f" '2026-12-01T00:00:00Z', NULL, '{CRED_IDS['CRED-A-OLD']}', '{now}'),"
        f" ('{CRED_IDS['CRED-B']}', '{sha(TOKENS['CRED-B'])}', ARRAY['LINE-B1'],"
        f" '2026-12-01T00:00:00Z', NULL, NULL, '{now}');",
    ]
    return "\n".join(rows) + "\n"


# --- composition and installs ------------------------------------------------------------------


def vb1_registry() -> Any:
    from haloflow.synthetic.composition import build_synthetic_registry

    return build_synthetic_registry(**z._flags(), include_d3c3=True,  # noqa: SLF001
                                    include_hx1=True, include_vb1=True)


def vb1_catalog() -> Any:
    from haloflow.synthetic.composition import build_synthetic_catalog

    return build_synthetic_catalog(**z._flags(), include_d3c3=True,  # noqa: SLF001
                                   include_vb1=True)


class VB1Install(h.HX1Install):
    """A synthetic tenant PROVISIONED at the VB1 target (t238), seeded with the fixtures."""

    profile: str = "athena-sim"

    @property
    def runtime_target(self) -> int:
        return int(vb1_registry().target_version)

    def runtime_registry(self) -> Any:
        return vb1_registry()

    def runtime_catalog(self) -> Any:
        return vb1_catalog()

    def require(self) -> None:
        if not self._attempted:
            self._attempted = True
            try:
                import d3c_support as c
                import el2_support as e2
                import sh2_support as sh2
                import si_support as si
                from staff_support import staff_manifest

                from haloflow.m05.av_emr_units import D3C3_TEST_PROFILE_SQL
                from haloflow.m05.av_extract_units import D3C2_TEST_PROFILE_SQL
                from haloflow.m05.av_staff_units import D3C_TEST_PROFILE_SQL

                registry = vb1_registry()
                assert int(registry.target_version) == VB1_TARGET, registry.target_version
                m02_support.provision_sync(self.ids, registry, self.tenant,
                                           supported=frozenset({VB1_TARGET}),
                                           manifest=staff_manifest())
                sa.admin(self, sa.SA_TEST_PROFILE_SQL.format(schema=self.schema))
                sa.admin(self, si.si_test_profile_sql().format(schema=self.schema))
                c.apply_e_chain_profiles(self)
                sa.admin(self, D3C_TEST_PROFILE_SQL.format(schema=self.schema))
                sa.admin(self, D3C2_TEST_PROFILE_SQL.format(schema=self.schema))
                sa.admin(self, D3C3_TEST_PROFILE_SQL.format(schema=self.schema))
                sh2.settings_raw(self, clinic_display_name=sh2.CLINIC, clinic_tz=e2.NY)
                sa.admin(self, seed_sql(self.profile).replace("{schema}", self.schema))
            except Exception as error:  # noqa: BLE001 - reported in each row's body
                self._error = error
        if self._error is not None:
            code = getattr(self._error, "reason_code", None)
            raise AssertionError(
                f"VB1 test installation failed: {type(self._error).__name__}"
                + (f" ({code})" if code else "")) from self._error


def t238_install(request: Any, ids: m02_support.Identities,
                 reset: Callable[[tuple[str, str]], None], label: str = "",
                 profile: str = "athena-sim") -> Iterator[VB1Install]:
    tenant = m02_support.tenant_for(f"{request.module.__name__}:{label}:{request.node.name}")
    reset(tenant)
    try:
        inst = VB1Install(ids, tenant)
        inst.profile = profile
        inst.require()
        assert h.recorded_version(inst) == VB1_TARGET, h.recorded_version(inst)
        yield inst
    finally:
        reset(tenant)


# --- database access -----------------------------------------------------------------------------


def gw(inst: Any, name: str, command: dict[str, Any], *, rollback: bool = False) -> dict[str, Any]:
    """One call of `m05_vb_<name>(jsonb)` as the runtime role (committed unless `rollback`).
    Returns {"outcome": "success", "value": <jsonb>} or {"outcome": "error", sqlstate, message}."""
    statement = sql.SQL("SELECT {}.{}(%s::jsonb)").format(
        sql.Identifier(inst.schema), sql.Identifier(f"m05_vb_{name}"))
    with psycopg.connect(inst.ids.logins[sa.RUNTIME], autocommit=True) as conn:
        conn.execute(sql.SQL("SET ROLE {}").format(sql.Identifier(sa.RUNTIME)))
        try:
            with conn.transaction(force_rollback=rollback):
                conn.execute("SELECT set_config('app.tenant_id', %s, true)", (inst.tenant_id,))
                row = conn.execute(statement, (json.dumps(command),)).fetchone()
            return {"outcome": "success", "value": None if row is None else row[0]}
        except psycopg.Error as error:
            return {"outcome": "error", "sqlstate": error.sqlstate,
                    "message": error.diag.message_primary}


def as_role(inst: Any, role: str, statement: str, params: tuple[Any, ...] = ()) -> dict[str, Any]:
    """Run one statement (with `{schema}` replaced) as `role` from the admin login, committed."""
    text = statement.replace("{schema}", inst.schema)
    with psycopg.connect(inst.ids.admin, autocommit=True) as conn:
        conn.execute(sql.SQL("SET ROLE {}").format(sql.Identifier(role)))
        try:
            with conn.transaction():
                cur = conn.execute(text.encode("utf-8"), params)
                rows = cur.fetchall() if cur.description else []
            return {"outcome": "success", "rows": rows}
        except psycopg.Error as error:
            return {"outcome": "error", "sqlstate": error.sqlstate,
                    "message": error.diag.message_primary}


def q(inst: Any, statement: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
    import d3a_support as d

    return list(d.q(inst, statement.replace("{schema}", inst.schema), params))


def is_skeleton(outcome: dict[str, Any]) -> bool:
    return (outcome.get("outcome") == "error" and outcome.get("sqlstate") == "P0001"
            and outcome.get("message") == SKELETON)


__all__ = ["CLINIC_A", "CLINIC_B", "CRED_IDS", "LINES", "OWNER", "TOKENS", "VB1_TARGET",
           "VB1Install", "as_role", "binding", "gw", "is_skeleton", "q", "seed_sql", "sha",
           "sim_clinics", "simulator", "t238_install", "vb1_catalog", "vb1_registry"]
