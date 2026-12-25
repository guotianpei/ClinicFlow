"""vbc P1a: the controlled-test execution role ``haloflow_vbc_controlled``. SYNTHETIC / TEST.

Revision ID: 010
Revises: 009
Create Date: 2026-12-20

Connected-booking design v1r3 C4s and the vbc P1a red packet section 6 (Codex ALIGN 64ad70ea,
6c5d2d2a). The role is the only grantee of the two controlled-test gateways
``m05_vbc_reconcile`` (t251) and ``m05_vbc_read_canonical`` (t252); those EXECUTE grants and its
tenant-schema USAGE are made per tenant by the unit runner and the provisioner (the
``provisioning.json`` USAGE-only profile), never here. It holds no table privilege.

The 008 rule, applied to one role, with the strict identity-owner variant for incoming members
(nothing may reach this role but the migrator's SET-only edge):

- created only if absent, ``NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION
  NOBYPASSRLS``, no password, no per-role settings; an existing role is never ALTERed;
- preflight BEFORE any mutation, refusing with the fixed text ``VBC_ROLE_UNSAFE`` when a
  pre-existing role has any of those attributes, any outgoing membership, any incoming member
  other than ``haloflow_migrator``, a password, any per-role setting in any database, or a
  migrator edge whose options are not exactly ``INHERIT FALSE, SET TRUE, ADMIN FALSE``. Password
  presence is read from ``pg_authid`` (presence only, never the value); a session that cannot
  read ``pg_authid`` cannot prove a pre-existing role has no password and is refused;
- one membership edge, ``GRANT haloflow_vbc_controlled TO haloflow_migrator WITH INHERIT FALSE,
  SET TRUE, ADMIN FALSE``, granted only when absent (a present edge already passed the
  preflight, and re-granting from another grantor would add a second edge).

``downgrade()`` raises, consistent with ``001``-``009``.
"""

from alembic import op

revision = "010"
down_revision = "009"
branch_labels = None
depends_on = None

CONTROLLED = "haloflow_vbc_controlled"
MIGRATOR = "haloflow_migrator"

PREFLIGHT_SQL = f"""
DO $vbc$
DECLARE
    v_oid oid;
BEGIN
    SELECT r.oid INTO v_oid FROM pg_catalog.pg_roles r WHERE r.rolname = '{CONTROLLED}';
    IF v_oid IS NULL THEN
        RETURN;
    END IF;
    IF EXISTS (SELECT 1 FROM pg_catalog.pg_roles r WHERE r.oid = v_oid
               AND (r.rolcanlogin OR r.rolsuper OR r.rolcreatedb OR r.rolcreaterole
                    OR r.rolreplication OR r.rolbypassrls)) THEN
        RAISE EXCEPTION 'VBC_ROLE_UNSAFE';
    END IF;
    -- per-role settings: role-level (rolconfig) and per-database (pg_db_role_setting)
    IF EXISTS (SELECT 1 FROM pg_catalog.pg_roles r WHERE r.oid = v_oid
               AND r.rolconfig IS NOT NULL)
       OR EXISTS (SELECT 1 FROM pg_catalog.pg_db_role_setting s WHERE s.setrole = v_oid) THEN
        RAISE EXCEPTION 'VBC_ROLE_UNSAFE';
    END IF;
    -- password presence only; unverifiable presence is refused
    IF NOT pg_catalog.has_table_privilege('pg_catalog.pg_authid', 'SELECT') THEN
        RAISE EXCEPTION 'VBC_ROLE_UNSAFE';
    END IF;
    IF EXISTS (SELECT 1 FROM pg_catalog.pg_authid a WHERE a.oid = v_oid
               AND a.rolpassword IS NOT NULL) THEN
        RAISE EXCEPTION 'VBC_ROLE_UNSAFE';
    END IF;
    -- no outgoing membership
    IF EXISTS (SELECT 1 FROM pg_catalog.pg_auth_members a WHERE a.member = v_oid) THEN
        RAISE EXCEPTION 'VBC_ROLE_UNSAFE';
    END IF;
    -- no incoming member other than the migrator
    IF EXISTS (SELECT 1 FROM pg_catalog.pg_auth_members a
               JOIN pg_catalog.pg_roles m ON m.oid = a.member
               WHERE a.roleid = v_oid AND m.rolname <> '{MIGRATOR}') THEN
        RAISE EXCEPTION 'VBC_ROLE_UNSAFE';
    END IF;
    -- a pre-existing migrator edge must have exactly the pinned options
    IF EXISTS (SELECT 1 FROM pg_catalog.pg_auth_members a
               JOIN pg_catalog.pg_roles m ON m.oid = a.member
               WHERE a.roleid = v_oid AND m.rolname = '{MIGRATOR}'
                 AND (a.inherit_option OR NOT a.set_option OR a.admin_option)) THEN
        RAISE EXCEPTION 'VBC_ROLE_UNSAFE';
    END IF;
END
$vbc$;
"""

ROLE_SQL = f"""
DO $vbc$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = '{CONTROLLED}') THEN
        CREATE ROLE {CONTROLLED}
            NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_auth_members a
                   JOIN pg_catalog.pg_roles r ON r.oid = a.roleid
                   JOIN pg_catalog.pg_roles m ON m.oid = a.member
                   WHERE r.rolname = '{CONTROLLED}' AND m.rolname = '{MIGRATOR}') THEN
        GRANT {CONTROLLED} TO {MIGRATOR} WITH INHERIT FALSE, SET TRUE, ADMIN FALSE;
    END IF;
END
$vbc$;
"""


def upgrade() -> None:
    op.execute(PREFLIGHT_SQL)
    op.execute(ROLE_SQL)


def downgrade() -> None:
    raise RuntimeError("Revision 010 is not reversible; restore from backup instead.")
