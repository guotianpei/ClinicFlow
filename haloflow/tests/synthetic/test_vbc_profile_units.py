"""vbc G-WIRE/G-OPS CP-H units (no database): the `voice-vbc` install profile (P1, P6, P7, P9),
the voice pins, and the `vbc_ops health` exit contract (CP-H allocation). SYNTHETIC ONLY.

Governing: plan claude_vbc-gwire-gops-plan-v1r3-2026-12-24.md sections 3.1, 3.3, 6 and 7 (H6, H8,
H9, O5-lite), Codex ALIGN 2dab45a3 item 3 (the health subcommand and its tests are CP-H; the socket
subcommands and ControlHost are CP-O). Production modules are imported inside each row, so an
absent module or name fails that row and never the collection.

Expected red outcome against the CP-H skeleton (`VOICE_VBC` and `has_voice` exist; voice-vbc is
not yet in PROFILES; `VBC_RUNTIME_MUTABLE_TABLES` is empty; no installed_profile_voice_vbc module;
vbc_ops.health raises NotImplementedError):
- u_profile_voice_vbc_registered, u_has_voice, u_registry_catalog, u_inventory, u_seal_scope,
  u_installed_profile_module, u_check_request: SEMANTIC or ABSENT_MODULE as recorded per row.
- u_voice_pins_unchanged: CONTROL, passes at red and must keep passing (values measured at
  baseline 90edbf3 and at the red head; identical).
- u_health_exit_*: SKELETON (NotImplementedError).
- u_health_config_refused_before_connect: SKELETON (NotImplementedError instead of exit 2).
"""

from __future__ import annotations

import hashlib
import importlib
import io
import json
from contextlib import redirect_stdout
from types import ModuleType
from typing import Any, Final

import pytest

VOICE_VBC: Final = "voice-vbc"
HEALTH_KEY: Final = "m05.voice.vbc.health"
VBC_TABLES: Final = frozenset({"{tenant}.m05_vbc_calls", "{tenant}.m05_vbc_tool_calls",
                               "{tenant}.m05_vbc_offer_choices",
                               "{tenant}.m05_vbc_reconciliations"})
# Measured at baseline 90edbf3 and at the CP-H red head with /tmp/cf-tools/gw/pins.py
# (sha256 of the JSON list): identical, so voice is untouched.
VOICE_PIN: Final = {
    "target": 238, "migrations": 220,
    "migration_digest": "d2fdbad6909984437d324b0dc5e3ad7c24568c98f38897fabbc731b560bf4bc7",
    "inventory": 130,
    "inventory_digest": "2f181f99f56e1028e2292b46e782d6edff59bc27bc0bcff494f5bc553c4ee3ce",
    "catalog": 121,
    "catalog_digest": "3b72ab57cd7b91b017b2079845aea60a1a3366ae2e06a6d843d32478f7544e38",
}


def _m(name: str) -> ModuleType:
    return importlib.import_module(f"haloflow.synthetic.{name}")


def _ops() -> ModuleType:
    return importlib.import_module("haloflow.m05.vbc_ops")


def _digest(x: Any) -> str:
    return hashlib.sha256(json.dumps(x).encode()).hexdigest()


# ------------------------------------------------------------------------- P1 profile

def test_vbc_u_profile_voice_vbc_registered() -> None:
    """P1: voice-vbc is a profile with target 254 and the voice schedulers; it composes the
    eligibility package. Every earlier profile keeps its target."""
    p = _m("profiles")
    assert p.VOICE_VBC == VOICE_VBC
    assert p.PROFILES == ("default", "eligibility", "fax", "voice", VOICE_VBC)
    assert p.TARGETS == {"default": 97, "eligibility": 135, "fax": 153, "voice": 238,
                         VOICE_VBC: 254}
    assert p.valid(VOICE_VBC) == VOICE_VBC
    assert p.has_eligibility(VOICE_VBC) is True
    assert p.schedulers(VOICE_VBC) == p.schedulers("voice")


@pytest.mark.parametrize(("profile", "want"), [
    ("voice", True), (VOICE_VBC, True), ("default", False), ("eligibility", False),
    ("fax", False), ("VOICE", False), ("voice-vbc ", False), (None, False), (1, False)])
def test_vbc_u_has_voice(profile: Any, want: bool) -> None:
    """P1: `has_voice` is true for voice and voice-vbc only and never raises."""
    assert _m("profiles").has_voice(profile) is want


def test_vbc_u_registry_and_catalog_composition() -> None:
    """P1: registry(voice-vbc) is the P1a vbc registry (VB1 + t239..t252) plus t253 and t254,
    target 254; catalog(voice-vbc) adds the health key (READ, its own capability) to the voice
    keys. CP-R adds the 11 runtime keys and their activation protection under its own freeze."""
    p = _m("profiles")
    reg = p.registry(VOICE_VBC)
    p1a = p.registry("voice", include_vbc=True)
    assert reg.target_version == 254
    assert tuple(reg.migration_ids) == (*p1a.migration_ids, "t253_m05_vbc_ending_since",
                                        "t254_m05_vbc_health")
    cat = p.catalog(VOICE_VBC).catalog
    voice = p.catalog("voice").catalog
    assert set(voice.keys()) < set(cat.keys())
    assert HEALTH_KEY in set(cat.keys()) - set(voice.keys())
    st = cat.resolve(HEALTH_KEY)
    assert (st.mode.name, st.required_capability) == ("READ", HEALTH_KEY)


def test_vbc_u_voice_pins_unchanged() -> None:
    """CONTROL (P1, P7, section 3.1 'existing profiles are pinned unchanged'): voice keeps target
    238, its migration list, its owned-table inventory and its catalogue keys exactly."""
    p = _m("profiles")
    reg = p.registry("voice")
    ids = list(reg.migration_ids)
    inv = sorted(_m("provision").inventory("voice"))
    cat = sorted(p.catalog("voice").catalog.keys())
    got = {"target": reg.target_version, "migrations": len(ids),
           "migration_digest": _digest(ids), "inventory": len(inv),
           "inventory_digest": _digest(inv), "catalog": len(cat), "catalog_digest": _digest(cat)}
    assert got == VOICE_PIN


def test_vbc_u_inventory_voice_vbc() -> None:
    """P7: the voice-vbc inventory is the voice inventory plus exactly the four vbc tables."""
    prov = _m("provision")
    assert prov.inventory(VOICE_VBC) == prov.inventory("voice") | VBC_TABLES


def test_vbc_u_seal_scope_vbc_rows_mutable_definitions_sealed() -> None:
    """P9: the four vbc tables are runtime-mutable (row contents only); sealed_view drops their
    `rows:` keys and keeps every catalogue entry naming them (definitions, triggers)."""
    sc = _m("seal_scope")
    assert frozenset(sc.VBC_RUNTIME_MUTABLE_TABLES) == VBC_TABLES
    for t in VBC_TABLES:
        rel = t.removeprefix("{tenant}.")
        assert sc.is_runtime_mutable(f"<SCHEMA>.{rel}") is True
        assert sc.is_runtime_mutable(f"tenant_x.{rel}", "tenant_x") is True
    assert sc.is_runtime_mutable("<SCHEMA>.m05_vb_clinic_bindings") is False
    assert sc.is_runtime_mutable("<SCHEMA>.m05_activation_records") is False
    view = {"rows:<SCHEMA>.m05_vbc_calls": [1], "triggers": ["m05_vbc_calls_ending_since"],
            "relations:<SCHEMA>.m05_vbc_calls": ["def"], "rows:<SCHEMA>.m05_vb_lines": [2]}
    assert sc.sealed_view(view) == {k: v for k, v in view.items()
                                    if k != "rows:<SCHEMA>.m05_vbc_calls"}


def test_vbc_u_installed_profile_module() -> None:
    """P6: voice-vbc has its own installed-state profile module (generated by measurement)."""
    prov = _m("provision")
    mod = prov.profile_module(VOICE_VBC)
    assert mod.__name__ == "haloflow.synthetic.installed_profile_voice_vbc"
    voice = _m("installed_profile_voice")
    assert isinstance(mod.PROFILE_ID, str) and len(mod.PROFILE_ID) == 64
    assert mod.PROFILE_ID != voice.PROFILE_ID
    assert mod.SEALED_READY_DIGEST != voice.SEALED_READY_DIGEST
    for name in ("POINTS", "LABELS", "REPLACED", "COMPLETION", "SEALED_READY_DIGEST"):
        assert hasattr(mod, name), name


@pytest.mark.parametrize(("installed", "requested"), [
    ("voice", VOICE_VBC), (VOICE_VBC, "voice"), (VOICE_VBC, "eligibility"),
    (VOICE_VBC, "default")])
def test_vbc_u_check_request_mismatch(installed: str, requested: str) -> None:
    """H6 / P11: a voice install requested as voice-vbc, and the reverse, are PROFILE_MISMATCH
    (`serve` requests the default profile, so it is refused on a voice-vbc install)."""
    p = _m("profiles")
    errors = _m("errors")
    with pytest.raises(errors.SyntheticRefused) as e:
        p.check_request(installed, requested)
    assert e.value.code == "PROFILE_MISMATCH"
    p.check_request(VOICE_VBC, VOICE_VBC)                  # the matching request passes


# ------------------------------------------------------------------------- vbc_ops health

CLEAN: Final = {"ending_aged": 0, "ending_since_unknown": 0, "recovery_pending_aged": 0,
                "threshold_s": 600, "as_of": "2026-12-24T12:00:00Z"}


def test_vbc_u_health_exit_clean_is_0() -> None:
    ops = _ops()
    assert (ops.EXIT_CLEAN, ops.EXIT_ADVISED, ops.EXIT_REFUSED) == (0, 3, 2)
    assert ops.health_exit(dict(CLEAN)) == 0


@pytest.mark.parametrize("count", ["ending_aged", "ending_since_unknown",
                                   "recovery_pending_aged"])
def test_vbc_u_health_exit_each_count_is_3(count: str) -> None:
    """O-R1/O-R2: any one non-zero count, including ending_since_unknown, is STOP ADVISED."""
    assert _ops().health_exit({**CLEAN, count: 1}) == 3


@pytest.mark.parametrize("bad", [
    {k: v for k, v in CLEAN.items() if k != "ending_aged"},          # a key missing
    {**CLEAN, "extra": 0},                                            # an extra key
    {**CLEAN, "ending_aged": True},                                   # bool is not a count
    {**CLEAN, "recovery_pending_aged": -1},                           # negative
    {**CLEAN, "threshold_s": 599},                                    # not the contract value
    [CLEAN],                                                          # not an object
], ids=["missing", "extra", "bool", "negative", "threshold", "not-object"])
def test_vbc_u_health_exit_malformed_value_refused(bad: Any) -> None:
    """A malformed gateway value is never read as clean: ValueError (main maps it to exit 2)."""
    with pytest.raises(ValueError):
        _ops().health_exit(bad)


@pytest.mark.parametrize("missing", ["HALOFLOW_SYNTHETIC_ADMIN_DSN", "HALOFLOW_SYNTHETIC_STATE",
                                     "VBC_VAPI_ORG_ID"])
def test_vbc_u_health_config_refused_before_connect(missing: str,
                                                     monkeypatch: pytest.MonkeyPatch) -> None:
    """`vbc_ops health` with a missing variable prints ONE JSON line {"error": ...} and exits 2
    before any connection attempt (psycopg connect recorded; zero calls). The positive control
    for the recorder is the H9 PostgreSQL row, which reaches the database."""
    import psycopg

    calls: list[Any] = []

    def record(*a: Any, **k: Any) -> Any:
        calls.append((a, k))
        raise AssertionError("connect attempted")

    monkeypatch.setattr(psycopg, "connect", record)
    monkeypatch.setattr(psycopg.Connection, "connect", classmethod(record))
    env = {"HALOFLOW_SYNTHETIC_ADMIN_DSN": "postgresql://postgres@127.0.0.1:1/postgres",
           "HALOFLOW_SYNTHETIC_STATE": "/nonexistent-vbc-state",
           "HALOFLOW_SYNTHETIC_DISPOSABLE": "1",
           "VBC_VAPI_ORG_ID": "00000000-0000-4000-8000-00000000a001"}
    env.pop(missing)
    buf = io.StringIO()
    with redirect_stdout(buf):
        code = _ops().main(["health"], environ=env)
    lines = buf.getvalue().splitlines()
    assert code == 2, (code, lines)
    assert len(lines) == 1, lines
    out = json.loads(lines[0])
    assert set(out) == {"error", "detail"} and out["error"] == "CONFIG_INVALID", out
    assert calls == []
