"""Incoming fax routing FX-IN, package FX3b — fax staff screen UNIT rows (no database). RED BY
DESIGN. Governing: `fx3b_support.py` (interface pin, approved copy).

- FX3b-C01 CONTROL: the approved copy in the support module equals the owner records (OD-FX7,
           OD-FX12, OD-FX13), and the reason enum it covers is the installed one
- FX3b-U01 labels and copy: the module's REASON_LABELS / notices / fallbacks equal the approved
           text exactly; REASON_LABELS is total over m05.fax_units.REASONS
- FX3b-U02 From column (OD-FX10): saved, as sent, neither, withheld
- FX3b-U03 time: UTC -> clinic time "Nov 24, 5:12 PM" (DST on both sides; no leading zeros);
           unparseable -> "Unrecognized"
- FX3b-U04 conflict cases 0-4: exactly one state change since the form, the latest state row
           of the expected kind, summary agrees -> the named notice (actor name, queue, time)
- FX3b-U05 conflict case 5 (neutral): two changes since the form; a later `opened` row is
           ignored (and alone is never a change); summary disagrees with the row; system actor;
           the principal's own change (same id, named; Codex REVISE 1); unknown kind ->
           "Check the details below." with no name, queue or time
- FX3b-U07 lead (OD-FX14): the approved lead for every named case 0-4, the neutral lead for case
           5 only
- FX3b-U08 one capture (Codex green review), deterministic interleaving with a scripted fax
           service: a competing file between the two reads of the capture (both attempts) gives
           the neutral alert, the filed state and no Move / Mark filed; a change that settles
           before the retry renders the settled state; a stable capture gives the named alert
           with forms bound to the captured version
- FX3b-U06 escaping: names, queue names and sender text are HTML-escaped where rendered by the
           module's builders (`esc`), never double-escaped in the notice text
"""

from __future__ import annotations

from typing import Any

import fx3b_support as f
import pytest

ME = "11111111-1111-4111-8111-111111111111"
DANA = "22222222-2222-4222-8222-222222222222"
CHRIS = "33333333-3333-4333-8333-333333333333"
X = "aaaaaaaa-0000-4000-8000-000000000001"   # attempted queue
Y = "aaaaaaaa-0000-4000-8000-000000000002"   # actual queue
Z = "aaaaaaaa-0000-4000-8000-000000000003"   # original queue
NAMES = {DANA: "Dana Reyes", CHRIS: "Chris Ode", ME: "Demo Clinic Admin"}
QUEUES = {X: "Labs/Results", Y: "Imaging", Z: "General"}
T_RECEIVED = "2026-11-24T21:00:00.000000Z"
T_CHANGE = "2026-11-24T22:12:00.000000Z"    # 5:12 PM EST
T_OPEN = "2026-11-24T22:20:00.000000Z"
TIME = "Nov 24, 5:12 PM"


def _row(seq: int, action: str, actor: str | None, frm: str | None, to: str | None,
         at: str) -> dict[str, Any]:
    return {"seq": seq, "action": action, "actor": actor, "from_queue_id": frm,
            "to_queue_id": to, "at": at}


def _fax(state: str, queue: str | None, version: int) -> dict[str, Any]:
    return {"fax_id": "ffffffff-0000-4000-8000-000000000001", "state": state, "queue_id": queue,
            "version": version, "reason": None, "pages": 1, "received_at": T_RECEIVED,
            "sender_last4": "0101", "sender_display": {"text": None, "source": "none"}}


def _notice(attempt: str, attempted: str | None, expected: int, fax: dict[str, Any],
            rows: list[dict[str, Any]]) -> str:
    out: str = f.fax_ui().conflict_notice(attempt, attempted, expected, fax, rows, NAMES, QUEUES,
                                          f.CLINIC_TZ, ME)
    return out


def test_fx3b_c01_copy_controls() -> None:
    """C."""
    from haloflow.m05 import fax_units

    assert tuple(f.REASON_LABELS) == fax_units.REASONS
    assert f.CONFLICT_LEAD.startswith("Nothing was changed.")
    assert set(f.CASES) == {0, 1, 2, 3, 4, 5}
    assert f.clinic_time(__import__("datetime").datetime.fromisoformat(
        T_CHANGE.replace("Z", "+00:00"))) == TIME


def test_fx3b_u01_labels_and_copy() -> None:
    """A."""
    from haloflow.m05 import fax_units

    ui = f.fax_ui()
    assert ui.UI_PREFIX == f.UI
    assert ui.REASON_LABELS == f.REASON_LABELS
    assert set(ui.REASON_LABELS) == set(fax_units.REASONS)
    assert (ui.ENTRY_LABEL, ui.SORTING_HEADING) == (f.ENTRY_LABEL, f.SORTING_HEADING)
    assert (ui.UNKNOWN_SENDER, ui.SENDER_HIDDEN) == (f.UNKNOWN_SENDER, f.SENDER_HIDDEN)
    assert (ui.SYSTEM_ACTOR, ui.UNKNOWN_STAFF) == (f.SYSTEM_ACTOR, f.UNKNOWN_STAFF)
    assert (ui.FILED_NOTICE, ui.CONFLICT_LEAD, ui.REFRESH_LABEL) == (
        f.FILED_NOTICE, f.CONFLICT_LEAD, f.REFRESH_LABEL)
    assert ui.NEUTRAL_LEAD == f.NEUTRAL_LEAD                         # OD-FX14


@pytest.mark.parametrize(("display", "last4", "expected"), [
    ({"text": "Valley Radiology", "source": "saved"}, "0199", "Valley Radiology · ending 0199"),
    ({"text": "Valley Radiology •••0199", "source": "as_sent"}, "0199",
     "Valley Radiology •••0199 (as sent) · ending 0199"),
    ({"text": None, "source": "none"}, "0199", "Unknown sender · ending 0199"),
    ({"text": None, "source": "none"}, None, "Sender number not shown"),
    ({"text": "Valley Radiology", "source": "saved"}, None, "Valley Radiology"),
], ids=["saved", "as-sent", "neither", "withheld", "saved-no-number"])
def test_fx3b_u02_from_text(display: dict[str, Any], last4: str | None, expected: str) -> None:
    """A."""
    fax = _fax("routed", Y, 1) | {"sender_display": display, "sender_last4": last4}
    assert f.fax_ui().from_text(fax) == expected


@pytest.mark.parametrize(("at", "expected"), [
    (T_CHANGE, TIME),                                  # EST (UTC-5)
    ("2026-07-04T13:05:00.000000Z", "Jul 4, 9:05 AM"),  # EDT (UTC-4)
    ("2026-11-25T04:59:59.000000Z", "Nov 24, 11:59 PM"),
    ("2026-11-25T05:00:00.000000Z", "Nov 25, 12:00 AM"),
    ("2026-11-25T17:00:00.000000Z", "Nov 25, 12:00 PM"),
    ("not a time", "Unrecognized"),
])
def test_fx3b_u03_when_text(at: str, expected: str) -> None:
    """A."""
    assert f.fax_ui().when_text(at, f.CLINIC_TZ) == expected


def _received(queue: str | None = Z) -> dict[str, Any]:
    if queue is None:
        return _row(1, "received_needs_sorting", None, None, None, T_RECEIVED)
    return _row(1, "received_routed", None, None, queue, T_RECEIVED)


NAMED = [
    # case 0: A moves to X; Dana moved it to Y first; Chris opened it later (ignored)
    pytest.param("move", X, 1, _fax("routed", Y, 2),
                 [_received(), _row(2, "moved", DANA, Z, Y, T_CHANGE),
                  _row(3, "opened", CHRIS, None, None, T_OPEN)],
                 f.case_text(0, x="Labs/Results", y="Imaging", name="Dana Reyes", time=TIME),
                 id="case0-move-after-move-later-open"),
    # case 1: A moves to X; Dana filed it
    pytest.param("move", X, 1, _fax("filed", Z, 2),
                 [_received(), _row(2, "filed", DANA, Z, Z, T_CHANGE)],
                 f.case_text(1, x="Labs/Results", name="Dana Reyes", time=TIME),
                 id="case1-move-after-file"),
    # case 2: A files; Dana moved it to Y
    pytest.param("file", None, 1, _fax("routed", Y, 2),
                 [_received(), _row(2, "moved", DANA, Z, Y, T_CHANGE)],
                 f.case_text(2, y="Imaging", name="Dana Reyes", time=TIME),
                 id="case2-file-after-move"),
    # case 3: A files; Dana filed it
    pytest.param("file", None, 1, _fax("filed", Z, 2),
                 [_received(), _row(2, "filed", DANA, Z, Z, T_CHANGE)],
                 f.case_text(3, name="Dana Reyes", time=TIME),
                 id="case3-file-after-file"),
    # case 4: A sorts into X; Dana sorted it into Y
    pytest.param("sort", X, 1, _fax("routed", Y, 2),
                 [_received(None), _row(2, "sorted", DANA, None, Y, T_CHANGE)],
                 f.case_text(4, x="Labs/Results", y="Imaging", name="Dana Reyes", time=TIME),
                 id="case4-sort-after-sort"),
]


@pytest.mark.parametrize(("attempt", "attempted", "expected_version", "fax", "rows", "want"),
                         NAMED)
def test_fx3b_u04_named_cases(attempt: str, attempted: str | None, expected_version: int,
                              fax: dict[str, Any], rows: list[dict[str, Any]], want: str) -> None:
    """A."""
    assert _notice(attempt, attempted, expected_version, fax, rows) == want


NEUTRAL = [
    # Codex case 5: A sorts; Dana sorted into Y, then Chris moved it to X (two changes)
    pytest.param("sort", X, 1, _fax("routed", X, 3),
                 [_received(None), _row(2, "sorted", DANA, None, Y, T_CHANGE),
                  _row(3, "moved", CHRIS, Y, X, T_OPEN)], id="sort-then-move"),
    # A sorts; Dana sorted, then filed (two changes)
    pytest.param("sort", X, 1, _fax("filed", Y, 3),
                 [_received(None), _row(2, "sorted", DANA, None, Y, T_CHANGE),
                  _row(3, "filed", DANA, Y, Y, T_OPEN)], id="sort-then-file"),
    # A moves; two moves since the form
    pytest.param("move", X, 1, _fax("routed", Y, 3),
                 [_received(), _row(2, "moved", DANA, Z, X, T_CHANGE),
                  _row(3, "moved", CHRIS, X, Y, T_OPEN)], id="two-moves"),
    # the summary disagrees with the latest state row (queue)
    pytest.param("move", X, 1, _fax("routed", Z, 2),
                 [_received(), _row(2, "moved", DANA, Z, Y, T_CHANGE)], id="summary-disagrees"),
    # the summary disagrees with the latest state row (state)
    pytest.param("file", None, 1, _fax("routed", Z, 2),
                 [_received(), _row(2, "filed", DANA, Z, Z, T_CHANGE)], id="state-disagrees"),
    # only an `opened` row since the form: a refusal without a state change names no one
    pytest.param("move", X, 1, _fax("routed", Z, 1),
                 [_received(), _row(2, "opened", CHRIS, None, None, T_OPEN)], id="open-only"),
    # the change kind does not match the case (file attempt, latest row is a sort)
    pytest.param("file", None, 1, _fax("routed", Y, 2),
                 [_received(None), _row(2, "sorted", DANA, None, Y, T_CHANGE)],
                 id="kind-mismatch"),
    # a state row with no staff actor
    pytest.param("move", X, 1, _fax("routed", Y, 2),
                 [_received(), _row(2, "moved", None, Z, Y, T_CHANGE)], id="system-actor"),
    # Codex REVISE 1: the principal itself made the change (another tab); the actor is named
    # ("Demo Clinic Admin") and otherwise satisfies case 0, but ids match -> neutral
    pytest.param("move", X, 1, _fax("routed", Y, 2),
                 [_received(), _row(2, "moved", ME, Z, Y, T_CHANGE)], id="self-named-actor"),
]


@pytest.mark.parametrize(("attempt", "attempted", "expected_version", "fax", "rows"), NEUTRAL)
def test_fx3b_u05_neutral_case(attempt: str, attempted: str | None, expected_version: int,
                               fax: dict[str, Any], rows: list[dict[str, Any]]) -> None:
    """A."""
    got = _notice(attempt, attempted, expected_version, fax, rows)
    assert got == f.case_text(5)
    for leaked in ("Dana Reyes", "Chris Ode", "Demo Clinic Admin", "Imaging", "Labs/Results",
                   "General", "PM", "AM"):
        assert leaked not in got, leaked


def test_fx3b_u05b_unnamed_actor_is_neutral() -> None:
    """A: a staff actor with no display name never yields a named notice."""
    fax = _fax("routed", Y, 2)
    rows = [_received(), _row(2, "moved", "44444444-4444-4444-8444-444444444444", Z, Y,
                              T_CHANGE)]
    assert _notice("move", X, 1, fax, rows) == f.case_text(5)


def test_fx3b_u06_escaping() -> None:
    """A."""
    ui = f.fax_ui()
    assert ui.esc('<b>"R&D" Fax</b>') == "&lt;b&gt;&quot;R&amp;D&quot; Fax&lt;/b&gt;"
    fax = _fax("routed", Y, 1) | {"sender_display": {"text": "A&B <Labs>", "source": "saved"}}
    assert ui.from_text(fax) == "A&B <Labs> · ending 0101"   # plain text; escaped once at render
    names = {DANA: "Dana <Reyes>"}
    got = ui.conflict_notice("move", X, 1, _fax("routed", Y, 2),
                             [_received(), _row(2, "moved", DANA, Z, Y, T_CHANGE)],
                             names, QUEUES, f.CLINIC_TZ, ME)
    assert "Dana <Reyes>" in got and "&lt;" not in got


@pytest.mark.parametrize("case", [0, 1, 2, 3, 4, 5])
def test_fx3b_u07_notice_lead(case: int) -> None:
    """A (OD-FX14)."""
    line = f.case_text(case, x="Labs/Results", y="Imaging", name="Dana Reyes", time=TIME)
    assert f.fax_ui().notice_lead(line) == (f.NEUTRAL_LEAD if case == 5 else f.CONFLICT_LEAD)


# ---------------------------------------------------------------- U08: one capture, interleaved

FID = "ffffffff-0000-4000-8000-000000000001"
QUEUE_ROWS = [{"queue_id": X, "name": "Labs/Results", "active": True, "position": 1},
              {"queue_id": Y, "name": "Imaging", "active": True, "position": 2},
              {"queue_id": Z, "name": "General", "active": True, "position": 3}]
MOVED = [_received(), _row(2, "moved", DANA, Z, Y, T_CHANGE)]
FILED = MOVED + [_row(3, "filed", CHRIS, Y, Y, T_OPEN)]


class _ScriptedFax:
    """Returns the next scripted summary on each get and history on each history call."""

    def __init__(self, gets: list[dict[str, Any]], histories: list[list[dict[str, Any]]]) -> None:
        self.gets, self.histories = list(gets), list(histories)

    async def get(self, _context: Any, _fax_id: Any) -> dict[str, Any]:
        return {"fax": self.gets.pop(0)}

    async def history(self, _context: Any, _fax_id: Any) -> dict[str, Any]:
        return {"fax_id": FID, "history": self.histories.pop(0)}

    async def queues(self, _context: Any) -> dict[str, Any]:
        return {"queues": QUEUE_ROWS}


def _scripted_page(monkeypatch: pytest.MonkeyPatch, gets: list[dict[str, Any]],
                   histories: list[list[dict[str, Any]]], attempt: str,
                   attempted: str | None) -> tuple[int, Any]:
    import asyncio
    import uuid
    from types import SimpleNamespace

    ui = f.fax_ui()

    async def context(_services: Any, _route: str) -> object:
        return object()

    async def names(_lifecycle: Any, _ids: Any) -> dict[str, str]:
        return dict(NAMES)

    monkeypatch.setattr(ui, "staff_context", context)
    monkeypatch.setattr(ui, "_names", names)
    fax = _ScriptedFax(gets, histories)
    lifecycle = SimpleNamespace(csrf_token="tok",
                                services=SimpleNamespace(fax=fax, staff_id=ME))
    resp = asyncio.run(ui.conflict_page(lifecycle, uuid.UUID(FID), attempt, attempted, 1))
    parser = f._Parser()
    parser.feed(bytes(resp.body).decode("utf-8"))
    parser.close()
    assert not fax.gets and not fax.histories, "every scripted read consumed"
    return resp.status_code, parser


def _alerts(parser: Any) -> list[str]:
    return [f._norm(a) for a in parser.alerts]


def _actions(parser: Any) -> set[str]:
    return {form.action.rsplit("/", 1)[1] for form in parser.forms}


def test_fx3b_u08a_competing_file_between_reads_is_neutral(
        monkeypatch: pytest.MonkeyPatch) -> None:
    """A: get sees routed v2 (moved by Dana); a competing file lands before the second get, on
    both attempts -> unstable capture: neutral alert, filed state, no Move / Mark filed."""
    routed, filed = _fax("routed", Y, 2), _fax("filed", Y, 3)
    status, page = _scripted_page(monkeypatch, [routed, filed, routed, filed],
                                  [MOVED, MOVED], "move", X)
    assert status == 409
    assert _alerts(page) == [f.alert_text(5)]
    assert "move" not in _actions(page) and "file" not in _actions(page)
    text = " ".join(t for t in page.alerts[0])
    assert "Dana Reyes" not in text and "Imaging" not in text


def test_fx3b_u08b_change_settles_before_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    """A: first attempt unstable (v2 then v3); the retry is stable at v3 (filed after a move:
    two changes since the form) -> neutral alert from the settled capture, filed, no forms."""
    routed, filed = _fax("routed", Y, 2), _fax("filed", Y, 3)
    status, page = _scripted_page(monkeypatch, [routed, filed, filed, filed],
                                  [MOVED, FILED], "move", X)
    assert status == 409
    assert _alerts(page) == [f.alert_text(5)]
    assert _actions(page) & {"move", "file", "sort"} == set()


def test_fx3b_u08c_stable_capture_names_the_change(monkeypatch: pytest.MonkeyPatch) -> None:
    """A: a stable capture (v2 twice) -> the named case-0 alert and forms at version 2."""
    routed = _fax("routed", Y, 2)
    status, page = _scripted_page(monkeypatch, [routed, routed], [MOVED], "move", X)
    assert status == 409
    assert _alerts(page) == [f.alert_text(0, x="Labs/Results", y="Imaging", name="Dana Reyes",
                                          time=TIME)]
    forms = {form.action.rsplit("/", 1)[1]: form for form in page.forms}
    assert set(forms) >= {"move", "file"} and "sort" not in forms
    assert forms["move"].fields["expected_version"] == ["2"]
    assert forms["file"].fields["expected_version"] == ["2"]
