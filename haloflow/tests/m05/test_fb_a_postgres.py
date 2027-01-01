"""B11 in-context feedback, checkpoint FB-A: PostgreSQL rows (service + SQL). RED BY DESIGN.

Contract: Work Session 2026-12-29 `claude_b11-feedback-architecture-test-plan-v1r2-2026-12-31.md`
section 7 (FBA-01..18) with sections 1, 2, 4.1, 5. Interface pinned in fb_a_support.py and
test_fb_a_units.py. Baseline main 0bc16a3. Synthetic only.

Red class: A (absence). Every FBA row starts from `fb.fresh(...)` with fb=True, whose install
composes `include_fb=True`; at the baseline that fails there (TypeError from the composition,
reported as "vbc test installation failed" by the install's require()). The C-rows are positive
controls on the voice-vbc t254 install (no fb) and pass at red: they prove the seeding path and
the t121 bytes this checkpoint must not change.

Every row runs on its own fresh tenant. Observation is through the admin connection, i.e. an
independent connection, never the service's transaction. Route-level rows (FBA-14 route 403 /
404, FBA-16 route 404) are in test_fb_a_routes_postgres.py (part 3).
"""

from __future__ import annotations

import hashlib
import threading
import time
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import el3a_support as e3
import fb_a_support as fb
import pytest

pytestmark = pytest.mark.postgres

T121_TEMPLATE_SHA256 = "dea5b74a7cccc90f0b4587591068c177c5d5a62b5c7a57a570ed90121b7b21a5"
SENTINELS = {
    "member_id_like": "member number 48213977 on file",
    "mrn_keyword": "check the MRN for this one",
    "phone": "call back at 804-555-0137",
    "dob": "born 04/17/1961",
    "email": "write to jane.q@example.org",
    "ssn": "ssn 123-45-6789",
}


@pytest.fixture
def inst(request: Any, m02_ids: Any, m05_reset: Any) -> Iterator[Any]:
    yield from fb.fresh(request, m02_ids, m05_reset)


@pytest.fixture
def base(request: Any, m02_ids: Any, m05_reset: Any) -> Iterator[Any]:
    yield from fb.fresh(request, m02_ids, m05_reset, fb=False, label="base")


def _fb() -> Any:
    import haloflow.m05.feedback as module

    return module


def submit(inst: Any, sid: str, payload: dict[str, Any], **kw: Any) -> dict[str, Any]:
    async def go() -> dict[str, Any]:
        async with fb.runtime(inst) as rt:
            svc = fb.service(rt, **kw)
            out: dict[str, Any] = await svc.submit(await fb.ctx(rt, inst, sid), payload)
            return out

    result: dict[str, Any] = fb.run(go())
    return result


def render(inst: Any, sid: str, item: uuid.UUID, **kw: Any) -> tuple[dict[str, Any], str]:
    async def go() -> tuple[dict[str, Any], str]:
        async with fb.runtime(inst) as rt:
            got = await fb.service(rt, **kw).render(await fb.ctx(rt, inst, sid), item)
            return dict(got.view), str(got.token)

    result: tuple[dict[str, Any], str] = fb.run(go())
    return result


def only(inst: Any) -> dict[str, Any]:
    (row,) = fb.feedback(inst)
    return row


# --- positive controls (pass at red) ------------------------------------------------------

def test_fba_c0_el_item_and_v1_view_on_voice_vbc_install(base: Any) -> None:
    """The seeding path the FBA rows use works on the t254 install the FB profile extends."""
    import el2_support as e2

    _, item, vid = fb.el_item(base)
    view = fb.view_v1(base, item)
    assert view["item_id"] == str(item) and view["case_state"] == "open"
    assert view["notes"] and view["reason"] == "coverage_inactive"
    # t121 summarises only answers carrying SUMMARY_FIELDS; the inactive answer has none
    assert view["summary"] is None
    assert [s for _, _, s in e2.attempts(base, vid)] == ["answered"]


def test_fba_c1_t121_view_template_unchanged() -> None:
    from haloflow.m05 import eligibility_case_units as u

    unit = u.EL3A_TENANT_MIGRATIONS[u.VIEW_ID]
    assert hashlib.sha256(unit.template.encode()).hexdigest() == T121_TEMPLATE_SHA256


# --- FBA-01 / FBA-02 / FBA-02b: retention matrix -----------------------------------------

def test_fba01_general_works_well_stores_common_metadata_only(inst: Any) -> None:
    sid = fb.staff(inst, "act")
    receipt = submit(inst, sid, fb.body("works"))
    assert receipt == {"status": "received", "ack": "received"}
    row = only(inst)
    assert (row["staff_id"], row["category"], row["entry_point"], row["screen"],
            row["app_version"], row["status"]) == (sid, "works", "header", "items_list",
                                                   fb.APP_VERSION, "new")
    assert all(row[c] is None for c in (*fb.REF_COLS, *fb.WORKFLOW_COLS, "subject_label",
                                        "review_due_at", "due_state"))
    assert (row["context_state"], row["reference_state"]) == ("none", "none")
    assert fb.n_events(inst) == 0


@pytest.mark.parametrize("category", ["wrong", "difficult", "automate", "missing", "works",
                                      "other"])
@pytest.mark.parametrize("entry", ["header", "contextual"])
def test_fba02_category_by_entry_matrix(inst: Any, category: str, entry: str) -> None:
    sid = fb.staff(inst, "act")
    _, item, _ = fb.el_item(inst)
    token = None
    subject: dict[str, Any] = {}
    if entry == "contextual":
        view, token = render(inst, sid, item)
        subject = dict(view["subject"])
    comment = "needs a second look" if category == "other" else None
    receipt = submit(inst, sid, fb.body(category, comment, token=token))
    assert receipt["status"] == "received"
    assert receipt["ack"] == ("review_within_one_business_day" if category == "wrong"
                              else "received")
    row = only(inst)
    diagnostic = category in ("wrong", "difficult", "automate")
    assert row["category"] == category and row["entry_point"] == entry
    if entry == "header":
        assert all(row[c] is None for c in (*fb.REF_COLS, *fb.WORKFLOW_COLS, "subject_label"))
        assert (row["context_state"], row["reference_state"]) == ("none", "none")
        assert fb.n_events(inst) == 0
    elif diagnostic:
        assert row["subject_label"] == fb.ELIGIBILITY_LABEL
        assert (str(row["item_id"]), str(row["case_id"])) == (str(item), subject["case_id"])
        assert str(row["verification_id"]) == subject["verification_id"]
        assert str(row["attempt_id"]) == subject["attempt_id"]
        assert row["note_cutoff_seq"] == subject["note_cutoff_seq"]
        assert (row["workflow_type"], row["workflow_step"]) == ("eligibility",
                                                                "assessment_result")
        assert row["reason_code"] == "coverage_inactive"
        assert (row["context_state"], row["reference_state"]) == ("bound", "available")
        assert 1 <= fb.n_events(inst) <= 5
    else:
        assert row["subject_label"] == fb.ELIGIBILITY_LABEL
        assert all(row[c] is None for c in (*fb.REF_COLS, *fb.WORKFLOW_COLS))
        assert (row["context_state"], row["reference_state"]) == ("bound", "none")
        assert fb.n_events(inst) == 0
    if category == "wrong":
        assert row["review_due_at"] is not None and row["due_state"] == "scheduled"
    else:
        assert row["review_due_at"] is None and row["due_state"] is None


def test_fba02b_category_changed_to_works_before_submit_stores_works_shape(inst: Any) -> None:
    sid = fb.staff(inst, "act")
    _, item, _ = fb.el_item(inst)
    _, token = render(inst, sid, item)
    submit(inst, sid, fb.body("works", token=token))
    row = only(inst)
    assert row["category"] == "works"
    assert all(row[c] is None for c in (*fb.REF_COLS, *fb.WORKFLOW_COLS))
    assert fb.n_events(inst) == 0


# --- FBA-03..06, 08, 09: the bound execution and the event boundary ----------------------

def test_fba03_result_b_after_render_never_rebinds(inst: Any) -> None:
    sid = fb.staff(inst, "act")
    ref, item, _ = fb.el_item(inst)
    view_a, token = render(inst, sid, item)
    subject_a = dict(view_a["subject"])
    e3.later(inst, ref, "previsit", "inactive", "coverage_inactive")   # B before the panel
    e3.drain(inst)
    e3.later(inst, ref, "dayof", "inactive", "coverage_inactive")      # another before submit
    e3.drain(inst)
    now_subject = dict(fb.view_v2(inst, item)["subject"])
    assert now_subject["attempt_id"] != subject_a["attempt_id"]      # the rebind the test
    assert now_subject["note_cutoff_seq"] > subject_a["note_cutoff_seq"]  # would catch
    submit(inst, sid, fb.body("wrong", token=token))
    row = only(inst)
    assert (str(row["verification_id"]), str(row["attempt_id"]), row["note_cutoff_seq"]) == (
        subject_a["verification_id"], subject_a["attempt_id"], subject_a["note_cutoff_seq"])
    assert max(e["seq"] for e in fb.events(inst, row["feedback_id"])) <= subject_a[
        "note_cutoff_seq"]


def test_fba03b_view_v2_is_v1_plus_subject(inst: Any) -> None:
    _, item, vid = fb.el_item(inst)
    v1, v2 = fb.view_v1(inst, item), fb.view_v2(inst, item)
    assert {k: v for k, v in v2.items() if k != "subject"} == v1
    subject = v2["subject"]
    assert set(subject) == {"case_id", "case_version", "note_cutoff_seq", "verification_id",
                            "attempt_id"}
    assert subject["verification_id"] == vid
    notes = fb.case_notes(inst, subject["case_id"])
    assert subject["note_cutoff_seq"] == max(int(n["seq"]) for n in notes)


def test_fba04_events_come_from_the_bound_case_only(inst: Any) -> None:
    sid = fb.staff(inst, "act")
    ref, first_item, _ = fb.el_item(inst)
    fb.close_case(inst, first_item)
    e3.later(inst, ref, "previsit", "inactive", "coverage_inactive")
    e3.drain(inst)
    cases = e3.cases(inst, ref)
    assert [c["state"] for c in cases] == ["closed", "open"]
    open_item = uuid.UUID(cases[1]["item_id"])
    _, token = render(inst, sid, open_item)
    submit(inst, sid, fb.body("wrong", token=token))
    row = only(inst)
    bound = {int(n["seq"]) for n in fb.case_notes(inst, cases[1]["case_id"])}
    other = {int(n["seq"]) for n in fb.case_notes(inst, cases[0]["case_id"])}
    got = {e["seq"] for e in fb.events(inst, row["feedback_id"])}
    assert got and got <= bound and not (got & (other - bound))
    assert str(row["case_id"]) == cases[1]["case_id"]


def test_fba05_stored_attempt_is_the_answered_one_view_v2_reported(inst: Any) -> None:
    import el2_support as e2

    sid = fb.staff(inst, "act")
    ref, patient = e2.enrol(inst, fb.start())
    e2.due(inst)
    vid = e2.own_verification(inst, ref, "booking")
    e2.run(inst, vid, ["timeout", e3.answer_of("inactive", "coverage_inactive")])
    e3.drain(inst)
    (case,) = [c for c in e3.cases(inst, ref) if c["state"] == "open"]
    item = uuid.UUID(case["item_id"])
    attempts = {int(n): (str(a), str(s)) for a, n, s in e2.attempts(inst, vid)}
    assert attempts[1][1] == "timed_out" and attempts[2][1] == "answered"
    view, token = render(inst, sid, item)
    assert view["subject"]["attempt_id"] == attempts[2][0]
    submit(inst, sid, fb.body("difficult", token=token))
    assert str(only(inst)["attempt_id"]) == attempts[2][0]


def test_fba06_latest_five_notes_up_to_the_cutoff_safe_fields_only(inst: Any) -> None:
    sid = fb.staff(inst, "act")
    ref, item, _ = fb.el_item(inst)
    case_id = str(fb.view_v1(inst, item)["case_id"])
    e3.later(inst, ref, "previsit", "inactive", "coverage_inactive")   # real notes 1..2
    e3.drain(inst)
    fb.add_notes(inst, case_id, 7 - len(fb.case_notes(inst, case_id)))  # 7 up to the cutoff
    view, token = render(inst, sid, item)
    cutoff = view["subject"]["note_cutoff_seq"]
    assert len(fb.case_notes(inst, case_id)) == 7
    e3.later(inst, ref, "dayof", "inactive", "coverage_inactive")      # a real note after
    e3.drain(inst)
    fb.add_notes(inst, case_id, 1)                                     # and a second one
    assert len([n for n in fb.case_notes(inst, case_id) if int(n["seq"]) > cutoff]) == 2
    submit(inst, sid, fb.body("automate", token=token))
    got = fb.events(inst, only(inst)["feedback_id"])
    expected = sorted((int(n["seq"]) for n in fb.case_notes(inst, case_id)
                       if int(n["seq"]) <= cutoff), reverse=True)[:5]
    assert [e["seq"] for e in got] == expected and [e["ord"] for e in got] == [1, 2, 3, 4, 5]
    assert set(got[0]) == set(fb.EVENT_COLS)


def test_fba08_expired_token_accepted_without_context(inst: Any) -> None:
    sid = fb.staff(inst, "act")
    _, item, _ = fb.el_item(inst)
    old = fb.Clock(datetime.now(UTC) - timedelta(hours=13))
    _, token = render(inst, sid, item, clock=old)
    assert submit(inst, sid, fb.body("wrong", token=token))["status"] == "received"
    row = only(inst)
    assert (row["context_state"], row["reference_state"]) == ("expired", "none")
    assert all(row[c] is None for c in fb.REF_COLS) and fb.n_events(inst) == 0


@pytest.mark.parametrize("shape", ["case_without_verification", "verification_unanswered"])
def test_fba09_reference_unavailable_never_substituted(inst: Any, shape: str) -> None:
    sid = fb.staff(inst, "act")
    if shape == "case_without_verification":
        ref, _ = e3.manual(inst, fb.start(), "no_coverage")
    else:
        ref, _, _ = e3.payer(inst, fb.start(), "timeout", "timeout")
    e3.drain(inst)
    (case,) = [c for c in e3.cases(inst, ref) if c["state"] == "open"]
    item = uuid.UUID(case["item_id"])
    view, token = render(inst, sid, item)
    subject = view["subject"]
    assert subject["attempt_id"] is None
    assert (subject["verification_id"] is None) == (shape == "case_without_verification")
    submit(inst, sid, fb.body("wrong", token=token))
    row = only(inst)
    assert row["reference_state"] == "unavailable" and row["attempt_id"] is None
    if shape == "case_without_verification":
        assert row["verification_id"] is None


# --- FBA-07, 10, 11, 11b, 12c: refusals store nothing -----------------------------------

@pytest.mark.parametrize("kind", ["forged_mac", "other_staff", "other_clinic"])
def test_fba07_invalid_tokens_refused_nothing_stored(inst: Any, kind: str) -> None:
    sid = fb.staff(inst, "act")
    _, item, _ = fb.el_item(inst)
    view, _ = render(inst, sid, item)
    m = _fb()
    subject = m.Subject(**{k: view["subject"][k] for k in (
        "case_id", "case_version", "verification_id", "attempt_id", "note_cutoff_seq")},
        item_id=str(item))
    now = datetime.now(UTC)
    secret = bytes(range(1, 33)) if kind == "forged_mac" else fb.SECRET
    tenant = "00000000-0000-4000-8000-00000000dead" if kind == "other_clinic" else inst.tenant_id
    staff_id = fb.staff(inst, "act") if kind == "other_staff" else sid
    token = m.TokenSigner(secret).mint(subject, tenant_id=tenant, staff_id=staff_id,
                                       rendered_at=now)
    fb.refused("TOKEN_INVALID", lambda: submit(inst, sid, fb.body("wrong", token=token)))
    assert fb.n_feedback(inst) == 0 and fb.n_events(inst) == 0


@pytest.mark.parametrize("name", sorted(SENTINELS))
def test_fba10_sensitive_text_refused_server_side(inst: Any, name: str,
                                                  caplog: pytest.LogCaptureFixture) -> None:
    sid = fb.staff(inst, "act")
    fb.refused("SENSITIVE_TEXT",
               lambda: submit(inst, sid, fb.body("difficult", SENTINELS[name])))
    assert fb.n_feedback(inst) == 0
    assert SENTINELS[name] not in fb.all_fb_text(inst)
    assert SENTINELS[name] not in caplog.text


def test_fba10b_comment_limits(inst: Any) -> None:
    sid = fb.staff(inst, "act")
    safe = ("ok " * 200)[:500]
    assert len(safe) == 500
    submit(inst, sid, fb.body("difficult", safe))
    assert only(inst)["comment"] == safe
    for cat, text in (("difficult", safe + "x"), ("other", ""), ("other", "   "),
                      ("other", None)):
        fb.refused("COMMENT_INVALID", lambda c=cat, t=text: submit(inst, sid, fb.body(c, t)))
    assert fb.n_feedback(inst) == 1


@pytest.mark.parametrize("extra", ["events", "attempt_id", "staff_id", "tenant_id",
                                   "review_due_at"])
def test_fba11_prohibited_extra_key_malformed(inst: Any, extra: str) -> None:
    sid = fb.staff(inst, "act")
    payload = fb.body("works")
    payload[extra] = [] if extra == "events" else "x"
    fb.refused("MALFORMED", lambda: submit(inst, sid, payload))
    assert fb.n_feedback(inst) == 0


@pytest.mark.parametrize("case", ["free_screen", "free_entry", "client_app_version",
                                  "header_with_token", "contextual_without_token"])
def test_fba11b_closed_values_malformed(inst: Any, case: str) -> None:
    sid = fb.staff(inst, "act")
    payload = fb.body("works")
    if case == "free_screen":
        payload["screen"] = "my favourite screen"
    elif case == "free_entry":
        payload["entry_point"] = "sidebar"
    elif case == "client_app_version":
        payload["app_version"] = "9.9.9"
    elif case == "header_with_token":
        payload["subject_token"] = "abc.def"
    else:
        payload["entry_point"] = "contextual"
    fb.refused("MALFORMED", lambda: submit(inst, sid, payload))
    assert fb.n_feedback(inst) == 0


def test_fba12c_unseen_key_with_invalid_token_never_takes_replay_path(inst: Any) -> None:
    sid = fb.staff(inst, "act")
    fb.refused("TOKEN_INVALID", lambda: submit(inst, sid, fb.body("wrong", token="AAAA.BBBB")))
    assert fb.n_feedback(inst) == 0


# --- FBA-12 / 12b: idempotency and standing on replay ------------------------------------

def test_fba12_replay_conflicts_and_key_scope(inst: Any) -> None:
    sid, other = fb.staff(inst, "act"), fb.staff(inst, "act")
    _, item, _ = fb.el_item(inst)
    _, token = render(inst, sid, item)
    key = str(uuid.uuid4())
    original = fb.body("wrong", "first", token=token, key=key)
    first = submit(inst, sid, original)
    row = only(inst)
    assert submit(inst, sid, dict(original)) == {**first, "status": "replayed"}
    assert fb.feedback(inst) == [row]
    _, token2 = render(inst, sid, item)
    for changed in ({"category": "difficult"}, {"comment": "second"}, {"subject_token": token2}):
        fb.refused("KEY_CONFLICT", lambda c=changed: submit(inst, sid, {**original, **c}))
        assert fb.feedback(inst) == [row]
    submit(inst, other, fb.body("works", key=key))                  # same key, other staff
    assert len(fb.feedback(inst)) == 2


def test_fba12_replay_after_expiry_and_after_restart(inst: Any) -> None:
    sid = fb.staff(inst, "act")
    _, item, _ = fb.el_item(inst)
    _, token = render(inst, sid, item)
    payload = fb.body("wrong", token=token)
    submit(inst, sid, payload)
    late = fb.Clock(datetime.now(UTC) + timedelta(hours=13))
    assert submit(inst, sid, payload, clock=late)["status"] == "replayed"
    restarted = bytes(range(2, 34))                                  # new lifecycle secret
    assert submit(inst, sid, payload, secret=restarted)["status"] == "replayed"
    fb.refused("TOKEN_INVALID", lambda: submit(inst, sid, fb.body("wrong", token=token),
                                               secret=restarted))
    assert fb.n_feedback(inst) == 1


def _concurrent(inst: Any, monkeypatch: pytest.MonkeyPatch, sid: str,
                a: dict[str, Any], b: dict[str, Any]) -> tuple[Any, Any]:
    """Two real sessions: A is held right after m05.fb.receipt (advisory lock held); B must be
    seen WAITING on a heavyweight lock before A is released."""
    import el3b_support as e3b

    hold = e3b.hold_after(monkeypatch, "m05.fb.receipt", "fb-a")
    out: dict[str, Any] = {}

    def worker(name: str, payload: dict[str, Any]) -> None:
        try:
            out[name] = submit(inst, sid, payload)
        except Exception as error:  # noqa: BLE001 - compared by the row
            out[name] = error

    ta = threading.Thread(target=worker, args=("a", a), name="fb-a")
    tb = threading.Thread(target=worker, args=("b", b), name="fb-b")
    ta.start()
    assert hold.held.wait(60)
    tb.start()
    deadline = time.monotonic() + 30
    while e3b.lock_waiters(inst, "m05_fb_receipt") == 0:
        assert time.monotonic() < deadline, "B never blocked on A's advisory lock"
        time.sleep(0.05)
    hold.release.set()
    ta.join(60)
    tb.join(60)
    return out["a"], out["b"]


def test_fba12_concurrent_identical_one_row_two_receipts(inst: Any,
                                                         monkeypatch: pytest.MonkeyPatch) -> None:
    sid = fb.staff(inst, "act")
    payload = fb.body("works")
    a, b = _concurrent(inst, monkeypatch, sid, payload, dict(payload))
    assert {a["status"], b["status"]} == {"received", "replayed"}, (a, b)
    assert fb.n_feedback(inst) == 1


def test_fba12_concurrent_conflicting_one_row_one_conflict(inst: Any,
                                                           monkeypatch: pytest.MonkeyPatch) -> None:
    sid = fb.staff(inst, "act")
    payload = fb.body("works")
    a, b = _concurrent(inst, monkeypatch, sid, payload, {**payload, "category": "missing"})
    assert isinstance(a, dict) and a["status"] == "received", a
    assert isinstance(b, _fb().FeedbackRefused) and b.code == "KEY_CONFLICT", b
    assert fb.n_feedback(inst) == 1 and only(inst)["category"] == "works"


@pytest.mark.parametrize("change", ["deactivated", "read_removed", "supervisor_removed"])
def test_fba12b_standing_rechecked_on_replay(inst: Any, change: str) -> None:
    standing = "sup-only" if change == "supervisor_removed" else "read"
    sid = fb.staff(inst, standing)
    payload = fb.body("works")
    submit(inst, sid, payload)
    if change == "deactivated":
        fb.deactivate(inst, sid)
    elif change == "read_removed":
        fb.revoke(inst, sid, "read")
    else:
        fb.remove_role(inst, sid, "supervisor")
    fb.refused("STANDING_REFUSED", lambda: submit(inst, sid, payload))
    assert fb.n_feedback(inst) == 1


def test_fba12b_other_staff_same_key_gets_own_new_path(inst: Any) -> None:
    a, b = fb.staff(inst, "act"), fb.staff(inst, "act")
    payload = fb.body("works")
    submit(inst, a, payload)
    assert submit(inst, b, dict(payload))["status"] == "received"
    assert sorted(r["staff_id"] for r in fb.feedback(inst)) == sorted([a, b])


# --- FBA-13: lost response, from an independent connection ------------------------------

def _with_pool(inst: Any, sid: str, payload: dict[str, Any], pool_class: Any) -> Any:
    async def go() -> Any:
        async with fb.runtime(inst, pool_class=pool_class) as rt:
            return await fb.service(rt).submit(await fb.ctx(rt, inst, sid), payload)

    return fb.run(go())


def test_fba13_commit_then_response_lost(inst: Any) -> None:
    from test_m05_service_postgres import _faulting_pool

    sid = fb.staff(inst, "act")
    payload = fb.body("works")
    fired: list[str] = []
    with pytest.raises(_fb().FeedbackCommitUnknown):
        _with_pool(inst, sid, payload, _faulting_pool("commit_then_raise", fired))
    assert fired == ["commit_then_raise"]
    row = only(inst)
    assert (row["staff_id"], row["category"]) == (sid, "works")
    assert submit(inst, sid, payload)["status"] == "replayed"


def test_fba13_commit_fails_after_mark(inst: Any) -> None:
    from test_m05_service_postgres import _faulting_pool

    sid = fb.staff(inst, "act")
    payload = fb.body("works")
    fired: list[str] = []
    with pytest.raises(_fb().FeedbackCommitUnknown):
        _with_pool(inst, sid, payload, _faulting_pool("raise_no_commit", fired))
    assert fired == ["raise_no_commit"] and fb.n_feedback(inst) == 0
    assert submit(inst, sid, payload)["status"] == "received"
    assert fb.n_feedback(inst) == 1


def test_fba13_fault_before_mark(inst: Any) -> None:
    import service_support as sv

    sid = fb.staff(inst, "act")

    def boom() -> None:
        raise RuntimeError("fault before mark")

    async def go() -> BaseException | None:
        async with fb.runtime(inst) as rt:
            gateway = sv.Recorder(rt.gateway, before={"m05.fb.submit": boom})
            try:
                await fb.service(rt, gateway=gateway).submit(await fb.ctx(rt, inst, sid),
                                                             fb.body("works"))
            except BaseException as error:  # noqa: BLE001 - classified below
                return error
        return None

    error = fb.run(go())
    m = _fb()
    assert error is not None
    assert not isinstance(error, (m.FeedbackCommitUnknown, m.FeedbackRefused)), error
    assert fb.n_feedback(inst) == 0


# --- FBA-14: submit standing through the SQL check (route rows in part 3) ----------------

@pytest.mark.parametrize("standing", sorted(fb.STANDINGS))
def test_fba14_sql_standing_check(inst: Any, standing: str) -> None:
    """Context forged with m05.feedback.submit (route bypassed): SQL alone decides."""
    sid = fb.staff(inst, standing)
    if standing in fb.SUBMITS:
        assert submit(inst, sid, fb.body("works"))["status"] == "received"
        assert only(inst)["staff_id"] == sid
    else:
        fb.refused("STANDING_REFUSED", lambda: submit(inst, sid, fb.body("works")))
        assert fb.n_feedback(inst) == 0


def test_fba14_unknown_principal_refused(inst: Any) -> None:
    fb.refused("STANDING_REFUSED", lambda: submit(inst, str(uuid.uuid4()), fb.body("works")))
    assert fb.n_feedback(inst) == 0


def test_fba14_admin_only_general_submission_without_follow_up_read(inst: Any) -> None:
    sid = fb.staff(inst, "admin-only")
    assert submit(inst, sid, fb.body("works"))["status"] == "received"
    assert only(inst)["staff_role"] == "clinic_admin"


# --- FBA-15: due time --------------------------------------------------------------------

def _due(inst: Any, submitted: datetime, zone: str | None) -> Any:
    from psycopg import sql

    got = fb.sa.admin(inst, sql.SQL("SELECT {}.m05_fb_review_due(%s, %s)").format(
        sql.Identifier(inst.schema)), (submitted, zone))
    return got[0][0]


NY = "America/New_York"


@pytest.mark.parametrize(("local", "due_local"), [
    ("2027-01-04 10:00", "2027-01-05 23:59"),   # Mon -> Tue
    ("2027-01-05 10:00", "2027-01-06 23:59"),   # Tue -> Wed
    ("2027-01-06 10:00", "2027-01-07 23:59"),   # Wed -> Thu
    ("2027-01-07 10:00", "2027-01-08 23:59"),   # Thu -> Fri
    ("2027-01-08 10:00", "2027-01-11 23:59"),   # Fri -> Mon
    ("2027-01-09 10:00", "2027-01-11 23:59"),   # Sat -> Mon
    ("2027-01-10 10:00", "2027-01-11 23:59"),   # Sun -> Mon
    ("2027-01-05 23:59:59", "2027-01-06 23:59"),  # just before midnight
    ("2027-01-06 00:00:00", "2027-01-07 23:59"),  # midnight
    ("2027-03-12 12:00", "2027-03-15 23:59"),   # Fri before spring-forward (Mar 14)
    ("2027-03-13 12:00", "2027-03-15 23:59"),   # Sat of spring-forward weekend
    ("2027-11-05 12:00", "2027-11-08 23:59"),   # Fri before fall-back (Nov 7)
    ("2027-11-06 12:00", "2027-11-08 23:59"),   # Sat of fall-back weekend
])
def test_fba15_due_next_business_day_2359_clinic_local(inst: Any, local: str,
                                                       due_local: str) -> None:
    from zoneinfo import ZoneInfo

    zone = ZoneInfo(NY)
    fmt = "%Y-%m-%d %H:%M:%S" if local.count(":") == 2 else "%Y-%m-%d %H:%M"
    submitted = datetime.strptime(local, fmt).replace(tzinfo=zone)
    expected = datetime.strptime(due_local, "%Y-%m-%d %H:%M").replace(tzinfo=zone)
    assert _due(inst, submitted, NY) == expected


def test_fba15_no_zone_and_non_wrong(inst: Any) -> None:
    import sh2_support as sh2

    sid = fb.staff(inst, "act")
    submit(inst, sid, fb.body("difficult", "slow"))
    assert only(inst)["review_due_at"] is None and only(inst)["due_state"] is None
    sh2.settings_raw(inst, clinic_display_name=sh2.CLINIC, clinic_tz=None)
    submit(inst, sid, fb.body("wrong", "broken"))
    row = fb.feedback(inst, "category = 'wrong'")[0]
    assert row["review_due_at"] is None and row["due_state"] == "no_zone"


def test_fba15_stored_due_uses_clinic_zone(inst: Any) -> None:
    sid = fb.staff(inst, "act")
    submit(inst, sid, fb.body("wrong", "broken"))
    row = only(inst)
    assert row["due_state"] == "scheduled"
    assert row["review_due_at"] == _due(inst, row["submitted_at"], NY)


# --- FBA-16 / 17: install and privileges --------------------------------------------------

def test_fba16_fresh_install_records_fb_target(inst: Any) -> None:
    import hx1_support as h

    assert h.recorded_version(inst) == fb.FB_TARGET
    from haloflow.m05.fb_units import FB_TARGET, FB_TENANT_MIGRATIONS

    assert FB_TARGET == fb.FB_TARGET
    assert sorted(FB_TENANT_MIGRATIONS) == [
        "t255_m05_fb_tables", "t256_m05_el_case_view_v2", "t257_m05_fb_review_due",
        "t258_m05_fb_receipt_v1", "t259_m05_fb_submit_v1", "t260_m05_fb_execute_closure"]


def test_fba16_retained_upgrade_from_t254_with_data(base: Any) -> None:
    import hx1_support as h
    from staff_support import staff_manifest

    from haloflow.m01.provisioning import TenantMigrationRunner
    from haloflow.m01.provisioning.upgrader import TenantUpgrader, UpgradeRequest

    _, item, _ = fb.el_item(base)
    before = fb.view_v1(base, item)
    migrator = fb.m02_support._connection_factory(base.ids.logins[fb.sa.MIGRATOR])  # noqa: SLF001
    runner = TenantMigrationRunner(migrator, fb.fb_registry(), manifest=staff_manifest())
    fb.run(runner.apply(tenant_id=base.tenant_id, schema_key=base.schema))
    upgrader = TenantUpgrader(
        fb.m02_support._connection_factory(base.ids.logins["haloflow_provisioner"]),  # noqa: SLF001
        migrator, runner, supported_schema_versions=frozenset({fb.FB_TARGET}),
        manifest=staff_manifest())
    outcome = fb.run(upgrader.upgrade(UpgradeRequest(
        tenant_id=base.tenant_id, schema_key=base.schema, actor_id="fb-a-16",
        execution_id=uuid.uuid4())))
    assert (outcome.from_version, outcome.to_version, outcome.published) == (
        fb.VBC_OPS_TARGET, fb.FB_TARGET, True), outcome
    assert h.recorded_version(base) == fb.FB_TARGET
    assert fb.view_v1(base, item) == before
    v2 = fb.view_v2(base, item)
    assert {k: v for k, v in v2.items() if k != "subject"} == before


def test_fba16_include_fb_false_has_no_fb_tables(base: Any) -> None:
    got = fb.sa.admin(base, "SELECT count(*) FROM pg_catalog.pg_tables WHERE schemaname = %s"
                      " AND tablename LIKE 'm05\\_fb\\_%%'", (base.schema,))
    assert got[0][0] == 0


def test_fba17_runtime_and_public_privileges(inst: Any) -> None:
    schema = inst.schema
    for table in ("m05_fb_feedback", "m05_fb_events"):
        for priv in ("SELECT", "INSERT", "UPDATE", "DELETE"):
            got = fb.sa.admin(inst, "SELECT has_table_privilege('haloflow_runtime', %s, %s)",
                              (f"{schema}.{table}", priv))
            assert got[0][0] is False, (table, priv)
    rows = fb.sa.admin(inst, "SELECT p.proname, has_function_privilege('haloflow_runtime',"
                       " p.oid, 'EXECUTE'), p.proacl IS NULL OR EXISTS (SELECT 1 FROM"
                       " aclexplode(p.proacl) a WHERE a.grantee = 0 AND a.privilege_type ="
                       " 'EXECUTE') FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace"
                       " WHERE n.nspname = %s AND (p.proname LIKE 'm05\\_fb\\_%%'"
                       " OR p.proname = 'm05_el_case_view_v2')", (schema,))
    got = {name: (runtime, public) for name, runtime, public in rows}
    assert set(got) >= {"m05_el_case_view_v2", "m05_fb_review_due", "m05_fb_receipt_v1",
                        "m05_fb_submit_v1"}
    allowed = {"m05_el_case_view_v2", "m05_fb_receipt_v1", "m05_fb_submit_v1"}
    for name, (runtime, public) in got.items():
        assert public is False, name
        assert runtime is (name in allowed), name


# --- FBA-18: comment text never logged -----------------------------------------------------

def test_fba18_comment_never_in_logs(inst: Any, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level("DEBUG")
    sid = fb.staff(inst, "act")
    accepted = "the assessment page felt slow today"
    submit(inst, sid, fb.body("difficult", accepted))
    refused_text = "x" * 501
    fb.refused("COMMENT_INVALID", lambda: submit(inst, sid, fb.body("difficult", refused_text)))
    assert accepted not in caplog.text and refused_text not in caplog.text
