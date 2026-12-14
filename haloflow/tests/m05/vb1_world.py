"""VB1 test world: owner-built, VALID states in clinic A and clinic B of one tenant, so that each
gateway can be called with actual ids, a valid worker and a live lease (Codex CP0 F1).

`build_world(inst)` inserts, per clinic, one session in every state a gateway needs:

- open: OPEN, no patient (verify_record);
- ver: VERIFIED (P1 / P9) with an unexpired unconsumed offer (offer_mint, book_intent,
  handoff_request, session_end);
- pend: VERIFIED with a pending staff_request (handoff_process, sweep_handoff);
- idle: VERIFIED, last activity 40 min before NOW (sweep_abandon);
- book: BOOKING, op INTENT leased to w1 until NOW+30 s (lease_check, book_record);
- writ: BOOKING, op WRITTEN leased to w1 (book_finalize_ok, book_finalize_unresolved);
- exp: BOOKING, op INTENT whose lease expired (recover_claim);
- term: PENDING_STAFF, op UNRESOLVED (origin w1), one free PENDING observation, one PENDING
  observation leased to w1, one item (late_receive, late_claim, late_lease_check,
  late_finish).

`valid_command(world, gateway, clinic)` is the own-clinic command; `foreign_command(...)` is
the otherwise identical command whose target id belongs to the OTHER clinic. `snapshot(inst,
clinic)` is every VB1 row of that clinic, normalised.

SYNTHETIC ONLY.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Final

import psycopg
import vb1_support as v
from psycopg import sql

from haloflow.m05.vb_commands import COMMAND_KEYS, NOT_FOUND_MESSAGE, NOT_FOUND_SQLSTATE

NOW: Final = datetime(2027, 3, 15, 13, 0, tzinfo=UTC)
WORKER: Final = "w1"


def iso(t: datetime) -> str:
    return t.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass(frozen=True)
class ClinicFixture:
    clinic: str
    line: str
    cred: str
    patient: str
    slot: str
    dept: str
    provider: str
    location: str
    tz: str
    start: datetime


FIXTURES: Final = {
    v.CLINIC_A: ClinicFixture(v.CLINIC_A, "LINE-A1", "CRED-A", "P1", "SLOT-NY-0001", "D-NY",
                              "PR-1", "L-1", v.NY, datetime(2027, 3, 15, 14, 30, tzinfo=UTC)),
    v.CLINIC_B: ClinicFixture(v.CLINIC_B, "LINE-B1", "CRED-B", "P9", "SLOT-B-0001", "D-B",
                              "PR-B", "L-B", v.NY, datetime(2027, 3, 15, 15, 0, tzinfo=UTC)),
}


@dataclass
class ClinicWorld:
    fx: ClinicFixture
    sessions: dict[str, str] = field(default_factory=dict)
    offers: dict[str, str] = field(default_factory=dict)       # session key -> offer_id
    handles: dict[str, str] = field(default_factory=dict)      # session key -> raw handle
    ops: dict[str, str] = field(default_factory=dict)          # session key -> op_id
    obs_free: str = ""
    obs_leased: str = ""
    item: str = ""


@dataclass
class World:
    clinics: dict[str, ClinicWorld]

    def other(self, clinic: str) -> str:
        return v.CLINIC_B if clinic == v.CLINIC_A else v.CLINIC_A


def canonical(fx: ClinicFixture, session_id: str, client_op_id: str, handle: str) -> str:
    """v1r5 3.2 canonical request bytes (test-side reference, independent of vb_booking)."""
    elements = ["vb1-c1", fx.clinic, session_id, client_op_id, v.sha(handle), fx.patient,
                "VT-1", fx.provider, fx.dept, fx.location, fx.slot, iso(fx.start),
                iso(fx.start + timedelta(minutes=30))]
    return json.dumps(elements, ensure_ascii=True, separators=(",", ":"))


def _owner_tx(inst: Any, statements: list[tuple[str, tuple[Any, ...]]]) -> None:
    with psycopg.connect(inst.ids.admin, autocommit=True) as conn:
        conn.execute(sql.SQL("SET ROLE {}").format(sql.Identifier(v.OWNER)))
        with conn.transaction():
            for text, params in statements:
                conn.execute(text.replace("{schema}", inst.schema).encode("utf-8"), params)


def _build_clinic(inst: Any, fx: ClinicFixture) -> ClinicWorld:
    w = ClinicWorld(fx)
    stmts: list[tuple[str, tuple[Any, ...]]] = []
    specs = {"open": ("OPEN", None, [], NOW), "ver": ("VERIFIED", fx.patient, [], NOW),
             "pend": ("VERIFIED", fx.patient, ["staff_request"], NOW),
             "idle": ("VERIFIED", fx.patient, [], NOW - timedelta(minutes=40)),
             "book": ("VERIFIED", fx.patient, [], NOW), "writ": ("VERIFIED", fx.patient, [], NOW),
             "exp": ("VERIFIED", fx.patient, [], NOW),
             "term": ("VERIFIED", fx.patient, [], NOW)}
    for key, (status, patient, reasons, last) in specs.items():
        sid = str(uuid.uuid4())
        w.sessions[key] = sid
        stmts.append(("INSERT INTO {schema}.m05_vb_call_sessions (session_id, clinic_id,"
                      " provider_call_id, line_id, status, patient_ref, handoff_reasons,"
                      " opened_at, last_activity_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                      (sid, fx.clinic, f"world-{key}-{sid[:8]}", fx.line, status, patient,
                       reasons, last - timedelta(minutes=1), last)))
    for key in ("ver", "book", "writ", "exp", "term"):
        oid, handle = str(uuid.uuid4()), f"vb1-world-handle-{uuid.uuid4().hex}"
        w.offers[key], w.handles[key] = oid, handle
        stmts.append(("INSERT INTO {schema}.m05_vb_offers (offer_id, clinic_id, session_id,"
                      " handle_sha256, patient_ref, visit_type_id, provider_id, department_id,"
                      " location_id, slot_ref, start_utc, end_utc, time_zone, expires_at,"
                      " created_at) VALUES (%s,%s,%s,%s,%s,'VT-1',%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                      (oid, fx.clinic, w.sessions[key], v.sha(handle), fx.patient, fx.provider,
                       fx.dept, fx.location, fx.slot, fx.start, fx.start + timedelta(minutes=30),
                       fx.tz, NOW + timedelta(minutes=10), NOW - timedelta(minutes=1))))
    op_specs = {"book": ("INTENT", WORKER, NOW + timedelta(seconds=30), None),
                "writ": ("WRITTEN", WORKER, NOW + timedelta(seconds=30), f"APPT-{fx.clinic}-W"),
                "exp": ("INTENT", WORKER, NOW - timedelta(seconds=5), None),
                "term": ("UNRESOLVED", None, None, None)}
    for key, (state, owner, until, ref) in op_specs.items():
        op = str(uuid.uuid4())
        w.ops[key] = op
        sid = w.sessions[key]
        canon = canonical(fx, sid, f"world-{key}", w.handles[key])
        terminal = state == "UNRESOLVED"
        response = json.dumps({"v": "vb1-r1", "kind": "OP_UNRESOLVED", "op_id": op,
                               "client_op_id": f"world-{key}", "retryable": False,
                               "session_after": "PENDING_STAFF", "callback": None,
                               "text": "world"}, separators=(",", ":")) if terminal else None
        stmts += [
            ("INSERT INTO {schema}.m05_vb_operations (op_id, clinic_id, session_id, client_op_id,"
             " offer_id, state, origin_worker, lease_owner, lease_until, canonical, digest,"
             " op_ref, appointment_ref, response_json, terminal_at, book_started_at, created_at)"
             " VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
             (op, fx.clinic, sid, f"world-{key}", w.offers[key], state, WORKER, owner, until,
              canon, hashlib.sha256(canon.encode()).hexdigest(), uuid.uuid4().hex, ref, response,
              NOW - timedelta(minutes=1) if terminal else None, NOW - timedelta(minutes=2),
              NOW - timedelta(minutes=2))),
            ("UPDATE {schema}.m05_vb_offers SET consumed_by_op = %s WHERE offer_id = %s",
             (op, w.offers[key])),
        ]
        if terminal:
            stmts.append(("UPDATE {schema}.m05_vb_call_sessions SET status = 'PENDING_STAFF',"
                          " last_op_id = %s, outcome_mode = 'SIMULATED', finalized_at = %s"
                          " WHERE session_id = %s", (op, NOW - timedelta(minutes=1), sid)))
        else:
            stmts.append(("UPDATE {schema}.m05_vb_call_sessions SET status = 'BOOKING',"
                          " active_op_id = %s, last_op_id = %s WHERE session_id = %s",
                          (op, op, sid)))
    w.obs_free, w.obs_leased, w.item = str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4())
    sid, op = w.sessions["term"], w.ops["term"]
    stmts += [
        ("INSERT INTO {schema}.m05_vb_late_observations (obs_id, clinic_id, session_id, op_id,"
         " kind, appointment_ref, received_at, status, attempts, lease_owner, lease_until)"
         " VALUES (%s,%s,%s,%s,'CONFLICT',NULL,%s,'PENDING',0,NULL,NULL),"
         " (%s,%s,%s,%s,'REJECTED',NULL,%s,'PENDING',1,%s,%s)",
         (w.obs_free, fx.clinic, sid, op, NOW - timedelta(seconds=30), w.obs_leased, fx.clinic,
          sid, op, NOW - timedelta(seconds=30), WORKER, NOW + timedelta(seconds=30))),
        ("INSERT INTO {schema}.m05_vb_items (item_id, clinic_id, session_id, reason,"
         " discriminator, op_id, created_at) VALUES (%s,%s,%s,'write_unconfirmed_ambiguous',"
         " '',%s,%s)", (w.item, fx.clinic, sid, op, NOW - timedelta(minutes=1))),
    ]
    _owner_tx(inst, stmts)
    return w


def build_world(inst: Any) -> World:
    return World({c: _build_clinic(inst, fx) for c, fx in FIXTURES.items()})


def _auth(fx: ClinicFixture) -> dict[str, str]:
    return {"token_sha256": v.sha(v.TOKENS[fx.cred]), "line_id": fx.line}


def _offer_spec(fx: ClinicFixture) -> dict[str, str]:
    return {"handle_sha256": v.sha(f"vb1-world-new-{uuid.uuid4().hex}"), "slot_ref": fx.slot,
            "provider_id": fx.provider, "department_id": fx.dept, "location_id": fx.location,
            "start_utc": iso(fx.start), "end_utc": iso(fx.start + timedelta(minutes=30)),
            "time_zone": fx.tz}


def command(world: World, gateway: str, clinic: str, target: str | None = None) -> dict[str, Any]:
    """The command of `gateway` issued by `clinic` (identity), aimed at the ids of `target`
    (default: the same clinic). target != clinic is the foreign-id negative."""
    me = world.clinics[clinic]
    tg = world.clinics[target or clinic]
    fx, now = me.fx, iso(NOW)
    s, ops = tg.sessions, tg.ops
    cmds: dict[str, dict[str, Any]] = {
        "m05_vb_session_open": {"auth": _auth(fx), "now": now,
                                "provider_call_id": f"world-new-{uuid.uuid4().hex[:12]}",
                                "body_clinic_id": None},
        "m05_vb_verify_record": {"auth": _auth(fx), "now": now, "session_id": s["open"],
                                 "result": {"kind": "VERIFIED", "patient_ref": tg.fx.patient}},
        "m05_vb_offer_mint": {"auth": _auth(fx), "now": now, "session_id": s["ver"],
                              "visit_type_id": "VT-1", "offers": [_offer_spec(tg.fx)]},
        "m05_vb_book_intent": {"auth": _auth(fx), "now": now, "session_id": s["ver"],
                               "client_op_id": "world-new-op", "handle_sha256":
                               v.sha(tg.handles["ver"]),
                               "canonical": canonical(tg.fx, s["ver"], "world-new-op",
                                                      tg.handles["ver"]),
                               "digest": hashlib.sha256(canonical(
                                   tg.fx, s["ver"], "world-new-op",
                                   tg.handles["ver"]).encode()).hexdigest(),
                               "worker_id": WORKER},
        "m05_vb_lease_check": {"clinic_id": fx.clinic, "now": now, "op_id": ops["book"],
                               "worker_id": WORKER},
        "m05_vb_book_record": {"clinic_id": fx.clinic, "now": now, "op_id": ops["book"],
                               "worker_id": WORKER, "attempt": 1,
                               "normalised": {"kind": "BOOKED",
                                              "appointment_ref": tg.fx.slot}},
        "m05_vb_book_finalize_ok": {"clinic_id": fx.clinic, "now": now, "op_id": ops["writ"],
                                    "worker_id": WORKER, "attempt": 1,
                                    "readback": {"appointment_ref": f"APPT-{tg.fx.clinic}-W",
                                                 "start_utc": iso(tg.fx.start),
                                                 "time_zone": tg.fx.tz,
                                                 "provider_display": "Dr. World",
                                                 "location_display": "World Suite"}},
        "m05_vb_book_finalize_unresolved": {"clinic_id": fx.clinic, "now": now,
                                            "op_id": ops["writ"], "worker_id": WORKER,
                                            "attempt": 1, "cause": "write_unconfirmed_readback"},
        "m05_vb_handoff_request": {"auth": _auth(fx), "now": now, "session_id": s["ver"],
                                   "reason": "staff_request"},
        "m05_vb_handoff_process": {"clinic_id": fx.clinic, "now": now, "session_id": s["pend"],
                                   "worker_id": WORKER, "attempt": 1},
        "m05_vb_session_end": {"auth": _auth(fx), "now": now, "session_id": s["ver"],
                               "kind": "done"},
        "m05_vb_recover_claim": {"clinic_id": fx.clinic, "now": now, "op_id": ops["exp"],
                                 "worker_id": "r1"},
        "m05_vb_late_receive": {"clinic_id": fx.clinic, "session_id": s["term"],
                                "op_id": ops["term"], "worker_id": WORKER, "kind": "UNKNOWN",
                                "appointment_ref": None, "now": now},
        "m05_vb_late_claim": {"clinic_id": fx.clinic, "now": now, "obs_id": tg.obs_free,
                              "worker_id": "s1"},
        "m05_vb_late_lease_check": {"clinic_id": fx.clinic, "now": now, "obs_id": tg.obs_leased,
                                    "worker_id": WORKER},
        "m05_vb_late_finish": {"clinic_id": fx.clinic, "now": now, "obs_id": tg.obs_leased,
                               "worker_id": WORKER, "attempt": 1, "evidence": "NOT_RUN"},
        "m05_vb_sweep_abandon": {"clinic_id": fx.clinic, "now": now, "session_id": s["idle"],
                                 "worker_id": "s1", "attempt": 1},
        "m05_vb_sweep_handoff": {"clinic_id": fx.clinic, "now": now, "session_id": s["pend"],
                                 "worker_id": "s1", "attempt": 1},
    }
    cmd = cmds[gateway]
    assert tuple(cmd) == COMMAND_KEYS[gateway], (gateway, tuple(cmd))
    return cmd


#: gateways whose target ids can be foreign (session_open has no target id: its scope is the
#: line, covered by T02/T02b and the HTTP line rows)
TARGETED: Final = tuple(g for g in COMMAND_KEYS if g != "m05_vb_session_open")

_SNAP: Final = (
    ("m05_vb_call_sessions", "session_id"), ("m05_vb_offers", "offer_id"),
    ("m05_vb_operations", "op_id"), ("m05_vb_late_observations", "obs_id"),
    ("m05_vb_items", "item_id"),
)


def snapshot(inst: Any, clinic: str) -> dict[str, list[str]]:
    """Every VB1 row of `clinic`, each as canonical JSON, sorted (to_jsonb of the whole row)."""
    out: dict[str, list[str]] = {}
    for table, key in _SNAP:
        rows = v.q(inst, f"SELECT to_jsonb(t)::text FROM {{schema}}.{table} t"
                   f" WHERE t.clinic_id = %s ORDER BY t.{key}", (clinic,))
        out[table] = [str(r[0]) for r in rows]
    return out


def assert_not_found(out: dict[str, Any]) -> None:
    """The specified scope refusal (vb_commands): P0002 / VB_NOT_FOUND."""
    got = (out.get("outcome"), out.get("sqlstate"), out.get("message"))
    assert got == ("error", NOT_FOUND_SQLSTATE, NOT_FOUND_MESSAGE), \
        f"expected scope refusal P0002 VB_NOT_FOUND, got {got}"


def assert_stale_lease(out: dict[str, Any]) -> None:
    """The specified stale-lease refusal (vb_commands): P0003 / VB_STALE_LEASE."""
    from haloflow.m05.vb_commands import STALE_LEASE_MESSAGE, STALE_LEASE_SQLSTATE

    got = (out.get("outcome"), out.get("sqlstate"), out.get("message"))
    assert got == ("error", STALE_LEASE_SQLSTATE, STALE_LEASE_MESSAGE), \
        f"expected stale-lease refusal P0003 VB_STALE_LEASE, got {got}"


def assert_success(out: dict[str, Any]) -> dict[str, Any]:
    assert out.get("outcome") == "success", f"expected own-clinic success, got {out}"
    value = out["value"]
    assert isinstance(value, dict), f"gateway returned {value!r}, expected a jsonb object"
    return value


__all__ = ["FIXTURES", "NOW", "TARGETED", "WORKER", "World", "assert_not_found",
           "assert_stale_lease", "assert_success", "build_world", "canonical", "command", "iso",
           "snapshot"]
