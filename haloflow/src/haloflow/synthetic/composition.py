"""The synthetic composition root (Option B increment B1): SYNTHETIC / TEST ONLY.

This is the ONE place outside `haloflow/composition.py` that may compose a statement
catalogue or a tenant migration registry. The allowance in
`tests/m01/test_repository_controls.py` (B1-R1..R3) is bounded to exactly this file:
- `build_statement_catalog` may be called only inside `build_synthetic_catalog`;
- `build_tenant_migration_registry` may be called only inside `build_synthetic_registry`;
- both are imported unaliased, at module level.
Production never imports this module (B1-C1/C1r), and `allow_test_units` is never passed
(R-E12).

What it composes is the S-I TEST assembly (registry target 94) that the test suite
previously assembled in `tests/m05/si_support.py`, plus (Option B B5) exactly the three
synthetic display/scenario units t095..t097 and their three statement keys
(`synthetic.display_units`, `synthetic.display_statements`): target 97. Everything except the
B5 delta is pinned against the frozen pre-move manifest
`tests/synthetic/b1_premove_manifest.json`, generated at bc28c90 (B1-E1..E3); the delta is
pinned by B5-E1/E2. Every other unit, profile, amendment and statement part is an existing,
reviewed `src` constant.

The TEST profile SQL below is a FIXTURE for synthetic installs only. It activates the test
families and event types and maps the synthetic workloads; every intake-map row is
`active_in_production = false`.
"""

from __future__ import annotations

from types import MappingProxyType
from typing import Any, Final, cast

from haloflow.composition import (
    APPROVED_ACL_AMENDMENTS,
    APPROVED_EXECUTION_ROLES,
    APPROVED_INSTALLED_STATE_PROFILES,
    APPROVED_MODULE_STATEMENTS,
    APPROVED_TENANT_MIGRATIONS,
)
from haloflow.m01.provisioning.units import UnitDefinitions, build_tenant_migration_registry
from haloflow.m01.statements import StatementDefinitions, build_statement_catalog
from haloflow.m05.activation_units import SC_INSTALLED_STATE_PROFILES, SC_TENANT_MIGRATIONS
from haloflow.m05.due_statements import SB_PROTECTED, SB_STATEMENTS
from haloflow.m05.due_units import SB_INSTALLED_STATE_PROFILES, SB_TENANT_MIGRATIONS
from haloflow.m05.eligibility_case_units import (
    EL3A_INSTALLED_STATE_PROFILES,
    EL3A_TENANT_MIGRATIONS,
)
from haloflow.m05.eligibility_staff_units import (
    EL3B_ACL_AMENDMENTS,
    EL3B_INSTALLED_STATE_PROFILES,
    EL3B_TENANT_MIGRATIONS,
)
from haloflow.m05.eligibility_statements import (
    EL1_REBOUND,
    EL1_STATEMENTS,
    EL2_STATEMENTS,
    EL3A_STATEMENTS,
    EL3B_STATEMENTS,
)
from haloflow.m05.eligibility_units import (
    EL1_ACL_AMENDMENTS,
    EL1_INSTALLED_STATE_PROFILES,
    EL1_TENANT_MIGRATIONS,
)
from haloflow.m05.eligibility_worker_units import (
    EL2_INSTALLED_STATE_PROFILES,
    EL2_TENANT_MIGRATIONS,
)
from haloflow.m05.intake_statements import (
    DIRECTORY_KEY,
    INBOUND_KEY,
    SA_PROTECTED,
    SA_STATEMENTS,
)
from haloflow.m05.intake_units import SA_INSTALLED_STATE_PROFILES, SA_TENANT_MIGRATIONS
from haloflow.m05.outbound_statements import (
    CLAIM_KEY,
    PREPARE_KEY,
    READ_KEY,
    SH_INBOUND_STATEMENTS,
    SH_PROTECTED,
    SH_STATEMENTS,
)
from haloflow.m05.outbound_units import (
    SH_ACL_AMENDMENTS,
    SH_INSTALLED_STATE_PROFILES,
    SH_TENANT_MIGRATIONS,
)
from haloflow.m05.reminder_scheduler_statements import SH3_PROTECTED, SH3_STATEMENTS
from haloflow.m05.reminder_scheduler_units import (
    SH3_INSTALLED_STATE_PROFILES,
    SH3_TENANT_MIGRATIONS,
)
from haloflow.m05.reminder_statements import (
    SH2_DIRECTORY_STATEMENTS,
    SH2_PROTECTED,
    SH2_STATEMENTS,
)
from haloflow.m05.reminder_units import (
    SH2_ACL_AMENDMENTS,
    SH2_INSTALLED_STATE_PROFILES,
    SH2_TENANT_MIGRATIONS,
)
from haloflow.m05.statements import M05_PROTECTED
from haloflow.m05.writeback_statements import SI_PROTECTED, SI_REBOUND, SI_STATEMENTS
from haloflow.m05.writeback_units import (
    SI_ACL_AMENDMENTS,
    SI_INSTALLED_STATE_PROFILES,
    SI_TENANT_MIGRATIONS,
)
from haloflow.synthetic.display_statements import B5_STATEMENTS
from haloflow.synthetic.display_units import B5_INSTALLED_STATE_PROFILES, B5_TENANT_MIGRATIONS

SYNTHETIC_TARGET: Final = 97
S_I_TARGET: Final = 94          # the S-I TEST assembly alone (include_b5=False)

# --- synthetic contract and workload identities (FIXTURE values, unchanged) --------------

FAMILY: Final = "m05_intake"
T_DISPATCHED: Final = "m05_reminder_dispatched"
T_REPLY: Final = "m05_reminder_reply_received"
T_NO_REPLY: Final = "m05_reminder_no_reply"
T_CHECK: Final = "m05_writeback_check_raised"
ITEM_KIND_CHECK: Final = "ehr_confirmation_check"
CHECK_REASONS: Final = ("status_changed", "declined_or_unknown", "ehr_unreachable",
                        "could_not_verify", "no_baseline")
W_DIRECTORY: Final = "00000000-0000-4000-8000-00000005a001"
W_DISPATCH: Final = "00000000-0000-4000-8000-00000005a002"
W_INGRESS: Final = "00000000-0000-4000-8000-00000005a003"
W_TIMER: Final = "00000000-0000-4000-8000-00000005a004"

# Eligibility E3a (synthetic; with `include_el3a`): activates the evidence event type and maps
# its opening observations (discriminator `open_kind`) to the three eligibility item kinds,
# produced by the timer workload. A TEST profile, as the S-I one.
EL3A_EVENT_TYPE: Final = "m05_eligibility_case_event"
EL3A_KINDS: Final = ("eligibility_inactive", "eligibility_inconclusive", "eligibility_manual")
EL3A_TEST_PROFILE_SQL: Final = f"""
UPDATE {{schema}}.event_types SET is_active = true WHERE event_type = '{EL3A_EVENT_TYPE}';
INSERT INTO {{schema}}.m05_intake_map (source_event_type, source_contract_version,
    discriminator_path, discriminator_value, item_kind, producer_workload_id,
    active_in_production) VALUES
""" + ",\n".join(
    f"    ('{EL3A_EVENT_TYPE}', 1, 'open_kind', '{kind}', '{kind}', '{W_TIMER}', false)"
    for kind in EL3A_KINDS) + ";\n"

SA_TEST_PROFILE_SQL: Final = f"""
UPDATE {{schema}}.ref_action_families SET is_active = true WHERE action_family = '{FAMILY}';
UPDATE {{schema}}.event_types SET is_active = true
 WHERE event_type IN ('{T_DISPATCHED}', '{T_REPLY}', '{T_NO_REPLY}');
INSERT INTO {{schema}}.m05_intake_workloads (workload_role, workload_id) VALUES
    ('directory', '{W_DIRECTORY}'), ('dispatch', '{W_DISPATCH}'),
    ('ingress', '{W_INGRESS}'), ('timer', '{W_TIMER}');
INSERT INTO {{schema}}.m05_intake_map (source_event_type, source_contract_version,
    discriminator_path, discriminator_value, item_kind, producer_workload_id,
    active_in_production) VALUES
    ('{T_REPLY}', 1, 'triage_kind', 'reschedule_request', 'reschedule_request',
     '{W_INGRESS}', false),
    ('{T_REPLY}', 1, 'triage_kind', 'cancel_request', 'cancel_request', '{W_INGRESS}', false),
    ('{T_REPLY}', 1, 'triage_kind', 'unclear_reply', 'unclear_reply', '{W_INGRESS}', false),
    ('{T_NO_REPLY}', 1, 'triage_kind', 'no_reply', 'no_reply', '{W_TIMER}', false);
"""

SI_TEST_PROFILE_SQL: Final = f"""
UPDATE {{schema}}.event_types SET is_active = true WHERE event_type = '{T_CHECK}';
INSERT INTO {{schema}}.m05_intake_map (source_event_type, source_contract_version,
    discriminator_path, discriminator_value, item_kind, producer_workload_id,
    active_in_production) VALUES
""" + ",\n".join(
    f"    ('{T_CHECK}', 1, 'reason', '{reason}', '{ITEM_KIND_CHECK}', '{W_DISPATCH}', false)"
    for reason in CHECK_REASONS) + ";\n"

# F-R1 (Option B B3a; Codex `codex_b3a-fr1-review.md`, relay 20261115T023713Z): the staff
# resolution activation. t013 installs the m05_followup family, the
# m05_followup_resolution_asserted event type and the m02 resolver m05_followup_item_v1
# INACTIVE; without this the synthetic install refuses every staff resolve
# (CONTRACT_UNSUPPORTED). The same statements as the accepted test fixture
# `tests/m05/m05_support.B4_RESOLUTION_PROFILE_SQL` (FR-E1 pins the equality). Executed in
# the installer's `profile` phase transaction.
RESOLUTION_PROFILE_SQL: Final = """
UPDATE {schema}.ref_action_families SET is_active = true WHERE action_family = 'm05_followup';
UPDATE {schema}.event_types SET is_active = true
 WHERE event_type = 'm05_followup_resolution_asserted';
UPDATE {schema}.m02_link_resolvers SET is_active = true
 WHERE resolver_id = 'm05_followup_item_v1';
"""

# The H2 keys that S-H2 closed and S-I re-bound (formerly tests/m05/sh2_support.CLOSED_KEYS).
_CLOSED_KEYS: Final = frozenset({PREPARE_KEY, CLAIM_KEY, READ_KEY})


def _protected() -> frozenset[str]:
    """The activation-protected set: the H2 set (closed keys removed), plus H3, plus S-I."""

    h1 = frozenset(M05_PROTECTED | SA_PROTECTED | SB_PROTECTED) | SH_PROTECTED
    h2 = frozenset(h1 | SH2_PROTECTED) - _CLOSED_KEYS
    return h2 | frozenset(SH3_PROTECTED) | frozenset(SI_PROTECTED)


def _parts() -> tuple[Any, ...]:
    """The statement parts, in the order the test-side assembly composed them."""

    sa_without_inbound = {k: v for k, v in SA_STATEMENTS.items() if k != INBOUND_KEY}
    sa_part = MappingProxyType({k: v for k, v in sa_without_inbound.items()
                                if k != DIRECTORY_KEY})
    sh_part = MappingProxyType({k: v for k, v in SH_STATEMENTS.items()
                                if k not in _CLOSED_KEYS})
    rebound = frozenset(SI_REBOUND)
    parts = (*APPROVED_MODULE_STATEMENTS, sa_part, SB_STATEMENTS, sh_part,
             SH_INBOUND_STATEMENTS, SH2_STATEMENTS, SH2_DIRECTORY_STATEMENTS, SH3_STATEMENTS)
    return tuple(MappingProxyType({k: v for k, v in part.items() if k not in rebound})
                 for part in parts)


def build_synthetic_catalog(*, include_b5: bool = True, include_el1: bool = False,
                            include_el2: bool = False, include_el3a: bool = False,
                            include_el3b: bool = False, include_el4: bool = False,
                            include_el5: bool = False, include_fx1: bool = False,
                            include_fx2: bool = False, include_fx3: bool = False,
                            include_fx4: bool = False, include_fx5: bool = False,
                            include_d3a: bool = False, include_d3b: bool = False,
                            include_d3c: bool = False, include_d3c2: bool = False,
                            include_d3c3: bool = False, include_vb1: bool = False,
                            include_vbc: bool = False, include_vbc_ops: bool = False,
                            include_fb: bool = False) -> Any:
    """The synthetic statement catalogue: the S-I TEST catalogue plus (by default) the three
    B5 keys. `include_b5=False` is the S-I TEST catalogue alone, as the M05 S-I/S-J test
    harness uses it (`tests/m05/si_support.si_catalog`). Pinned by B1-E2 / B5-E2.
    `include_el1=True` (eligibility E1; default off, so every existing pin is unchanged)
    rebinds the directory key to `m05_directory_v4` and adds the eligibility tick key.
    `include_el2=True` (requires `include_el1`) adds the seven eligibility worker keys.
    `include_el3a=True` (requires `include_el2`) adds the case apply / create / view keys.
    `include_el3b=True` (requires `include_el3a`) re-binds the staff prepare / apply keys to
    the v4 gateways (no new key)."""

    if include_el2 and not include_el1:
        raise ValueError("eligibility E2 composes on E1")
    if include_el3a and not include_el2:
        raise ValueError("eligibility E3a composes on E2")
    if include_el3b and not include_el3a:
        raise ValueError("eligibility E3b composes on E3a")
    if include_el4 and not include_el3b:
        raise ValueError("eligibility E4 composes on E3b")
    if include_el5 and not include_el4:
        raise ValueError("eligibility E5 composes on E4")
    if include_fx1 and not include_el5:
        raise ValueError("fax FX1 composes on eligibility E5")
    if include_fx2 and not include_fx1:
        raise ValueError("fax FX2 composes on FX1")
    if include_fx3 and not include_fx2:
        raise ValueError("fax FX3 composes on FX2")
    if include_fx4 and not include_fx3:
        raise ValueError("fax FX4 composes on FX3")
    if include_fx5 and not include_fx4:
        raise ValueError("fax FX5 composes on FX4")
    if include_d3a and not include_el2:
        raise ValueError("appointment verification D3a composes on eligibility E2")
    if include_d3b and not include_d3a:
        raise ValueError("appointment verification D3b composes on D3a")
    if include_d3c and not (include_d3b and include_el5):
        raise ValueError("appointment verification D3c composes on D3b and eligibility E5")
    if include_d3c2 and not include_d3c:
        raise ValueError("appointment verification D3c-2 composes on D3c-1")
    if include_d3c3 and not include_d3c2:
        raise ValueError("appointment verification D3c-3 composes on D3c-2")
    if include_vb1 and not include_d3c3:  # HX1 adds no statement key; VB1 needs its units
        raise ValueError("voice booking VB1 composes on D3c-3 (and HX1 in the registry)")
    if include_vbc and not include_vb1:  # vbc adds no statement key (its gateways are direct)
        raise ValueError("connected booking vbc composes on voice booking VB1")
    if include_vbc_ops and not include_vbc:  # G-OPS CP-H: the health read key (t254)
        raise ValueError("vbc operations compose on connected booking vbc")
    if include_fb and not include_vbc_ops:  # B11 FB-A: the three feedback keys (t256, t258, t259)
        raise ValueError("feedback FB-A composes on vbc operations (the t254 chain)")
    # FX1/FX2 add no statement key: their gateways are reached by test rows and, from FX3, by
    # the fax services (FX3's five keys, below).
    extra: tuple[StatementDefinitions, ...] = (B5_STATEMENTS,) if include_b5 else ()
    rebound = SI_REBOUND
    if include_el1:
        rebound = MappingProxyType({k: v for k, v in SI_REBOUND.items() if k not in EL1_REBOUND})
        extra = (*extra, EL1_REBOUND, EL1_STATEMENTS)
    if include_el2:
        extra = (*extra, EL2_STATEMENTS)
    if include_el3a:
        extra = (*extra, EL3A_STATEMENTS)
    if include_el3b:
        # the S-I bindings of the staff prepare / apply keys give way to v4 (as E1's directory)
        rebound = MappingProxyType({k: v for k, v in rebound.items()
                                    if k not in EL3B_STATEMENTS})
        extra = (*extra, EL3B_STATEMENTS)
    if include_el4:                       # E4 / OD-EL12: the t127 contact-history read
        from haloflow.synthetic.el4_statements import EL4_STATEMENTS

        extra = (*extra, EL4_STATEMENTS)
    if include_el5:                       # E5 / EL-12: the simulated chart documentation keys
        from haloflow.m05.eligibility_statements import EL5_STATEMENTS

        extra = (*extra, EL5_STATEMENTS)
    if include_fx3:                       # FX-IN FX3a: receive / lines / read / open / act
        from haloflow.m05.fax_statements import (
            FX3_STATEMENTS,
            FX4_REBOUND,
            FX4_STATEMENTS,
            FX5_REBOUND,
        )

        if include_fx4:  # FX4: receive / read rebound to the v2 functions, plus the queue read
            fx3 = MappingProxyType({**FX3_STATEMENTS, **FX4_REBOUND})
            fx4 = FX4_STATEMENTS
            if include_fx5:  # FX5 (OD-FX11): read / open / act / queues need 'act'
                fx3 = MappingProxyType({**fx3, **{k: v for k, v in FX5_REBOUND.items()
                                                  if k in fx3}})
                fx4 = MappingProxyType({**FX4_STATEMENTS, **{k: v for k, v in FX5_REBOUND.items()
                                                             if k in FX4_STATEMENTS}})
            extra = (*extra, fx3, fx4)
        else:
            extra = (*extra, FX3_STATEMENTS)
    if include_d3a:                       # D3a: appointment verification (synthetic only)
        from haloflow.m05.av_statements import D3A_STATEMENTS

        extra = (*extra, D3A_STATEMENTS)
    if include_d3b:                       # D3b: recovery transitions (synthetic only)
        from haloflow.m05.av_statements import D3B_STATEMENTS

        extra = (*extra, D3B_STATEMENTS)
    if include_d3c:                       # D3c-1: staff resolution (synthetic only)
        from haloflow.m05.av_statements import D3C_REBOUND, D3C_STATEMENTS

        # OD-D3C1-4: the staff action keys re-bind to the D3c-aware v5 gateways (as E3b
        # re-bound them to v4); the E3b bindings give way
        extra = (*(e for e in extra if e is not EL3B_STATEMENTS), D3C_REBOUND, D3C_STATEMENTS)
    if include_d3c2:                      # D3c-2: extraction contracts (synthetic only)
        from haloflow.m05.av_statements import D3C2_STATEMENTS

        extra = (*extra, D3C2_STATEMENTS)
    if include_d3c3:                      # D3c-3: simulated EMR import (synthetic only)
        from haloflow.m05.av_statements import D3C3_STATEMENTS

        extra = (*extra, D3C3_STATEMENTS)
    if include_vb1:                       # VB1: voice booking (synthetic only)
        from haloflow.m05.vb_statements import VB1_STATEMENTS

        extra = (*extra, VB1_STATEMENTS)
    protected = _protected()
    if include_vbc_ops:                   # G-OPS CP-H: the vbc health read (READ, unprotected)
        from haloflow.m05.vbc_statements import (
            VBC_HEALTH_STATEMENTS,
            VBC_RUNTIME_PROTECTED,
            VBC_RUNTIME_STATEMENTS,
        )

        # G-WIRE CP-R (plan v1r3 4): the 11 runtime keys, WRITE, activation-protected
        extra = (*extra, VBC_RUNTIME_STATEMENTS, VBC_HEALTH_STATEMENTS)
        protected = protected | VBC_RUNTIME_PROTECTED
    if include_fb:                        # B11 FB-A: view v2 read, receipt, submit (unprotected)
        from haloflow.m05.fb_statements import FB_STATEMENTS

        extra = (*extra, FB_STATEMENTS)
    return build_statement_catalog(*_parts(), rebound, SI_STATEMENTS, *extra,
                                   activation_protected=protected)


def build_synthetic_registry(*, include_b5: bool = True, include_el1: bool = False,
                             include_el2: bool = False, include_el3a: bool = False,
                             include_el3b: bool = False, include_el4: bool = False,
                             include_el5: bool = False, include_fx1: bool = False,
                             include_fx2: bool = False, include_fx4: bool = False,
                             include_fx5: bool = False, include_d3a: bool = False,
                             include_d3b: bool = False,
                             include_d3b2: bool | None = None,
                             include_d3b3: bool | None = None,
                             include_d3c: bool = False, include_d3c2: bool = False,
                             include_d3c3: bool = False, include_hx1: bool = False,
                             include_vb1: bool = False, include_vbc: bool = False,
                             include_vbc_ops: bool = False, include_fb: bool = False) -> Any:
    """The synthetic per-tenant migration registry: the S-I TEST units plus (by default) the
    B5 units, target 97 (synthetic only). `include_b5=False` is the S-I TEST registry alone,
    target 94, as the M05 S-I/S-J test harness uses it (`tests/m05/si_support.si_registry`).
    Pinned by B1-E1 (all but the B5 delta) and B5-E1 (the delta)."""

    if include_el1 and not include_b5:
        raise ValueError("eligibility E1 composes on the synthetic (B5) registry")
    if include_el2 and not include_el1:
        raise ValueError("eligibility E2 composes on E1")
    if include_el3a and not include_el2:
        raise ValueError("eligibility E3a composes on E2")
    if include_el3b and not include_el3a:
        raise ValueError("eligibility E3b composes on E3a")
    if include_el4 and not include_el3b:
        raise ValueError("eligibility E4 composes on E3b")
    if include_el5 and not include_el4:
        raise ValueError("eligibility E5 composes on E4")
    if include_fx1 and not include_el5:
        raise ValueError("fax FX1 composes on eligibility E5")
    if include_fx2 and not include_fx1:
        raise ValueError("fax FX2 composes on FX1")
    if include_fx4 and not include_fx2:
        raise ValueError("fax FX4 composes on FX2")
    if include_fx5 and not include_fx4:
        raise ValueError("fax FX5 composes on FX4")
    if include_d3a and not include_el2:
        raise ValueError("appointment verification D3a composes on eligibility E2")
    if include_d3b and not include_d3a:
        raise ValueError("appointment verification D3b composes on D3a")
    if include_d3c and not (include_d3b and include_el5 and include_d3b2 is not False
                            and include_d3b3 is not False):
        raise ValueError("appointment verification D3c composes on D3b slice 3 and E5")
    if include_d3c2 and not include_d3c:
        raise ValueError("appointment verification D3c-2 composes on D3c-1")
    if include_d3c3 and not include_d3c2:
        raise ValueError("appointment verification D3c-3 composes on D3c-2")
    if include_hx1 and not include_d3c3:
        raise ValueError("HX1 helper EXECUTE closure composes on D3c-3")
    if include_vb1 and not include_hx1:
        raise ValueError("voice booking VB1 composes on HX1")
    if include_vbc and not include_vb1:
        raise ValueError("connected booking vbc composes on voice booking VB1")
    if include_vbc_ops and not include_vbc:
        raise ValueError("vbc operations compose on connected booking vbc")
    if include_fb and not include_vbc_ops:
        raise ValueError("feedback FB-A composes on vbc operations (the t254 chain)")
    from haloflow.m05.eligibility_doc_units import (
        EL5_INSTALLED_STATE_PROFILES,
        EL5_TENANT_MIGRATIONS,
    )
    from haloflow.synthetic.el4_units import EL4_INSTALLED_STATE_PROFILES, EL4_TENANT_MIGRATIONS

    el4_units = (EL4_TENANT_MIGRATIONS,) if include_el4 else ()
    el4_profiles = dict(EL4_INSTALLED_STATE_PROFILES) if include_el4 else {}
    el5_units = (EL5_TENANT_MIGRATIONS,) if include_el5 else ()
    el5_profiles = dict(EL5_INSTALLED_STATE_PROFILES) if include_el5 else {}
    fx1_units: tuple[Any, ...] = ()
    fx1_profiles: dict[str, Any] = {}
    if include_fx1:  # FX-IN FX1: t136..t140 on the eligibility registry (target 140)
        from haloflow.m05.fax_units import FX1_INSTALLED_STATE_PROFILES, FX1_TENANT_MIGRATIONS

        fx1_units = (FX1_TENANT_MIGRATIONS,)
        fx1_profiles = dict(FX1_INSTALLED_STATE_PROFILES)
    if include_fx2:  # FX-IN FX2: t141..t144 (target 144)
        from haloflow.m05.fax_staff_units import (
            FX2_INSTALLED_STATE_PROFILES,
            FX2_TENANT_MIGRATIONS,
        )

        fx1_units = (*fx1_units, FX2_TENANT_MIGRATIONS)
        fx1_profiles.update(FX2_INSTALLED_STATE_PROFILES)
    if include_fx4:  # FX-IN FX4: t145..t149 (target 149; queue read + sender display)
        from haloflow.m05.fax_display_units import (
            FX4_INSTALLED_STATE_PROFILES,
            FX4_TENANT_MIGRATIONS,
        )

        fx1_units = (*fx1_units, FX4_TENANT_MIGRATIONS)
        fx1_profiles.update(FX4_INSTALLED_STATE_PROFILES)
    fx5_amendments: tuple[Any, ...] = ()
    if include_fx5:  # FX-IN FX5: t150..t153 (target 153; OD-FX11 actor-only fax access)
        from haloflow.m05.fax_access_units import (
            FX5_ACL_AMENDMENTS,
            FX5_INSTALLED_STATE_PROFILES,
            FX5_TENANT_MIGRATIONS,
        )

        fx1_units = (*fx1_units, FX5_TENANT_MIGRATIONS)
        fx1_profiles.update(FX5_INSTALLED_STATE_PROFILES)
        fx5_amendments = FX5_ACL_AMENDMENTS
    if include_d3a:  # D3a: t154..t173 (target 173 on E2; never collides with t118..t153)
        from haloflow.m05.av_units import D3A_INSTALLED_STATE_PROFILES, D3A_TENANT_MIGRATIONS

        fx1_units = (*fx1_units, D3A_TENANT_MIGRATIONS)
        fx1_profiles.update(D3A_INSTALLED_STATE_PROFILES)
    if include_d3b:  # D3b: t174..t180 (recovery columns + send binding, T13/T14/T17-T20,
        # authorize_send, the owner-only clock seam) and slice 2 t181..t184 (classified
        # recovery: settings/budget/staff work/blocks/issues, fail, claim_v2, resume)
        from haloflow.m05.av_classify_units import (
            D3B2_INSTALLED_STATE_PROFILES,
            D3B2_TENANT_MIGRATIONS,
        )
        from haloflow.m05.av_recovery_units import (
            D3B_INSTALLED_STATE_PROFILES,
            D3B_TENANT_MIGRATIONS,
        )

        # include_d3b2=False is the slice-1 baseline (target t180, as merged in #125), the
        # starting point of the slice-2 upgrade rows; by default slice 2 follows include_d3b.
        with_slice2 = include_d3b if include_d3b2 is None else include_d3b2
        # include_d3b3=False is the slice-2 baseline (target t185, as merged in #126), the
        # starting point of the slice-3 upgrade rows (U11-U14); by default slice 3 follows
        # slice 2 (t186..t191: bound requests, claim_v3, settle v2, the scope budget).
        with_slice3 = with_slice2 if include_d3b3 is None else (with_slice2 and include_d3b3)
        from haloflow.m05.av_slice3_units import (
            D3B3_INSTALLED_STATE_PROFILES,
            D3B3_TENANT_MIGRATIONS,
        )

        fx1_units = (*fx1_units, D3B_TENANT_MIGRATIONS,
                     *((D3B2_TENANT_MIGRATIONS,) if with_slice2 else ()),
                     *((D3B3_TENANT_MIGRATIONS,) if with_slice3 else ()))
        fx1_profiles.update(D3B_INSTALLED_STATE_PROFILES)
        if with_slice2:
            fx1_profiles.update(D3B2_INSTALLED_STATE_PROFILES)
        if with_slice3:
            fx1_profiles.update(D3B3_INSTALLED_STATE_PROFILES)
    if include_d3c:  # D3c-1: t192..t205 (staff resolution; target 205)
        from haloflow.m05.av_staff_units import (
            D3C_ACL_AMENDMENTS,
            D3C_INSTALLED_STATE_PROFILES,
            D3C_TENANT_MIGRATIONS,
        )

        fx1_units = (*fx1_units, D3C_TENANT_MIGRATIONS)
        fx1_profiles.update(D3C_INSTALLED_STATE_PROFILES)
        fx5_amendments = (*fx5_amendments, *D3C_ACL_AMENDMENTS)   # t208 closes t123 / t124
    if include_d3c2:  # D3c-2: t209..t215 (extraction contracts; target 215)
        from haloflow.m05.av_extract_units import (
            D3C2_INSTALLED_STATE_PROFILES,
            D3C2_TENANT_MIGRATIONS,
        )

        fx1_units = (*fx1_units, D3C2_TENANT_MIGRATIONS)
        fx1_profiles.update(D3C2_INSTALLED_STATE_PROFILES)
    if include_d3c3:  # D3c-3: t216..t218 (EMR import, documentation truth; target 218)
        from haloflow.m05.av_emr_units import (
            D3C3_INSTALLED_STATE_PROFILES,
            D3C3_TENANT_MIGRATIONS,
        )

        fx1_units = (*fx1_units, D3C3_TENANT_MIGRATIONS)
        fx1_profiles.update(D3C3_INSTALLED_STATE_PROFILES)
    if include_hx1:  # HX1: t219 (D3c-2 helper EXECUTE closure; target 219)
        from haloflow.m05.av_acl_units import (
            HX1_INSTALLED_STATE_PROFILES,
            HX1_TENANT_MIGRATIONS,
        )

        fx1_units = (*fx1_units, HX1_TENANT_MIGRATIONS)
        fx1_profiles.update(HX1_INSTALLED_STATE_PROFILES)
    if include_vb1:  # VB1: t220..t238 (voice booking, synthetic only; target 238)
        from haloflow.m05.vb_units import VB1_INSTALLED_STATE_PROFILES, VB1_TENANT_MIGRATIONS

        fx1_units = (*fx1_units, VB1_TENANT_MIGRATIONS)
        fx1_profiles.update(VB1_INSTALLED_STATE_PROFILES)
    if include_vbc:  # vbc: t239..t252 (connected booking P1a, synthetic only; target 252)
        from haloflow.m05.vbc_units import VBC_INSTALLED_STATE_PROFILES, VBC_TENANT_MIGRATIONS

        fx1_units = (*fx1_units, VBC_TENANT_MIGRATIONS)
        fx1_profiles.update(VBC_INSTALLED_STATE_PROFILES)
    if include_vbc_ops:  # G-OPS CP-H: t253..t254 (ending_since, health; target 254)
        from haloflow.m05.vbc_units import (
            VBC_OPS_INSTALLED_STATE_PROFILES,
            VBC_OPS_TENANT_MIGRATIONS,
        )

        fx1_units = (*fx1_units, VBC_OPS_TENANT_MIGRATIONS)
        fx1_profiles.update(VBC_OPS_INSTALLED_STATE_PROFILES)
    if include_fb:  # B11 FB-A: t255..t260 (feedback, synthetic only; target 260)
        from haloflow.m05.fb_units import FB_INSTALLED_STATE_PROFILES, FB_TENANT_MIGRATIONS

        fx1_units = (*fx1_units, FB_TENANT_MIGRATIONS)
        fx1_profiles.update(FB_INSTALLED_STATE_PROFILES)
    b5_units = (B5_TENANT_MIGRATIONS,) if include_b5 else ()
    b5_profiles = dict(B5_INSTALLED_STATE_PROFILES) if include_b5 else {}
    el1_units = (EL1_TENANT_MIGRATIONS,) if include_el1 else ()
    el1_profiles = dict(EL1_INSTALLED_STATE_PROFILES) if include_el1 else {}
    el1_amendments = EL1_ACL_AMENDMENTS if include_el1 else ()
    el2_units = (EL2_TENANT_MIGRATIONS,) if include_el2 else ()
    el2_profiles = dict(EL2_INSTALLED_STATE_PROFILES) if include_el2 else {}
    el3a_units = (EL3A_TENANT_MIGRATIONS,) if include_el3a else ()
    el3a_profiles = dict(EL3A_INSTALLED_STATE_PROFILES) if include_el3a else {}
    el3b_units = (EL3B_TENANT_MIGRATIONS,) if include_el3b else ()
    el3b_profiles = dict(EL3B_INSTALLED_STATE_PROFILES) if include_el3b else {}
    el3b_amendments = EL3B_ACL_AMENDMENTS if include_el3b else ()
    return build_tenant_migration_registry(
        *APPROVED_TENANT_MIGRATIONS, SA_TENANT_MIGRATIONS,
        # SB/SC sets are un-annotated MappingProxyType literals in their modules; the
        # cast only states their declared role (no conversion, no copy).
        cast("UnitDefinitions", SB_TENANT_MIGRATIONS),
        cast("UnitDefinitions", SC_TENANT_MIGRATIONS), SH_TENANT_MIGRATIONS, SH2_TENANT_MIGRATIONS,
        SH3_TENANT_MIGRATIONS, SI_TENANT_MIGRATIONS, *b5_units, *el1_units, *el2_units, *el3a_units,
        *el3b_units, *el4_units, *el5_units, *fx1_units,
        approved_execution_roles=APPROVED_EXECUTION_ROLES,
        installed_state_profiles={**APPROVED_INSTALLED_STATE_PROFILES,
                                  **SA_INSTALLED_STATE_PROFILES,
                                  **SB_INSTALLED_STATE_PROFILES,
                                  **SC_INSTALLED_STATE_PROFILES,
                                  **SH_INSTALLED_STATE_PROFILES,
                                  **SH2_INSTALLED_STATE_PROFILES,
                                  **SH3_INSTALLED_STATE_PROFILES,
                                  **SI_INSTALLED_STATE_PROFILES,
                                  **b5_profiles, **el1_profiles, **el2_profiles,
                                  **el3a_profiles, **el3b_profiles, **el4_profiles,
                                  **el5_profiles, **fx1_profiles},
        acl_amendments=(*APPROVED_ACL_AMENDMENTS, *SH_ACL_AMENDMENTS, *SH2_ACL_AMENDMENTS,
                        *SI_ACL_AMENDMENTS, *el1_amendments, *el3b_amendments,
                        *fx5_amendments),
    )
