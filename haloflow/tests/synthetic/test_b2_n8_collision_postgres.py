"""VBC P1a amendment V25a / V26a: the B2 profile normalises ONLY intent-derived identities.

Governing contract: `haloflow.synthetic.view` (B2 S1/S2) - `profile_digest` is the sha256 of
the view "with ONLY intent-derived identities normalised (nonce, schema key, tenant id, n8
login names, ...)", so it is comparable across installs and equal to the pinned
installed-state profile for EVERY legitimate install, and deterministic text is never rewritten.

Defects pinned here (diagnosis: Work Session V25a packet, map v6/v7):
- V25a (CI 51174207528 attempt 1, test_el5_p11h_wrong_kind): the 8-hex nonce prefix n8 was
  replaced as a bare substring anywhere in the view; `56e7c2bf` inside the ledger checksum of
  t063_m05_directory_v2 was rewritten and a legitimate install refused STATE_DIVERGED:profile.
- V26a (Codex 82c11d6c): replacing n8 wherever it is a WHOLE token still rewrites deterministic
  text, e.g. the fixed workload ids 00000000-0000-4000-8000-00000005a00x (composition W_*) when
  n8 is `00000000`. A token boundary does not make a value an intent identity.

The intent-derived forms of n8 in a capture are exactly the install's login role names
`haloflow_syn_<n8>_<suffix>` (state["logins"][*]["role"]; measured in every profile, map v7
section 1); tenant id, ticket and support actor carry n8 too and have their own placeholders.

Rows
- V25a-U1  unit: n8 taken from the start / middle / end of a 64-hex checksum -> the checksum row
           is unchanged; every login role name, the tenant id, ticket and support actor still
           normalise to their placeholders.
- V26a-U2  unit, n8 = `00000000`: deterministic values containing n8 as a separate token are
           unchanged - each fixed composition workload id (W_DIRECTORY, W_DISPATCH, W_INGRESS,
           W_TIMER) in a row, a quoted `"00000000"` and a space-delimited token; the login role
           names of the same install still normalise.
- V25a-P1  PostgreSQL, profiles `default` and `eligibility`: a reference install gives the live
           ledger checksums; a second install on a fresh cluster whose nonce is FORCED so that n8
           equals an 8-hex window inside one checksum (a) reaches `ready`; read independently
           after the run, (b) its capture's profile_digest equals the pinned `ready` point,
           (c) the normalised ledger row carries the raw checksum, (d) the ledger equals the
           reference install's. A control install with a non-colliding nonce passes the same.
- V26a-P2  PostgreSQL, every profile (default, eligibility, fax, voice; each has the fixed
           workload ids in m05_intake_map / m05_intake_workloads, fax also m05_fx_workloads,
           voice also m05_av_emr_connectors): nonce forced with n8 = `00000000`: (a) `ready`;
           (b) profile_digest equals the pinned `ready` point; (c) every producer_workload_id read
           from the database by SQL appears verbatim in the normalised m05_intake_map rows and
           W_TIMER is among them; (d) for every row component, the count of `00000000` tokens in
           the normalised rows equals the count in the raw database rows once the install's own
           n8-bearing identities (nonce, schema key, tenant id, ticket, support actor, login role
           names, all read from the state file) are set aside.

V26e (Codex c4084d27): a FULL-value substitution is no safer than n8. A legal 32-hex nonce can
equal a 32-character window of a deterministic checksum, and the install's intent-window second
can equal a seeded timestamp literal (`effective_from` 2026-11-05T00:00:00+00:00). Measured intent
contexts (map v8 section 1): the nonce and the target database name occur only in the `database`
component (its name and the installer's `haloflow-synthetic:<nonce>` comment); starts_at /
expires_at only as the whole value of shared.support_access_grants.{starts_at, created_at,
expires_at} and shared.support_operator_logins.added_at.
- V26e-U3  unit, nonce = the first / last 32 characters of a 64-hex checksum: the view-wide
           normaliser leaves the checksum row unchanged; the nonce's n8-bearing intent forms
           still normalise.
- V26e-U4  unit: a seeded `effective_from` literal equal to the install's starts_at, and one
           equal to its expires_at, are unchanged by the view-wide normaliser.
- V26e-P3  PostgreSQL, profiles `default` and `eligibility`: nonce FORCED to a 32-character window
           of a live ledger checksum (reference install first): (a) ready; (b) pinned ready
           digest; (c) the normalised ledger row carries the raw checksum; (d) the ledger equals
           the reference install's; (e) intent still normalised: the `database` component
           carries `haloflow-synthetic:<NONCE>` and `<TARGETDB>`, and every remaining occurrence of
           the raw nonce in the normalised view lies inside that checksum; (f) the intent window
           is normalised in exactly its contexts (grant starts_at / created_at = <STARTS>,
           expires_at = <EXPIRES>, operator login added_at = <STARTS>).
Clock collision at install level is not reachable by a legitimate install today: the window
must contain the real install time (the grant expires after 2 h and `_check_new_rows` bounds
database clocks by the real clock) and every seeded literal is a past date; U4 pins the
normaliser, P3 (f) pins the intent contexts.
V26g (Codex f7124cec): the target database name is an accepted operator input (dsn.py: any
`haloflow_test*` dbname) and may CONTAIN another intent value - the nonce, the schema key or a
login role name of the same install. The database row must normalise field by field by whole
value: name `<TARGETDB>` iff it equals the target, comment `haloflow-synthetic:<NONCE>` iff it
equals the installer's comment, whatever the substitution order.
- V26g-U5  unit, `view._norm_database` (the database-row normaliser): targets
           haloflow_test_<nonce>, haloflow_test_tenant_<n16>,
           haloflow_test_haloflow_syn_<n8>_support
           and a non-overlapping control -> name `<TARGETDB>`, comment `haloflow-synthetic:<NONCE>`,
           owner and ACL fields still take the view-wide normaliser (login role, <BOOT>).
- V26g-P4  PostgreSQL, profile `default`, the same four targets (each created on a fresh cluster
           and passed to `init` in the admin DSN; nonce forced): (a) ready; (b) pinned ready
           digest; (c) the normalised database row is name `<TARGETDB>` and comment
           `haloflow-synthetic:<NONCE>`; (d) read independently by SQL: current_database() is the
           raw target and its comment is the raw `haloflow-synthetic:<nonce>`.
The database row is written by the shared `stamped`-phase path for every profile (one target-row
comment, one name), so `default` covers it; P2/P3 exercise the other profiles' installs.
"""
from __future__ import annotations

import json
import re
import secrets as _secrets
import types
import uuid
from pathlib import Path
from typing import Any

import b2_support as s
import pytest

CHECKSUM = "2b42e73b8ed4a23c698a59d0b67b7de16bccb156e7c2bf81c4b3c461f60c571c"
SUFFIXES = ("audit_projector", "migrator", "provisioner", "runtime", "support")
ZERO = "00000000"
TOKEN = re.compile(r"(?<![0-9A-Za-z])00000000(?![0-9A-Za-z])")


def _state(nonce: str) -> dict[str, Any]:
    n8, n16 = nonce[:8], nonce[:16]
    return {"nonce": nonce, "schema_key": f"tenant_{n16}", "tenant_id": f"clinic-syn-{n8}",
            "ticket_reference": f"SYN-{n8}", "target": "haloflow_test_syn_target",
            "logins": {x: {"role": f"haloflow_syn_{n8}_{x}"} for x in SUFFIXES},
            "support": {"decision_ref": "d" * 64, "starts_at": "2026-12-23T00:00:00+00:00",
                        "expires_at": "2026-12-24T00:00:00+00:00",
                        "actor_id": f"syn-support-{n8}"}}


def _intent_normalised(view: Any, subs: Any, n8: str) -> None:
    for x in SUFFIXES:
        role = f"haloflow_syn_{n8}_{x}"
        assert view._norm(role, subs) == f"haloflow_syn_<N8>_{x}", role
        assert view._norm(f'["{role}", "False"]', subs) == f'["haloflow_syn_<N8>_{x}", "False"]'
    for intent, expected in [(f"clinic-syn-{n8}", "<TENANT>"), (f"SYN-{n8}", "<TICKET>"),
                             (f"syn-support-{n8}", "<SUPPORT_ACTOR>")]:
        assert view._norm(intent, subs) == expected, (intent, view._norm(intent, subs))


@pytest.mark.parametrize("at", [0, 28, 56])
def test_v25a_u1_n8_inside_a_token_is_not_normalised(at: int) -> None:
    view = s.mod("view")
    n8 = CHECKSUM[at:at + 8]
    subs = view._substitutions(_state(n8 + "0f1e2d3c4b5a69788796a5b4"), {})
    row = json.dumps({"checksum": CHECKSUM, "migration_id": "t063_m05_directory_v2"})
    assert view._norm(row, subs) == row                       # deterministic text untouched
    _intent_normalised(view, subs, n8)


def test_v26a_u2_n8_as_a_separate_deterministic_token_is_not_normalised() -> None:
    view, comp = s.mod("view"), s.mod("composition")
    subs = view._substitutions(_state(ZERO + "0f1e2d3c4b5a69788796a5b4"), {})
    fixed = [comp.W_DIRECTORY, comp.W_DISPATCH, comp.W_INGRESS, comp.W_TIMER]
    assert all(w.startswith(ZERO + "-") for w in fixed), fixed
    for w in fixed:
        row = json.dumps({"item_kind": "x", "producer_workload_id": w})
        assert view._norm(row, subs) == row, w
    for text in (f'"{ZERO}"', f"a {ZERO} b", f"[{ZERO}]"):
        assert view._norm(text, subs) == text, text
    _intent_normalised(view, subs, ZERO)


@pytest.mark.parametrize("window", ["first", "last"])
def test_v26e_u3_full_nonce_inside_a_checksum_is_not_normalised(window: str) -> None:
    view = s.mod("view")
    nonce = CHECKSUM[:32] if window == "first" else CHECKSUM[32:]
    subs = view._substitutions(_state(nonce), {})
    row = json.dumps({"checksum": CHECKSUM, "migration_id": "t063_m05_directory_v2"})
    assert view._norm(row, subs) == row
    _intent_normalised(view, subs, nonce[:8])


def test_v26e_u4_seeded_timestamp_equal_to_the_window_is_not_normalised() -> None:
    view = s.mod("view")
    state = _state("0f1e2d3c4b5a69788796a5b4c3d2e1f0")
    state["support"].update(starts_at="2026-11-05T00:00:00+00:00",
                            expires_at="2026-11-05T02:00:00+00:00")
    subs = view._substitutions(state, {})
    for literal in ("2026-11-05T00:00:00+00:00", "2026-11-05T02:00:00+00:00"):
        row = json.dumps({"effective_from": literal, "payer_id": "SYN-PAYER-1"})
        assert view._norm(row, subs) == row, literal


def _targets(nonce: str) -> dict[str, str]:
    return {"nonce": f"haloflow_test_{nonce}", "schema": f"haloflow_test_tenant_{nonce[:16]}",
            "login": f"haloflow_test_haloflow_syn_{nonce[:8]}_support",
            "control": "haloflow_test_v26g_control"}


@pytest.mark.parametrize("overlap", ["nonce", "schema", "login", "control"])
def test_v26g_u5_target_name_overlapping_intent_normalises_whole(overlap: str) -> None:
    view = s.mod("view")
    nonce = CHECKSUM[:32]
    state = _state(nonce)
    state["target"] = _targets(nonce)[overlap]
    subs = view._substitutions(state, {})
    boot = re.compile(r"(?<![A-Za-z0-9_$])bootuser(?![A-Za-z0-9_$])")
    row = [state["target"], "bootuser",
           f"{{bootuser=CTc/bootuser,haloflow_syn_{nonce[:8]}_runtime=c/bootuser}}",
           "True", "-1", "False", f"haloflow-synthetic:{nonce}"]
    assert view._norm_database(row, state, subs, boot) == [
        "<TARGETDB>", "<BOOT>", "{<BOOT>=CTc/<BOOT>,haloflow_syn_<N8>_runtime=c/<BOOT>}",
        "True", "-1", "False", "haloflow-synthetic:<NONCE>"], (overlap, state["target"])


def _forced(nonce: str) -> types.SimpleNamespace:
    """`secrets` as seen by provision, with only the 16-byte nonce draw forced."""

    def token_hex(n: int | None = None) -> str:
        return nonce if n == 16 else _secrets.token_hex(n)

    return types.SimpleNamespace(token_hex=token_hex, token_bytes=_secrets.token_bytes,
                                 token_urlsafe=_secrets.token_urlsafe)


def _init(c: s.PgCluster, st: Path, profile: str) -> Any:
    kw = {} if profile == "default" else {"profile": profile}
    return s.mod("provision").init(s.environ_for(c, st), attest_flag=True, **kw)


def _ledger_checksums(c: s.PgCluster) -> dict[str, str]:
    with c.connect() as d:
        return {str(m): str(k) for m, k in d.execute(
            "SELECT migration_id, checksum FROM shared.schema_migrations ORDER BY 1")}


def _ready_capture(c: s.PgCluster, st: Path, profile: str, db: str = s.TARGET_DB) -> Any:
    provision, view = s.mod("provision"), s.mod("view")
    state = s.read_state(st)
    with c.connect(db) as d, provision.active_profile(profile):
        cap = view.capture(d, state)
        assert cap.profile_digest == provision.POINTS[provision.COMPLETION["ready"]]
    return state, cap


@pytest.mark.postgres
@pytest.mark.parametrize("case", ["collision", "control"])
@pytest.mark.parametrize("profile", ["default", "eligibility"])
def test_v25a_p1_n8_collision_install_reaches_ready(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                    profile: str, case: str) -> None:
    provision = s.mod("provision")
    with s.cluster(tmp_path / "ref") as c:                     # reference install (random nonce)
        assert _init(c, s.state_dir(tmp_path, "ref-state"), profile).phase == "ready"
        checksums = _ledger_checksums(c)
    s.reap()
    mid, checksum = sorted(checksums.items())[len(checksums) // 2]
    if case == "collision":
        nonce = checksum[24:32] + uuid.uuid4().hex[:24]
    else:
        nonce = uuid.uuid4().hex
        while any(nonce[:8] in v for v in checksums.values()):
            nonce = uuid.uuid4().hex
    monkeypatch.setattr(provision, "secrets", _forced(nonce))
    st = s.state_dir(tmp_path)
    with s.cluster(tmp_path / "x") as c:
        assert _init(c, st, profile).phase == "ready", (case, nonce)          # (a)
        state, cap = _ready_capture(c, st, profile)                          # (b)
        assert state["nonce"] == nonce
        ledger = cap.normalised["rows:shared.schema_migrations"]
        row = next(json.loads(r) for r in ledger if json.loads(r)["migration_id"] == mid)
        assert row["checksum"] == checksum, (case, row)                        # (c)
        assert _ledger_checksums(c) == checksums                               # (d)
    s.reap()


@pytest.mark.postgres
@pytest.mark.parametrize("profile", ["default", "eligibility", "fax", "voice"])
def test_v26a_p2_zero_prefix_nonce_install_preserves_fixed_ids(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, profile: str) -> None:
    provision, comp = s.mod("provision"), s.mod("composition")
    nonce = ZERO + uuid.uuid4().hex[:24]
    monkeypatch.setattr(provision, "secrets", _forced(nonce))
    st = s.state_dir(tmp_path)
    with s.cluster(tmp_path / "x") as c:
        assert _init(c, st, profile).phase == "ready", nonce                 # (a)
        state, cap = _ready_capture(c, st, profile)                          # (b)
        assert state["nonce"] == nonce
        schema = str(state["schema_key"])
        with c.connect() as d:                                               # (c) by SQL
            ids = {str(r[0]) for r in d.execute(
                f'SELECT producer_workload_id FROM "{schema}".m05_intake_map')}
        assert comp.W_TIMER in ids, ids
        text = json.dumps(cap.normalised["rows:<SCHEMA>.m05_intake_map"])
        for w in ids:
            assert w in text, w
        intent = sorted({str(state["nonce"]), schema, str(state["tenant_id"]),
                         str(state["ticket_reference"]), str(state["support"]["actor_id"]),
                         *(str(v["role"]) for v in state["logins"].values())},
                        key=len, reverse=True)       # the install's own n8-bearing identities
        for table, raws in cap.rows.items():                                 # (d)
            if not table.startswith((schema + ".", "shared.")):
                continue
            key = "rows:" + table.replace(schema, "<SCHEMA>", 1)
            raw = 0
            for r in raws:
                text = json.dumps(r, sort_keys=True)
                for value in intent:
                    text = text.replace(value, "<intent>")
                raw += len(TOKEN.findall(text))
            norm = sum(len(TOKEN.findall(x)) for x in cap.normalised.get(key, []))
            assert norm == raw, (table, raw, norm)
    s.reap()


@pytest.mark.postgres
@pytest.mark.parametrize("profile", ["default", "eligibility"])
def test_v26e_p3_full_nonce_checksum_window_install_reaches_ready(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, profile: str) -> None:
    provision = s.mod("provision")
    with s.cluster(tmp_path / "ref") as c:                     # reference install (random nonce)
        assert _init(c, s.state_dir(tmp_path, "ref-state"), profile).phase == "ready"
        checksums = _ledger_checksums(c)
    s.reap()
    mid, checksum = sorted(checksums.items())[len(checksums) // 2]
    nonce = checksum[16:48]
    monkeypatch.setattr(provision, "secrets", _forced(nonce))
    st = s.state_dir(tmp_path)
    with s.cluster(tmp_path / "x") as c:
        assert _init(c, st, profile).phase == "ready", nonce                 # (a)
        state, cap = _ready_capture(c, st, profile)                          # (b)
        assert state["nonce"] == nonce
        ledger = cap.normalised["rows:shared.schema_migrations"]
        row = next(json.loads(r) for r in ledger if json.loads(r)["migration_id"] == mid)
        assert row["checksum"] == checksum, row                                # (c)
        assert _ledger_checksums(c) == checksums                               # (d)
        database = json.dumps(cap.normalised["database"])                      # (e)
        assert "haloflow-synthetic:<NONCE>" in database and "<TARGETDB>" in database, database
        text = json.dumps(cap.normalised)
        assert text.count(nonce) == text.count(checksum) >= 1, (text.count(nonce),)
        grants = [json.loads(r) for r in cap.normalised["rows:shared.support_access_grants"]]
        assert [(g["starts_at"], g["created_at"], g["expires_at"]) for g in grants] == [
            ("<STARTS>", "<STARTS>", "<EXPIRES>")], grants                   # (f)
        logins = [json.loads(r) for r in cap.normalised["rows:shared.support_operator_logins"]]
        assert logins and all(x["added_at"] == "<STARTS>" for x in logins), logins
    s.reap()


@pytest.mark.postgres
@pytest.mark.parametrize("overlap", ["nonce", "schema", "login", "control"])
def test_v26g_p4_target_name_overlapping_intent_install_reaches_ready(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, overlap: str) -> None:
    provision = s.mod("provision")
    nonce = uuid.uuid4().hex
    target = _targets(nonce)[overlap]
    monkeypatch.setattr(provision, "secrets", _forced(nonce))
    st = s.state_dir(tmp_path)
    with s.cluster(tmp_path / "x") as c:
        with c.connect("postgres") as d:
            # the fresh baseline admits exactly postgres/template0/template1/target:
            # rename the fixture's fresh target rather than adding a second database
            d.execute(f'ALTER DATABASE "{s.TARGET_DB}" RENAME TO "{target}"')
        env = s.environ_for(c, st, HALOFLOW_SYNTHETIC_ADMIN_DSN=c.dsn(target))
        assert provision.init(env, attest_flag=True).phase == "ready", target  # (a)
        state, cap = _ready_capture(c, st, "default", target)                # (b)
        assert state["nonce"] == nonce and state["target"] == target
        ((name, *_middle, comment),) = cap.normalised["database"]            # (c)
        assert (name, comment) == ("<TARGETDB>", "haloflow-synthetic:<NONCE>"), (name, comment)
        with c.connect(target) as d:                                         # (d) by SQL
            raw = d.execute("SELECT current_database(), pg_catalog.shobj_description("
                            "(SELECT oid FROM pg_catalog.pg_database"
                            " WHERE datname = current_database()), 'pg_database')").fetchone()
        assert raw == (target, f"haloflow-synthetic:{nonce}"), raw
    s.reap()
