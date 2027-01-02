"""B11 in-context feedback, checkpoint FB-A: PostgreSQL rows (service + SQL). RED BY DESIGN.

Contract: Work Session 2026-12-29 `claude_b11-feedback-architecture-test-plan-v1r4-2027-01-01.md`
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
import json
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
            # green correction (Codex REVISE 7f605c8d FBA-G1): the render read keeps the
            # eligibility read capability, so the render context holds m05.followup.read
            got = await fb.service(rt, **kw).render(
                await fb.ctx(rt, inst, sid, frozenset({"m05.followup.read"})), item)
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


def test_fba_c2_summary_fixture_and_reason_change_on_voice_vbc_install(base: Any) -> None:
    """v1r3 positive control for FBA-03c / FBA-02c: the fixture shows a NONEMPTY summary (plan
    A), keeps the txn_ref sentinel out of the t121 view, and a later inconclusive finding
    changes both the case reason and the plan."""
    ref, item, _ = fb.el_item_summary(base)
    before = fb.view_v1(base, item)
    assert before["summary"]["plan"] == "Plan A"
    assert fb.SOURCE_SENTINEL not in json.dumps(before, default=str)
    e3.later(base, ref, "previsit", "inconclusive", "payer_unavailable", plan="Plan B",
             copay="90.00")
    e3.drain(base)
    after = fb.view_v1(base, item)
    assert after["reason"] != before["reason"]


def test_fba_c3_subject_witness_truth_table_on_voice_vbc_install(base: Any) -> None:
    """v1r4 positive control for FBA-19 (FBA-R2a): on the t254 base (subjects built from the
    v1 view, the answered attempt and the case notes), each FBA-19 witness makes exactly its
    named predicates false; the valid subject makes none false."""
    import el2_support as e2

    subjects = []
    for _ in range(2):
        _, item, vid = fb.el_item(base)
        view = fb.view_v1(base, item)
        subjects.append({
            "item_id": str(item), "case_id": view["case_id"],
            "case_version": view["case_version"], "verification_id": vid,
            "attempt_id": str(e2.attempts(base, vid)[0][0]),
            "note_cutoff_seq": max(int(n["seq"]) for n in fb.case_notes(base, view["case_id"]))})
    good, second = subjects
    witnesses = {
        "item_case": {**second, "item_id": good["item_id"]},
        "item_case_coupled": {**good, "case_id": second["case_id"]},
        "attempt_verification": {**good, "attempt_id": second["attempt_id"]},
        "verification_appointment": {**good, "verification_id": second["verification_id"],
                                     "attempt_id": second["attempt_id"]},
        "cutoff": {**good, "note_cutoff_seq": good["note_cutoff_seq"] + 1},
        "case_version": {**good, "case_version": good["case_version"] + 7}}
    assert all(fb.subject_truth(base, good).values())
    for name, subject in witnesses.items():
        truth = fb.subject_truth(base, subject)
        assert {k for k, v in truth.items() if not v} == RELATIONS[name], (name, truth)


_MODEL_TRIGGER = """
CREATE OR REPLACE FUNCTION {s}.fb_model_guard() RETURNS trigger LANGUAGE plpgsql AS $b$
BEGIN
    IF (SELECT category FROM {s}.m05_fb_feedback WHERE feedback_id = NEW.feedback_id)
       = ANY ({refused}::text[]) THEN
        RAISE EXCEPTION USING ERRCODE = '23514',
            MESSAGE = 'fb event for non-diagnostic feedback';
    END IF;
    RETURN NEW;
END $b$;
DROP TRIGGER IF EXISTS fb_model_guard ON {s}.m05_fb_events;
CREATE CONSTRAINT TRIGGER fb_model_guard AFTER INSERT ON {s}.m05_fb_events
    {deferral} FOR EACH ROW EXECUTE FUNCTION {s}.fb_model_guard();
"""


def _fba20b_verdict(got: dict[str, Any]) -> bool:
    """The FBA-20b refusal oracle, applied to one non-diagnostic write."""
    return ((got["inserted"], got["visible_in_tx"], got["stage"]) == (True, 1, "commit")
            and got["sqlstate"] == "23514" and "non-diagnostic" in str(got["message"]))


def test_fba_c4_event_stage_oracle_discriminates_on_model_storage(base: Any) -> None:
    """v1r4 positive control for FBA-20b (FBA-R3a), on LABELLED MODEL tables in the t254 base
    schema (no FB code exists; this proves the oracle, not an implementation): the correct
    deferred all-three trigger satisfies the oracle for missing/works/other and lets the
    diagnostic write commit; an IMMEDIATE trigger (refused at INSERT) and a works-only
    trigger (missing/other commit) each fail it."""
    from psycopg import sql

    s = sql.Identifier(base.schema)
    fb.sa.admin(base, sql.SQL(
        "CREATE TABLE {s}.m05_fb_feedback (feedback_id uuid PRIMARY KEY, category text);"
        " CREATE TABLE {s}.m05_fb_events (feedback_id uuid REFERENCES {s}.m05_fb_feedback,"
        " ord int, seq int, kind text, class text, reason text, created_at timestamptz,"
        " PRIMARY KEY (feedback_id, ord))").format(s=s))
    ids = {c: str(uuid.uuid4()) for c in ("difficult", "missing", "works", "other")}
    for category, fid in ids.items():
        fb.sa.admin(base, sql.SQL("INSERT INTO {}.m05_fb_feedback VALUES (%s, %s)").format(s),
                    (fid, category))

    def model(refused: list[str], deferral: str) -> None:
        text = _MODEL_TRIGGER.replace("{deferral}", deferral)
        fb.sa.admin(base, sql.SQL(text).format(s=s, refused=sql.Literal(refused)))

    def verdicts() -> dict[str, bool]:
        fb.sa.admin(base, sql.SQL("DELETE FROM {}.m05_fb_events").format(s))
        diag = fb.event_write_stages(base, ids["difficult"], 1, 1)
        assert diag["stage"] == "committed", diag
        return {c: _fba20b_verdict(fb.event_write_stages(base, ids[c], 1, 1))
                for c in ("missing", "works", "other")}

    three = ["missing", "works", "other"]
    model(three, "DEFERRABLE INITIALLY DEFERRED")
    assert verdicts() == {"missing": True, "works": True, "other": True}
    model(three, "NOT DEFERRABLE")
    assert verdicts() == {"missing": False, "works": False, "other": False}
    model(["works"], "DEFERRABLE INITIALLY DEFERRED")
    assert verdicts() == {"missing": False, "works": True, "other": False}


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
    # v1r3 (FBA-R3): the COMPLETE stored rows, not a projection
    (whole,) = fb.whole_rows(inst, "m05_fb_feedback")
    assert set(whole) == set(fb.FEEDBACK_COLS), sorted(set(whole) ^ set(fb.FEEDBACK_COLS))
    for ev in fb.whole_rows(inst, "m05_fb_events"):
        assert set(ev) == set(fb.EVENT_COLS), sorted(set(ev) ^ set(fb.EVENT_COLS))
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
    whole = fb.whole_rows(inst, "m05_fb_events")          # v1r3: complete rows
    assert len(whole) == 5 and all(set(w) == set(fb.EVENT_COLS) for w in whole)
    assert {(w["kind"], w["class"], w["reason"]) for w in whole} <= {
        (str(n["kind"]), n["class"], str(n["reason"])) for n in fb.case_notes(inst, case_id)}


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
    fb.enable_feedback_logs(caplog)                       # v1r3: capture proven first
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

def test_fba18_comment_and_token_never_in_logs(inst: Any,
                                               caplog: pytest.LogCaptureFixture) -> None:
    """v1r3 (FBA-R3): enabled capture with a positive control; success, refusal, replay and
    the two post-mark fault paths; neither comment text nor the raw token is ever logged."""
    from test_m05_service_postgres import _faulting_pool

    fb.enable_feedback_logs(caplog)
    sid = fb.staff(inst, "act")
    _, item, _ = fb.el_item(inst)
    _, token = render(inst, sid, item)
    accepted = "the assessment page felt slow today"
    payload = fb.body("difficult", accepted, token=token)
    submit(inst, sid, payload)
    submit(inst, sid, payload)                                        # replay
    refused_text = "y" * 501
    fb.refused("COMMENT_INVALID", lambda: submit(inst, sid, fb.body("difficult", refused_text)))
    lost = "the lost response comment text"
    for mode in ("commit_then_raise", "raise_no_commit"):
        with pytest.raises(_fb().FeedbackCommitUnknown):
            _with_pool(inst, sid, fb.body("difficult", f"{lost} {mode}"),
                       _faulting_pool(mode, []))
    for secret in (accepted, refused_text, lost, token, token.split(".")[0]):
        assert secret not in caplog.text


# === v1r3 additions (Codex REVISE 263186c3: FBA-R1..R4) ===================================

@pytest.fixture
def other(request: Any, m02_ids: Any, m05_reset: Any) -> Iterator[Any]:
    """A second, independent FB tenant (cross-tenant rows)."""
    yield from fb.fresh(request, m02_ids, m05_reset, label="other-tenant")


# --- FBA-R1: the authoritative standing read happens AFTER the advisory lock --------------

def _revoke(inst: Any, sid: str, change: str) -> None:
    if change == "deactivated":
        fb.deactivate(inst, sid)
    elif change == "read_removed":
        fb.revoke(inst, sid, "read")
    else:
        fb.remove_role(inst, sid, "supervisor")


@pytest.mark.parametrize("path", ["replay", "new"])
@pytest.mark.parametrize("change", ["deactivated", "read_removed", "supervisor_removed"])
def test_fba12d_standing_revoked_while_waiting_on_the_key_lock(
        inst: Any, monkeypatch: pytest.MonkeyPatch, change: str, path: str) -> None:
    """A holds (staff, key)'s advisory lock right after m05.fb.receipt; B (same principal,
    same key, a context issued BEFORE the change) is seen WAITING on it; the standing change
    commits; A is released. B must get STANDING_REFUSED: no receipt, no write. On the replay
    path A passed its post-lock check before the change and replays; on the NEW path A's
    submit re-check (step 8) runs after the change and is refused too."""
    import el3b_support as e3b

    sid = fb.staff(inst, "sup-only" if change == "supervisor_removed" else "read")
    payload = fb.body("works")
    if path == "replay":
        submit(inst, sid, payload)
    hold = e3b.hold_after(monkeypatch, "m05.fb.receipt", "fb-a")
    out: dict[str, Any] = {}

    def worker(name: str) -> None:
        try:
            out[name] = submit(inst, sid, dict(payload))
        except Exception as error:  # noqa: BLE001 - compared below
            out[name] = error

    ta = threading.Thread(target=worker, args=("a",), name="fb-a")
    tb = threading.Thread(target=worker, args=("b",), name="fb-b")
    ta.start()
    assert hold.held.wait(60)
    tb.start()
    deadline = time.monotonic() + 30
    while e3b.lock_waiters(inst, "m05_fb_receipt") == 0:
        assert time.monotonic() < deadline, "B never blocked on A's advisory lock"
        time.sleep(0.05)
    _revoke(inst, sid, change)                       # committed while B waits
    hold.release.set()
    ta.join(60)
    tb.join(60)
    m = _fb()
    assert isinstance(out["b"], m.FeedbackRefused) and out["b"].code == "STANDING_REFUSED", out
    if path == "replay":
        assert isinstance(out["a"], dict) and out["a"]["status"] == "replayed", out
        assert fb.n_feedback(inst) == 1
    else:
        assert isinstance(out["a"], m.FeedbackRefused) and out["a"].code == "STANDING_REFUSED"
        assert fb.n_feedback(inst) == 0


# --- FBA-R2: SQL subject relations, tenant binding, displayed-result binding --------------

def _signed(inst: Any, sid: str, **subject: Any) -> str:
    m = _fb()
    return str(m.TokenSigner(fb.SECRET).mint(m.Subject(**subject), tenant_id=inst.tenant_id,
                                             staff_id=sid, rendered_at=datetime.now(UTC)))


def _subject(view: dict[str, Any], item: uuid.UUID) -> dict[str, Any]:
    keys = ("case_id", "case_version", "verification_id", "attempt_id", "note_cutoff_seq")
    return {"item_id": str(item), **{k: view["subject"][k] for k in keys}}


# v1r4 (FBA-R2a): each witness makes EXACTLY the named predicates false, asserted on the
# fixture's own relations (fb.subject_truth) before the signed submission. item_case is
# isolated (the complete second subject with only item_id replaced); the v1r3 coupled
# variant stays as an additional row, never the sole witness.
RELATIONS = {"item_case": {"item_case"},
             "attempt_verification": {"attempt_verification"},
             "verification_appointment": {"verification_appointment"},
             "cutoff": {"cutoff"},
             "case_version": {"case_version"},
             "item_case_coupled": {"item_case", "verification_appointment"}}


@pytest.mark.parametrize("relation", list(RELATIONS))
def test_fba19_validly_signed_subject_with_broken_relation(inst: Any, relation: str) -> None:
    """Each token is signed with the lifecycle secret for THIS tenant and staff (it passes
    every Python check) and names a subject whose false predicates are exactly
    RELATIONS[relation] in this schema: the SQL re-check refuses SUBJECT_INVALID and nothing
    is written (observed from another connection)."""
    import el2_support as e2

    sid = fb.staff(inst, "act")
    _, item, _ = fb.el_item(inst)
    _, item2, vid2 = fb.el_item(inst)                     # a second appointment and case
    view, view2 = fb.view_v2(inst, item), fb.view_v2(inst, item2)
    good, second = _subject(view, item), _subject(view2, item2)
    assert fb.subject_truth(inst, good) == dict.fromkeys(fb.SUBJECT_PREDICATES, True)
    if relation == "item_case":
        bad = {**second, "item_id": good["item_id"]}
    elif relation == "item_case_coupled":
        bad = {**good, "case_id": second["case_id"]}
    elif relation == "attempt_verification":
        bad = {**good, "attempt_id": second["attempt_id"]}
    elif relation == "verification_appointment":
        bad = {**good, "verification_id": vid2,
               "attempt_id": str(e2.attempts(inst, vid2)[0][0])}
    elif relation == "cutoff":
        bad = {**good, "note_cutoff_seq": good["note_cutoff_seq"] + 1}
    else:
        bad = {**good, "case_version": good["case_version"] + 7}
    truth = fb.subject_truth(inst, bad)
    assert {k for k, v in truth.items() if not v} == RELATIONS[relation], truth
    fb.refused("SUBJECT_INVALID",
               lambda: submit(inst, sid, fb.body("wrong", token=_signed(inst, sid, **bad))))
    assert fb.n_feedback(inst) == 0 and fb.n_events(inst) == 0
    submit(inst, sid, fb.body("wrong", token=_signed(inst, sid, **good)))   # valid control
    assert fb.n_feedback(inst) == 1


def test_fba19b_another_tenants_real_item_is_not_found_here(inst: Any, other: Any) -> None:
    sid = fb.staff(inst, "act")
    _, foreign_item, _ = fb.el_item(other)
    foreign = _subject(fb.view_v2(other, foreign_item), foreign_item)
    fb.refused("SUBJECT_INVALID",
               lambda: submit(inst, sid, fb.body("wrong", token=_signed(inst, sid, **foreign))))
    assert fb.n_feedback(inst) == 0 and fb.n_feedback(other) == 0


def test_fba19c_sql_tenant_binding(inst: Any, other: Any) -> None:
    """The receipt and submit functions refuse a connection whose app.tenant_id is not this
    schema's tenant (step 5(a)); nothing is written in either tenant."""
    import psycopg
    from psycopg import sql

    sid = fb.staff(inst, "act")
    command = {"schema_version": 1, "staff_id": sid, "submission_key": str(uuid.uuid4()),
               "content_digest": "0" * 64}
    def call(function: str, tenant: str) -> Any:
        with fb.sa.runtime_conn(inst) as conn, conn.transaction():
            conn.execute("SELECT set_config('app.tenant_id', %s, true)", (tenant,))
            return conn.execute(sql.SQL("SELECT {}.{}(%s::jsonb)").format(
                sql.Identifier(inst.schema), sql.Identifier(function)),
                (json.dumps(command),)).fetchone()

    assert call("m05_fb_receipt_v1", inst.tenant_id) is not None    # control: own tenant
    for function in ("m05_fb_receipt_v1", "m05_fb_submit_v1"):
        with pytest.raises(psycopg.Error) as refused:
            call(function, other.tenant_id)
        # the contract's tenant refusal (section 5.0 step 5(a)), not a missing grant / function
        assert refused.value.sqlstate == "42501", (function, refused.value.sqlstate)
        assert "tenant" in str(refused.value).lower(), (function, str(refused.value))
    assert fb.n_feedback(inst) == 0 and fb.n_feedback(other) == 0


def test_fba03c_nonempty_summary_and_original_reason_are_what_is_bound(inst: Any) -> None:
    """A displayed NONEMPTY summary (plan A) and its subject name the same source answer; a
    later finding with a different plan AND a different case reason does not re-bind the
    stored attempt, cutoff or reason_code; no summary content is copied into feedback."""
    import el2_support as e2

    sid = fb.staff(inst, "act")
    ref, item, vid_a = fb.el_item_summary(inst, plan="Plan A", copay="25.00")
    view_a, token = render(inst, sid, item)
    assert view_a["summary"]["plan"] == "Plan A"
    (attempt_a,) = [str(a) for a, _, s in e2.attempts(inst, vid_a) if s == "answered"]
    assert view_a["subject"]["attempt_id"] == attempt_a           # independently observed
    e3.later(inst, ref, "previsit", "inconclusive", "payer_unavailable", plan="Plan B",
             copay="90.00")
    e3.drain(inst)
    now = fb.view_v2(inst, item)
    assert now["reason"] != view_a["reason"] and now["subject"]["attempt_id"] != attempt_a
    submit(inst, sid, fb.body("wrong", token=token))
    row = only(inst)
    assert (str(row["attempt_id"]), str(row["verification_id"])) == (attempt_a, vid_a)
    assert row["note_cutoff_seq"] == view_a["subject"]["note_cutoff_seq"]
    assert row["reason_code"] == "coverage_inactive"      # the bound note's, not the latest
    text = fb.all_fb_text(inst)
    for copied in ("Plan A", "Plan B", "25.00", "90.00", "Synthetic Payer",
                   fb.SOURCE_SENTINEL):
        assert copied not in text, copied


# --- FBA-R3: storage constraints decide, whatever the service does ------------------------

def test_fba20_retention_check_refuses_references_on_non_diagnostic(inst: Any) -> None:
    import psycopg

    sid = fb.staff(inst, "act")
    _, item, _ = fb.el_item(inst)
    _, token = render(inst, sid, item)
    submit(inst, sid, fb.body("wrong", token=token))
    diag = only(inst)
    fb.clone_feedback(inst, diag["feedback_id"])                  # valid control: diagnostic
    cleared = {c: None for c in (*fb.REF_COLS, *fb.WORKFLOW_COLS)}
    plain = {**cleared, "reference_state": "none", "review_due_at": None, "due_state": None}
    accepted = 2
    for category in ("missing", "works", "other"):
        # valid control: the same non-diagnostic row WITHOUT references is accepted, so each
        # refusal below is caused by the one restored column and nothing else
        fb.clone_feedback(inst, diag["feedback_id"], category=category, comment="x", **plain)
        accepted += 1
        assert fb.n_feedback(inst) == accepted
        for column in (*fb.REF_COLS, *fb.WORKFLOW_COLS):
            with pytest.raises(psycopg.errors.CheckViolation):
                fb.clone_feedback(inst, diag["feedback_id"], category=category, comment="x",
                                  **{**plain, column: diag[column]})
    assert fb.n_feedback(inst) == accepted


@pytest.mark.parametrize("category", ["missing", "works", "other"])
def test_fba20b_deferred_trigger_refuses_events_of_non_diagnostic_at_commit(
        inst: Any, category: str) -> None:
    """v1r4 (FBA-R3a): per non-diagnostic category, a direct event write whose INSERT
    SUCCEEDS inside the transaction (the row is visible there) and is refused AT COMMIT with
    the pinned deferred-trigger failure (SQLSTATE 23514, message naming non-diagnostic), then
    zero events from a separate connection. The diagnostic control in the same row commits."""
    sid = fb.staff(inst, "act")
    _, item, _ = fb.el_item(inst)
    _, token = render(inst, sid, item)
    submit(inst, sid, fb.body("difficult", token=token))
    diag = only(inst)
    existing = fb.events(inst, diag["feedback_id"])
    have = len(existing)
    assert 1 <= have < 5
    # valid control commits (key (feedback_id, ord); seq repeats an existing real note's seq)
    control = fb.event_write_stages(inst, diag["feedback_id"], have + 1, existing[0]["seq"])
    assert control == {"inserted": True, "visible_in_tx": 1, "stage": "committed",
                       "sqlstate": None, "message": None}, control
    assert len(fb.events(inst, diag["feedback_id"])) == have + 1
    submit(inst, sid, fb.body(category, "note" if category == "other" else None))
    (plain,) = fb.feedback(inst, "category = %s", (category,))
    got = fb.event_write_stages(inst, plain["feedback_id"], 1, existing[0]["seq"])
    assert (got["inserted"], got["visible_in_tx"], got["stage"]) == (True, 1, "commit"), got
    assert got["sqlstate"] == "23514" and "non-diagnostic" in str(got["message"]), got
    assert fb.events(inst, plain["feedback_id"]) == []


def test_fba02c_whole_row_shape_and_no_source_copy(inst: Any) -> None:
    """Every stored value is in its allowed vocabulary; the source answer's sentinel (txn_ref)
    and summary values never reach any fb relation."""
    sid = fb.staff(inst, "act")
    _, item, _ = fb.el_item_summary(inst)
    _, token = render(inst, sid, item)
    for category in ("wrong", "difficult", "automate", "missing", "works", "other"):
        submit(inst, sid, fb.body(category, "note" if category == "other" else None,
                                  token=token))
    allowed = {"context_state": {"bound", "expired", "none"},
               "reference_state": {"available", "unavailable", "none"},
               "due_state": {"scheduled", "no_zone", None}, "status": {"new"},
               "entry_point": {"header", "contextual"}, "app_version": {fb.APP_VERSION}}
    for row in fb.whole_rows(inst, "m05_fb_feedback"):
        assert set(row) == set(fb.FEEDBACK_COLS)
        for column, values in allowed.items():
            assert row[column] in values, (column, row[column])
    text = fb.all_fb_text(inst)
    for copied in (fb.SOURCE_SENTINEL, "Plan A", "25.00", "Synthetic Payer", token):
        assert copied not in text, copied


# --- FBA-R4: the public wiring (profile FB constructs the service; others do not) ----------

def test_fba16w_build_services_wires_feedback_only_for_fb(inst: Any, base: Any) -> None:
    import service_support as sv

    from haloflow.synthetic import profiles, wiring

    async def go(target: Any, profile: str) -> Any:
        async with fb.runtime(target) as rt:
            state = {"tenant_id": target.tenant_id, "staff_id": fb.staff(target, "act")}
            return wiring.build_services(rt, sv.TestNoteKeys(), state, profile=profile)

    on = fb.run(go(inst, profiles.FB))
    off = fb.run(go(base, profiles.VOICE_VBC))
    m = _fb()
    assert isinstance(on.feedback, m.FeedbackService)
    assert on.feedback.app_version == wiring.FEEDBACK_APP_VERSION
    assert off.feedback is None
