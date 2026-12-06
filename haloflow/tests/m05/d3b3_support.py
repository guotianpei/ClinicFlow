"""Appointment verification D3b slice 3 test support (B16-B30; RED BY DESIGN on 69fc9a5).

Governing: D3b test packet v1 (2026-11-29) rows B16-B30; slice 3 design v1 (8463632c...) and
v1r1 delta (30e2031f...), as ruled on by Codex (`codex_slice3-design-and-tracker-review.md`,
13:45Z, and the v1r1 ruling); `codex_d3b-slice3-review-prep.md`. Synthetic only.

This module adds to `d3b_support` (slice 1-2 pins, unchanged) only what slice 3 needs:

- `FileSimPayer`: the `SimPayer` contract (same script kinds plus the slice-3 kinds) with its
  whole state - script, lookup script, submits, receipts (ordered), refused, requests, lookups
  and the fixture clock - persisted in ONE JSON file under an `fcntl` lock, so a worker in
  ANOTHER PROCESS (B28, NFR-05: a real process restart; Codex point 3) observes the same
  receipt oracle. In-process it behaves exactly like `SimPayer`.
- `spawn_runner` / `d3b_restart_runner.py`: one `run_question` per process, built from
  scratch (service, worker, pool) out of a JSON job file; the parent SIGKILLs it at a file
  barrier (`before_submit`) or after a durable outcome, then launches a fresh one.

Slice-3 payer script kinds (design v1 section 3, v1r1 section 4), all accepted = one durable
receipt:
- `negative`: answered, the negative finding of the question's type;
- `missing`: a definitively completed response with no answers, normalized by the adapter as
  `{status: error, error: {class: permanent, code: answer_absent}}`;
- `partial:<k1>,<k2>`: answers only the named requested keys (status partial);
- `conditional:<dim>=<value>[;...]`: the answer carries conditions (status conditional);
- `stale`: an answered result for the request AS SENT (used after a later context revision);
- `extra:<k1>,<k2>`: `ok` plus answers for UNREQUESTED keys (the B16n / B21n controls).
`ok` answers EVERY key in the request's `questions` (positive finding per type), so a request
that binds several keys is answered completely; a request without `questions` (slice 1-2
callers) is answered on its `question_key` as before.

SLICE 3 INTERFACE PINS (design v1 section 2 as amended by v1r1 sections 1-2; what the source
must provide; every row below is class B until it exists):

Registry
- `build_synthetic_registry(..., include_d3b=True, include_d3b3=True)` (default True, as
  `include_d3b2`); `include_d3b3=False` is the slice-2 baseline (target 185) for U11-U14.
  t186 (additive): `m05_av_attempts.request jsonb`, `.requested_keys jsonb` (immutable after
  claim); `m05_av_retry_budget.question_key / context_revision / operation_ref` (backfilled);
  `m05_av_settings.capabilities jsonb` (default = the membership-only config).

Gateways (jsonb in / out, closed key sets, runtime EXECUTE unless stated)
- Operation identity = the SCOPE identity (t160's formula with the constant digest), so a
  v2 and a v3 claim of one scope share one identity, one open attempt and one budget row;
  the bound request lives immutably on the attempt row, not in the key.
- `m05_av_claim_v3({appointment_ref, question_key, context_revision, worker})` ->
  `inserted | joined | deferred | not_found | route_unavailable | missing_input |
   route_blocked | connection_issue | retry_exhausted | retry_deadline_passed | retry_not_due`.
  On inserted/joined: `attempt_id, owner, lease_epoch, operation_ref, request, requested_keys`.
  Step 0 joins an unresolved attempt in the operation scope S (any identity).
- `m05_av_test_routing_put({capabilities, permissions?, readiness?})` (owner-only TEST seam):
  `applied | invalid`; bumps restrictions_version.
- `m05_av_receive` / `m05_av_reconciled` (settle v2): new refusal reasons
  `answer_unrequested`, `answer_finding`, `status_mismatch`, `condition_dimension`
  (all -> outcome result_invalid, audited with reason only). Every evidence row settle
  writes carries `scope` = the requested question's scope (service_id; provider/site), as
  D1 requires to match B/N evidence to its question (`service_scope_unknown` otherwise).
- `m05_av_inputs`: `work.obligations[]` entries `{type: "verification", question_type,
  scope, state: "open", recovery: pending|exhausted}` derived from durable rows.
- Retry budget: ONE atomic cumulative row per operation scope S (t186 rekeys the slice-2
  per-identity rows; used counts add up across v2 and v3 identities). Read:
  `scope_budget`.
- Staff work without an attempt: `m05_av_staff_work.attempt_id` becomes nullable and the
  table gains `question_key` + `context_revision`; `claim_v3` `missing_input` writes one row
  (reason `missing_input`) so the assessment reaches `exhausted` -> VERIFY staff/ready.
- Inconclusive automatic answer: when settle leaves the attempt's own question without an
  adequate finding (e.g. N `not_participating`), it writes one staff-work row (reason
  `inconclusive`) and exhausts the scope budget, so the assessment reaches `exhausted` and
  no automatic loop re-dispatches the same route in the same revision.
- Authorization re-checks EVERY bound key: a permission revoked after claim for a secondary
  key cancels the attempt (`permission`); the next claim binds a new request without it.

Worker
- `RecoveringVerificationWorker.run_question` claims through claim_v3 and sends the claim's
  `request` to the port (`request` key of the port request); `route_unavailable` and
  `missing_input` are run outcomes.
"""

from __future__ import annotations

import asyncio
import fcntl
import json
import os
import subprocess
import sys
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Final

import d3a_support as d
import d3b_support as b

POSITIVE: Final = {"M": "active", "B": "covered", "N": "participating", "A": "required"}
NEGATIVE: Final = {"M": "inactive", "B": "excluded", "N": "not_participating", "A": "not_required"}
SLICE3_KINDS: Final = ("negative", "missing", "partial", "conditional", "stale")
RUNNER: Final = Path(__file__).with_name("d3b_restart_runner.py")


def _instant(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def _answer(key: str, finding: str, conditions: list[str] | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {"question_key": key, "finding": finding, "value": {"kind": finding}}
    if conditions:
        out["conditions"] = list(conditions)
    return out


def result_for(kind: str, request: dict[str, Any]) -> dict[str, Any]:
    """The payer's INT-02 result for a script kind and the request as sent (deterministic)."""
    questions = request.get("request", {}).get("questions") or [
        {"question_key": str(request["question_key"]), "type": "M"}]
    base = kind.split(":", 1)[0]
    if base in b.ERROR_CLASSES and base != "malformed":
        return {"status": "error", "error": {"class": base, "code": f"sim_{base}"}}
    if base == "missing":
        return {"status": "error", "error": {"class": "permanent", "code": "answer_absent"}}
    if base == "malformed":
        return {**b.answered(str(questions[0]["question_key"])), "raw": "unexpected"}
    if base == "negative":
        return {"status": "answered",
                "answers": [_answer(q["question_key"], NEGATIVE.get(q.get("type", "M"), "inactive"))
                            for q in questions]}
    if base == "inconclusive":
        # D3c-1 C1 (additive; no slice-3 row uses it): the ordinary answered result whose
        # finding is the explicit `inconclusive`, for every requested question
        return {"status": "answered",
                "answers": [_answer(q["question_key"], "inconclusive") for q in questions]}
    if base == "partial":
        wanted = set(kind.split(":", 1)[1].split(",")) if ":" in kind else set()
        answers = [_answer(q["question_key"], POSITIVE.get(q.get("type", "M"), "active"))
                   for q in questions if q["question_key"] in wanted]
        return {"status": "partial", "answers": answers}
    if base == "conditional":
        conds = kind.split(":", 1)[1].split(";") if ":" in kind else []
        answers = []
        for q in questions:
            if q.get("type") == "A":
                answers.append(_answer(q["question_key"], "conditional", conds))
            else:
                answers.append(_answer(q["question_key"],
                                       POSITIVE.get(q.get("type", "M"), "active")))
        return {"status": "conditional", "answers": answers}
    if base == "extra":
        # B16n / B21n: every requested key, PLUS the named unrequested keys (covered)
        extra = kind.split(":", 1)[1].split(",") if ":" in kind else []
        answers = [_answer(q["question_key"], POSITIVE.get(q.get("type", "M"), "active"))
                   for q in questions]
        answers += [_answer(k, "covered") for k in extra if k]
        return {"status": "answered", "answers": answers}
    # ok / stale: every requested key answered positively
    return {"status": "answered",
            "answers": [_answer(q["question_key"], POSITIVE.get(q.get("type", "M"), "active"))
                        for q in questions]}


class FileSimPayer:
    """FIXTURE: `SimPayer` with file-persisted state (one oracle for many processes)."""

    def __init__(self, path: str | os.PathLike[str],
                 script: dict[tuple[str, int], str] | None = None,
                 lookup_script: list[Any] | None = None, *, transport_ref: str | None = None,
                 guarantees: tuple[str, ...] = b.GUARANTEES, create: bool = True) -> None:
        self.path = Path(path)
        self.transport_ref = transport_ref or b.SIM_TRANSPORT
        self.guarantees = frozenset(guarantees)
        self.before_accept: Callable[[str], Any] | None = None
        self._lock = asyncio.Lock()
        if create:
            self._write({"script": {f"{op}|{n}": k for (op, n), k in (script or {}).items()},
                         "lookup_script": list(lookup_script or []), "submits": [],
                         "receipts": [], "refused": [], "requests": [], "lookups": [],
                         "per_op": {}, "clock": {"db_offset": 0.0, "payer_skew": 0.0,
                                                 "payer_pinned": None}})

    # -- the script, editable after construction (D3c-1 C04; persisted like the rest) ----------
    class _Script:
        def __init__(self, payer: FileSimPayer) -> None:
            self._payer = payer

        def __setitem__(self, key: tuple[str, int], kind: str) -> None:
            with self._payer._held() as state:  # noqa: SLF001
                state["script"][f"{key[0]}|{key[1]}"] = kind

        def update(self, items: dict[tuple[str, int], str]) -> None:
            for key, kind in items.items():
                self[key] = kind

        def get(self, key: tuple[str, int], default: Any = None) -> Any:
            return self._payer._read()["script"].get(f"{key[0]}|{key[1]}", default)  # noqa: SLF001

    @property
    def script(self) -> FileSimPayer._Script:
        return FileSimPayer._Script(self)

    # -- persistence ----------------------------------------------------------------------
    @contextmanager
    def _held(self) -> Iterator[dict[str, Any]]:
        lock = self.path.with_suffix(".lock")
        with open(lock, "a+") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            try:
                state = json.loads(self.path.read_text()) if self.path.exists() else {}
                yield state
                self._write(state)
            finally:
                fcntl.flock(handle, fcntl.LOCK_UN)

    def _write(self, state: dict[str, Any]) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, sort_keys=True))
        os.replace(tmp, self.path)

    def _read(self) -> dict[str, Any]:
        state: dict[str, Any] = json.loads(self.path.read_text())
        return state

    # -- the SimPayer read surface ----------------------------------------------------------
    @property
    def submits(self) -> list[str]:
        return list(self._read()["submits"])

    @property
    def receipts(self) -> dict[str, dict[str, Any]]:
        return {k: v for k, v in self._read()["receipts"]}

    @property
    def requests(self) -> list[tuple[str, dict[str, Any]]]:
        return [(k, v) for k, v in self._read()["requests"]]

    @property
    def lookups(self) -> list[str]:
        return list(self._read()["lookups"])

    @property
    def refused(self) -> list[str]:
        return list(self._read()["refused"])

    # -- clock (persisted; `b.advance` works through `clock.db_offset`) ----------------------
    class _Clock:
        def __init__(self, payer: FileSimPayer) -> None:
            self._p = payer

        @property
        def db_offset(self) -> float:
            return float(self._p._read()["clock"]["db_offset"])

        @db_offset.setter
        def db_offset(self, value: float) -> None:
            with self._p._held() as state:
                state["clock"]["db_offset"] = float(value)

        def worker_now(self) -> datetime:
            return datetime.now(UTC) + timedelta(seconds=self.db_offset)

        def payer_now(self) -> datetime:
            clock = self._p._read()["clock"]
            if clock.get("payer_pinned"):
                return _instant(clock["payer_pinned"])
            return datetime.now(UTC) + timedelta(seconds=clock["db_offset"] + clock["payer_skew"])

    @property
    def clock(self) -> FileSimPayer._Clock:
        return FileSimPayer._Clock(self)

    # -- the port -----------------------------------------------------------------------------
    async def submit(self, attempt_id: str, request: Any) -> Any:
        aid = str(attempt_id)
        op = str(request["operation_ref"])
        with self._held() as state:
            state["submits"].append(aid)
            n = state["per_op"].get(op, 0) + 1
            state["per_op"][op] = n
            kind = state["script"].get(f"{op}|{n}", "ok")
        if kind == "timeout_before_send":
            raise b.recovery_module().NotSent()
        if self.before_accept is not None:
            await self.before_accept(aid)
        async with self._lock:
            with self._held() as state:
                if "deadline_at_acceptance" in self.guarantees:
                    raw = request.get("submit_by") if isinstance(request, dict) else None
                    if not isinstance(raw, str) or self.clock.payer_now() > _instant(raw):
                        state["refused"].append(aid)
                        raise b.recovery_module().NotSent()
                if kind == "timeout_not_received":
                    raise TimeoutError()
                state["requests"].append([aid, dict(request)])
                base = kind.removesuffix("_reply_lost")
                result = result_for(base, dict(request))
                state["receipts"].append([aid, result])
        if kind == "timeout_after_accept" or kind.endswith("_reply_lost"):
            raise TimeoutError()
        return dict(result)

    async def lookup(self, attempt_id: str) -> Any:
        aid = str(attempt_id)
        async with self._lock:
            with self._held() as state:
                state["lookups"].append(aid)
                if state["lookup_script"]:
                    forced = state["lookup_script"].pop(0)
                    if isinstance(forced, dict):
                        return forced
                    assert forced == "unknown", forced
                    return {"found": "unknown"}
                for k, v in state["receipts"]:
                    if k == aid:
                        return {"found": "received", "result": dict(v)}
                return {"found": "not_received"}


class SimPayer3(b.SimPayer):
    """FIXTURE: the in-process slice-2 `SimPayer` with the slice-3 type-aware result
    generator (`result_for`) on its submit path, so every slice-3 row and the restart
    control use the SAME generator as `FileSimPayer` (Codex 5d9ec39 review, point 2)."""

    async def submit(self, attempt_id: str, request: Any) -> Any:
        aid = str(attempt_id)
        self.submits.append(aid)
        op = str(request["operation_ref"])
        self._per_op[op] = self._per_op.get(op, 0) + 1
        kind = self.script.get((op, self._per_op[op]), "ok")
        if kind == "timeout_before_send":
            raise b.recovery_module().NotSent()
        if self.before_accept is not None:
            await self.before_accept(aid)
        async with self._lock:
            if "deadline_at_acceptance" in self.guarantees:
                raw = request.get("submit_by") if isinstance(request, dict) else None
                if not isinstance(raw, str) or self.clock.payer_now() > _instant(raw):
                    self.refused.append(aid)
                    raise b.recovery_module().NotSent()
            if kind == "timeout_not_received":
                raise TimeoutError()
            self.requests.append((aid, dict(request)))
            result = result_for(kind.removesuffix("_reply_lost"), dict(request))
            self.receipts[aid] = result
        if kind == "timeout_after_accept" or kind.endswith("_reply_lost"):
            raise TimeoutError()
        return dict(result)


# --- the restart runner (B28) --------------------------------------------------------------


def job_file(install: d.D3AInstall, payer: FileSimPayer, ref: str, key: str, worker: str, *,
             path: Path | None = None, barrier: Path | str | None = None, hold_s: float = 30.0,
             barrier_kind: str = "dispatched") -> Path:
    """Everything a FRESH process needs to run one `run_question` against the retained
    tenant and the shared payer file. Conninfos only; no secrets beyond the test roles.
    D3c-1 (additive): `barrier_kind="after_accept"` blocks AFTER the payer accepted (the
    receipt is written, the reply not yet settled) by writing the barrier FILE; a D3c
    install (D3c target) is carried as `composition` so the fresh process composes it."""
    path = path or payer.path.with_name(f"job-{worker[-4:]}-{uuid.uuid4().hex[:8]}.json")
    target = int(getattr(install, "runtime_target", 0))
    # D3c-3 GREEN v1r1 (F5, disclosed): a t218 tenant composes the t218 registry in the fresh
    # process, as its in-process runtimes do; installs below t218 keep their composition
    # HX1 CP0 (disclosed, additive): a t219 tenant composes the HX1 registry the same way;
    # every install at or below t218 keeps its composition unchanged
    composition = ("hx1" if target >= 219 else "d3c3" if target >= 218
                   else "d3c" if target >= 205 else "d3b")
    path.write_text(json.dumps({
        "admin": install.ids.admin, "logins": dict(install.ids.logins),
        "tenant": list(install.tenant), "ref": ref, "key": key, "worker": worker,
        "payer": str(payer.path), "transport_ref": payer.transport_ref,
        "guarantees": sorted(payer.guarantees),
        "barrier": str(barrier) if barrier else None, "barrier_kind": barrier_kind,
        "hold_s": hold_s, "composition": composition,
        "tests_dir": str(Path(__file__).resolve().parent.parent)}))
    return path


def spawn_runner(job: Path) -> subprocess.Popen[str]:
    env = dict(os.environ)
    return subprocess.Popen([sys.executable, str(RUNNER), str(job)], env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


def wait_for(path: Path, timeout_s: float = 20.0) -> None:
    deadline = time.monotonic() + timeout_s
    while not path.exists():
        if time.monotonic() > deadline:
            raise AssertionError(f"barrier {path} not reached in {timeout_s}s")
        time.sleep(0.05)


# --- slice 3 gateway wrappers and reads ------------------------------------------------------

B_OP: Final = "SIM.benefit.v1"
N_OP: Final = "SIM.network.v1"
A_OP: Final = "SIM.auth_req.v1"
G_OP: Final = "SIM.generic_elig.v1"
PORTAL_OP: Final = "SIM.portal_a.v1"
ALL_PERMISSIONS: Final = ["CHECK_A", "CHECK_B", "CHECK_M", "CHECK_N", "CLARIFY_CATEGORY",
                          "CLARIFY_PRIORITY", "DISPOSE", "DOCUMENT", "HANDOFF_AUTH",
                          "RESOLVE_CONFLICT", "REVIEW_REPLY", "VERIFY", "WAIT_AUTO",
                          "WAIT_REPLY"]


SLICE2_TARGET: Final = 185


def d3b2_registry() -> Any:
    """The slice-2 baseline (t174..t185), as merged in #126. On a tree without the slice-3
    flag the current registry IS the baseline (Codex ruling: build genuine 185 state with
    supported calls before any new interface); on the slice-3 tree `include_d3b3=False`
    selects it. Either way the target is asserted to be 185."""
    from haloflow.synthetic.composition import build_synthetic_registry

    try:
        registry = build_synthetic_registry(include_el1=True, include_el2=True,
                                            include_d3a=True, include_d3b=True,
                                            include_d3b3=False)
    except TypeError:
        registry = b.d3b_registry()
    assert int(registry.target_version) == SLICE2_TARGET, registry.target_version
    return registry


def readiness_for(*ops: str) -> dict[str, Any]:
    """Every readiness dimension explicit and positive (D2 section 4b), per operation."""
    from haloflow.m05.av_units import READINESS

    base = json.loads(READINESS)[b.MEMBERSHIP_OP]
    return {op: dict(base) for op in (b.MEMBERSHIP_OP, *ops)}


def routing_put(install: d.D3AInstall, capabilities: list[dict[str, Any]], *,
                permissions: list[str] | None = None,
                readiness: dict[str, Any] | None = None) -> dict[str, Any]:
    """Owner-only TEST seam (like `d.set_policy`): the synthetic D2 configuration."""
    from psycopg.types.json import Jsonb

    if os.environ.get("D3B3_WITNESS_SKIP_ROUTING"):      # red-witness mode only (not CI)
        return {"schema_version": 1, "outcome": "applied"}
    fields: dict[str, Any] = {"capabilities": capabilities}
    if permissions is not None:
        fields["permissions"] = permissions
    if readiness is not None:
        fields["readiness"] = readiness
    (row,) = d.q(install, "SELECT {s}.m05_av_test_routing_put(%s)", (Jsonb(fields),))
    return dict(row[0])


def route_all(install: d.D3AInstall) -> dict[str, Any]:
    """M, B, N and A each on its own automatic operation; portal present but staff-assisted."""
    return routing_put(install, [
        {"capability_key": "membership", "operation_ref": b.MEMBERSHIP_OP},
        {"capability_key": "service_benefit", "operation_ref": B_OP},
        {"capability_key": "network_participation", "operation_ref": N_OP},
        {"capability_key": "auth_requirement", "operation_ref": A_OP}],
        permissions=ALL_PERMISSIONS, readiness=readiness_for(B_OP, N_OP, A_OP))


def receive_v2(install: d.D3AInstall, attempt_id: str, worker: str, epoch: int,
               result: dict[str, Any]) -> dict[str, Any]:
    """Settle v2 (t188): the slice-3 gateway; t176 `receive` keeps its slice-1/2 pins."""
    return d.gw(install, "m05_av_receive_v2", attempt_id=attempt_id, worker=worker,
                lease_epoch=epoch, result=result)


def fail_v2(install: d.D3AInstall, attempt_id: str, worker: str, epoch: int, cls: str,
            code: str) -> dict[str, Any]:
    """t190: t182's classification charged to the cumulative scope budget."""
    return d.gw(install, "m05_av_fail_v2", attempt_id=attempt_id, worker=worker,
                lease_epoch=epoch, failure_class=cls, failure_code=code)


def claim_v3(install: d.D3AInstall, ref: str, key: str, rev: int,
             worker: str = d.W1) -> dict[str, Any]:
    return d.gw(install, "m05_av_claim_v3", appointment_ref=ref, question_key=key,
                context_revision=rev, worker=worker)


def bound(install: d.D3AInstall, attempt_id: str) -> tuple[Any, Any]:
    (row,) = d.q(install, "SELECT request, requested_keys FROM {s}.m05_av_attempts"
                 " WHERE attempt_id = %s", (attempt_id,))
    return row[0], row[1]


def keys_by_type(install: d.D3AInstall, ref: str) -> dict[str, list[str]]:
    got = d.gw(install, "m05_av_questions", appointment_ref=ref)
    out: dict[str, list[str]] = {}
    for q in got["questions"]:
        out.setdefault(str(q["type"]), []).append(str(q["key"]))
    return out


def key_of(install: d.D3AInstall, ref: str, qtype: str, service_id: str | None = None) -> str:
    got = d.gw(install, "m05_av_questions", appointment_ref=ref)
    keys = [str(q["key"]) for q in got["questions"] if q["type"] == qtype
            and (service_id is None or q.get("scope", {}).get("service_id") == service_id)]
    assert len(keys) == 1, (qtype, service_id, got)
    return keys[0]


def assessed(install: d.D3AInstall, ref: str, key: str) -> Any:
    (row,) = d.q(install, "SELECT {s}.av_assessed(%s, %s)", (ref, key))
    return row[0]


def policy_bundle(types: tuple[str, ...] = ("M", "B", "N")) -> dict[str, Any]:
    """The default D3a bundle with the given question types on the consult template and an
    action order that names every CHECK_<type> (the default order has CHECK_M only)."""
    from haloflow.m05.assessment.policy import with_obligation_policy
    from haloflow.m05.av_units import DEFAULT_POLICY

    bundle = json.loads(DEFAULT_POLICY)
    bundle["templates"][0]["questions"] = [
        {"type": t, "requiredness": "required", "depends_on": []} for t in types]
    for rule in bundle["rules"]:
        if rule["rule_id"] == "ACT-PRI":
            rule["then"]["order"] = ["CLARIFY_PRIORITY", "CLARIFY_CATEGORY", "RESOLVE_CONFLICT",
                                     "VERIFY", "CHECK_M", "CHECK_B", "CHECK_N", "CHECK_A",
                                     "REVIEW_REPLY", "HANDOFF_AUTH", "DISPOSE", "DOCUMENT",
                                     "WAIT_REPLY", "WAIT_AUTO"]
    # a bundle CARRYING the obligation policy: the evaluator then traces every obligation's
    # governing rule as `rule_ref` (a legacy bundle uses the reference table untraced)
    return with_obligation_policy(bundle)


def obligations(install: d.D3AInstall, ref: str) -> list[dict[str, Any]]:
    """The current assessment's obligations with their rule_ref, in key order."""
    (row,) = d.q(install, "SELECT a.result FROM {s}.m05_av_current AS c JOIN"
                 " {s}.m05_av_assessments AS a ON a.appointment_ref = c.appointment_ref"
                 " AND a.revision = c.assessment_revision WHERE c.appointment_ref = %s", (ref,))
    return list(row[0].get("obligations", []))


def actions(install: d.D3AInstall, ref: str) -> list[dict[str, Any]]:
    """The current assessment's ranked actions."""
    (row,) = d.q(install, "SELECT a.result FROM {s}.m05_av_current AS c JOIN"
                 " {s}.m05_av_assessments AS a ON a.appointment_ref = c.appointment_ref"
                 " AND a.revision = c.assessment_revision WHERE c.appointment_ref = %s", (ref,))
    return list(row[0].get("actions", []))


def evidence_kinds(install: d.D3AInstall, ref: str, key: str) -> list[tuple[int, str, str]]:
    """(context_revision, value.kind, finding) of every evidence row for a key, in order."""
    return [(int(r[0]), str(r[1].get("value", {}).get("kind")), str(r[1].get("finding")))
            for r in d.q(install, "SELECT context_revision, content FROM {s}.m05_av_evidence"
                         " WHERE appointment_ref = %s AND question_key = %s ORDER BY seq",
                         (ref, key))]


def work_entries(install: d.D3AInstall, ref: str) -> list[dict[str, Any]]:
    """`work.obligations` of the evaluator request the runner would evaluate now (the
    `m05_av_snapshot` gateway; `m05_av_inputs` carries only the fingerprint parts)."""
    request = d.snapshot(install, ref)["request"]
    return list((request.get("work") or {}).get("obligations", []))


# --- the slice-2 baseline tenant (U11-U14) ---------------------------------------------------


class D3B2Install(b.D3BInstall):
    """A synthetic tenant provisioned at the slice-2 baseline (t185), for upgrade rows."""

    def require(self) -> None:
        if not self._attempted:
            self._attempted = True
            try:
                import el2_support as e2
                import m02_support
                import sa_support as sa
                import sh2_support as sh2
                import si_support as si
                from staff_support import staff_manifest

                registry = d3b2_registry()
                m02_support.provision_sync(self.ids, registry, self.tenant,
                                           supported=frozenset({int(registry.target_version)}),
                                           manifest=staff_manifest())
                sa.admin(self, sa.SA_TEST_PROFILE_SQL.format(schema=self.schema))
                sa.admin(self, si.si_test_profile_sql().format(schema=self.schema))
                sh2.settings_raw(self, clinic_display_name=sh2.CLINIC, clinic_tz=e2.NY)
            except Exception as error:  # noqa: BLE001 - reported in each row's body
                self._error = error
        if self._error is not None:
            raise AssertionError(f"D3b slice-2 baseline installation failed: "
                                 f"{type(self._error).__name__}") from self._error


def module_install_baseline2(request: Any, ids: Any, reset: Callable[[tuple[str, str]], None],
                             label: str) -> Iterator[D3B2Install]:
    import m02_support

    tenant = m02_support.tenant_for(f"{request.module.__name__}:{label}")
    reset(tenant)
    try:
        yield D3B2Install(ids, tenant)
    finally:
        reset(tenant)


def ledger(install: Any) -> dict[str, str]:
    """migration_id -> checksum of every applied unit of the tenant."""
    return {str(r[0]): str(r[1]) for r in d.q(
        install, "SELECT migration_id, checksum FROM shared.schema_migrations"
        " WHERE tenant_id = %s AND state = 'applied'", (install.tenant_id,))}


def scope_budget(install: d.D3AInstall, ref: str, key: str, operation_ref: str) -> dict[str, Any]:
    """The ONE cumulative budget row of an operation scope (Codex v1r1 ruling, point 2)."""
    got = d.q(install, "SELECT used, next_due_at, exhausted, exhausted_reason FROM"
              " {s}.m05_av_retry_budget WHERE appointment_ref = %s AND question_key = %s"
              " AND operation_ref = %s", (ref, key, operation_ref))
    assert len(got) == 1, got
    return dict(zip(("used", "next_due_at", "exhausted", "exhausted_reason"), got[0],
                    strict=True))


def staff_rows(install: d.D3AInstall, ref: str) -> list[tuple[Any, ...]]:
    """(attempt_id | None, question_key, reason, open) in creation order."""
    return d.q(install, "SELECT attempt_id::text, question_key, reason, open FROM"
               " {s}.m05_av_staff_work WHERE appointment_ref = %s ORDER BY created_at, work_id",
               (ref,))
