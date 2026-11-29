"""D2 appointment-verification routing: registry, mappings, resolution and publication.

Requirements v1.4 (CFG-01-17, QUE-04-06), D2 architecture v2 (841317dc...) and test packet
v1r1 (e35938b8...). Pure, offline library over HaloFlow-reviewed configuration: no database,
network, model, environment, filesystem or ambient clock (the I1 control is extended here).
It performs zero external actions and never enables a connection.
"""

from __future__ import annotations

from .catalog import (
    CAPABILITY_KEYS,
    CAPABILITY_PERMISSION,
    CATALOG,
    TYPE_CAPABILITY,
    classify_effect,
    connection_test,
)
from .inherit import merge
from .publish import (
    PublicationRefused,
    activate,
    add_restriction,
    approve,
    decide,
    effective_snapshot,
    impact,
    initial_state,
    preview,
    retire,
    rollback,
    validate_draft,
)
from .resolve import LIMITS, ConfigRejected, matches, resolve, validate

__all__ = [
    "CAPABILITY_KEYS",
    "CAPABILITY_PERMISSION",
    "CATALOG",
    "LIMITS",
    "TYPE_CAPABILITY",
    "ConfigRejected",
    "PublicationRefused",
    "activate",
    "add_restriction",
    "approve",
    "classify_effect",
    "connection_test",
    "decide",
    "effective_snapshot",
    "impact",
    "initial_state",
    "matches",
    "merge",
    "preview",
    "resolve",
    "retire",
    "rollback",
    "validate",
    "validate_draft",
]
