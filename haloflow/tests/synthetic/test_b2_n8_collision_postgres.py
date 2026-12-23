"""VBC P1a amendment V25a: the B2 profile normalises ONLY intent-derived identities.

Governing contract: `haloflow.synthetic.view` (B2 S1/S2) - `profile_digest` is the sha256 of
the view "with ONLY intent-derived identities normalised (nonce, schema key, tenant id, n8
login names, ...)", so it is comparable across installs and equal to the pinned
installed-state profile for EVERY legitimate install.

Defect (diagnosed from CI run 51174207528 attempt 1, test_el5_p11h_wrong_kind; evidence in the
Work Session V25a packet): the 8-hex nonce prefix `n8` was replaced as a bare substring
anywhere in the view. A nonce whose n8 occurs inside deterministic, non-intent text (there:
`56e7c2bf` inside the checksum of migration t063_m05_directory_v2 in shared.schema_migrations)
rewrote that text, so a legitimate install was refused STATE_DIVERGED:profile.

Rows
- V25a-U1  unit (no database): the normaliser leaves a value in which n8 is part of a longer
           alphanumeric token (a 64-hex checksum, at its start, middle and end) unchanged, and
           still normalises n8 where it is a whole token (the intent forms: login role names,
           tenant id, ticket reference, support actor).
- V25a-P1  PostgreSQL, profiles `default` and `eligibility`: a reference install gives the
           deterministic migration-ledger checksums; a second install on a fresh cluster whose
           nonce is FORCED so that n8 equals an 8-hex window inside one of those checksums
           (a) reaches `ready` (every phase reconciled against the pin), then, read
           independently after the run, (b) its capture's profile_digest equals the pinned
           `ready` point and (c) the normalised ledger row still carries the raw checksum.
           A control install with a non-colliding nonce passes the same steps.
"""
from __future__ import annotations

import json
import secrets as _secrets
import types
import uuid
from pathlib import Path
from typing import Any

import b2_support as s
import pytest

pytestmark = pytest.mark.postgres

CHECKSUM = "2b42e73b8ed4a23c698a59d0b67b7de16bccb156e7c2bf81c4b3c461f60c571c"


def _state(nonce: str) -> dict[str, Any]:
    n8, n16 = nonce[:8], nonce[:16]
    return {"nonce": nonce, "schema_key": f"tenant_{n16}", "tenant_id": f"clinic-syn-{n8}",
            "ticket_reference": f"SYN-{n8}", "target": "haloflow_test_syn_target",
            "support": {"decision_ref": "d" * 64, "starts_at": "2026-12-23T00:00:00+00:00",
                        "expires_at": "2026-12-24T00:00:00+00:00",
                        "actor_id": f"syn-support-{n8}"}}


@pytest.mark.parametrize("at", [0, 28, 56])
def test_v25a_u1_n8_inside_a_token_is_not_normalised(at: int) -> None:
    view = s.mod("view")
    n8 = CHECKSUM[at:at + 8]
    nonce = n8 + "0f1e2d3c4b5a69788796a5b4"
    subs = view._substitutions(_state(nonce), {})
    row = json.dumps({"checksum": CHECKSUM, "migration_id": "t063_m05_directory_v2"})
    assert view._norm(row, subs) == row                       # deterministic text untouched
    for intent, expected in [(f"haloflow_syn_{n8}_staff", "haloflow_syn_<N8>_staff"),
                             (f"clinic-syn-{n8}", "<TENANT>"), (f"SYN-{n8}", "<TICKET>"),
                             (f"syn-support-{n8}", "<SUPPORT_ACTOR>"),
                             (f'"{n8}"', '"<N8>"')]:
        assert view._norm(intent, subs) == expected, (intent, view._norm(intent, subs))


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


@pytest.mark.parametrize("case", ["collision", "control"])
@pytest.mark.parametrize("profile", ["default", "eligibility"])
def test_v25a_p1_n8_collision_install_reaches_ready(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                    profile: str, case: str) -> None:
    provision = s.mod("provision")
    view = s.mod("view")
    with s.cluster(tmp_path / "ref") as c:                     # reference install (random nonce)
        assert _init(c, s.state_dir(tmp_path, "ref-state"), profile).phase == "ready"
        checksums = _ledger_checksums(c)
    s.reap()
    mid, checksum = sorted(checksums.items())[len(checksums) // 2]
    window = checksum[24:32]
    if case == "collision":
        nonce = window + uuid.uuid4().hex[:24]
    else:
        nonce = uuid.uuid4().hex
        while any(nonce[:8] in v for v in checksums.values()):
            nonce = uuid.uuid4().hex
    monkeypatch.setattr(provision, "secrets", _forced(nonce))
    st = s.state_dir(tmp_path)
    with s.cluster(tmp_path / "x") as c:
        assert _init(c, st, profile).phase == "ready", (case, nonce)          # (a)
        state = s.read_state(st)
        assert state["nonce"] == nonce
        with c.connect() as d, provision.active_profile(profile):
            cap = view.capture(d, state)
            assert cap.profile_digest == provision.POINTS[provision.COMPLETION["ready"]]  # (b)
        ledger = cap.normalised[next(k for k in cap.normalised
                                     if k == "rows:shared.schema_migrations")]
        row = next(json.loads(r) for r in ledger if json.loads(r)["migration_id"] == mid)
        assert row["checksum"] == checksum, (case, row)                        # (c)
        assert _ledger_checksums(c) == checksums
    s.reap()
