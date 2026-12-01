"""Installed-state function checks for a registry, shared by startup and tenant upgrade.

Moved from `haloflow.startup` (2026-11-30, M01 tenant upgrade lifecycle; Codex design
review `codex_m01-upgrade-design-review.md`: "shared installed-state comparator"). The
behaviour is unchanged: `startup` keeps its private names as aliases of these.

- `FunctionCheck`: one typed unit's installed-state expectation, `{schema}` unrendered.
- `function_check(unit, profile)`: from the unit's OWN frozen declaration, as the runner
  reads it at install. Raises `ValueError` on an ambiguous or malformed declaration.
- `registry_function_checks(registry)`: every typed unit's check, the profile amended by
  any `acl_closure_v1` unit at the registry target (as startup compares a served tenant).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from haloflow.m01.provisioning import installed_state

_SCHEMA_PLACEHOLDER = "{schema}"


@dataclass(frozen=True, slots=True)
class FunctionCheck:
    """One typed unit's installed-state expectation, with ``{schema}`` unrendered."""

    profile: installed_state.InstalledStateProfile
    config: tuple[str, ...]
    body: str

    def expected(self, schema_key: str) -> tuple[tuple[str, ...], str]:
        # The same rendering as the runner's `_installed_expectations`.
        config = tuple(entry.replace(_SCHEMA_PLACEHOLDER, schema_key) for entry in self.config)
        return config, self.body.replace(_SCHEMA_PLACEHOLDER, schema_key)


def function_check(unit: Any, profile: installed_state.InstalledStateProfile) -> FunctionCheck:
    """From the unit's OWN frozen declaration, as the runner reads it at install."""

    functions = (unit.policy_verification or {}).get("functions", ())
    matches = [
        function
        for function in functions
        if function["name"] == profile.function_name
        and tuple(function["argument_types"]) == profile.argument_types
    ]
    if len(matches) != 1:
        raise ValueError("ambiguous or missing function declaration")
    function = matches[0]
    config = tuple(function["config"])
    body = function["body"]
    if not all(type(entry) is str for entry in config) or type(body) is not str:
        raise ValueError("malformed function declaration")
    return FunctionCheck(profile=profile, config=config, body=body)


def registry_function_checks(registry: Any) -> tuple[FunctionCheck, ...]:
    """Every typed unit's check at the registry target. Raises `ValueError` on a typed unit
    without a required profile."""

    checks: list[FunctionCheck] = []
    for unit in registry:
        if not unit.is_typed:
            continue
        requirement = registry.installed_state_requirement(unit.migration_id)
        if not requirement.required or requirement.profile is None:
            raise ValueError("profile-less typed unit")
        profile = requirement.profile
        amended = registry.acl_amendment(unit.migration_id)
        if amended is not None:
            amendment, activator_version = amended
            profile = installed_state.effective_profile(
                profile, amendment,
                activator_version=activator_version,
                checked_version=registry.target_version,
            )
        checks.append(function_check(unit, profile))
    return tuple(checks)


__all__ = ["FunctionCheck", "function_check", "registry_function_checks"]
