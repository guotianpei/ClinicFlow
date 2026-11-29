"""Effective configuration: protected -> default -> clinic -> scoped overrides (CFG-11)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from .resolve import LIMITS, ConfigRejected

Json = dict[str, Any]


def merge(layers: Sequence[Mapping[str, Any]]) -> dict[str, Json]:
    """Deterministic merge; each key reports its value, originating layer and the values it
    shadows. Weakening a locked protected control, a remove the lower layers do not permit,
    or two overrides with the same scope and different values block activation."""
    base = [layer for layer in layers if layer.get("layer") != "override"]
    overrides = [layer for layer in layers if layer.get("layer") == "override"]
    if len(base) > LIMITS["layers"]:
        raise ConfigRejected("limit_exceeded:layers")
    if len(overrides) > LIMITS["overrides_per_clinic"]:
        raise ConfigRejected("limit_exceeded:overrides_per_clinic")
    seen: dict[tuple[str, str], Any] = {}
    for layer in overrides:
        scope = repr(sorted((layer.get("scope") or {}).items()))
        for key, entry in (layer.get("values") or {}).items():
            if entry.get("op") != "explicit":
                continue
            previous = seen.get((scope, key), entry.get("value"))
            if previous != entry.get("value"):
                raise ConfigRejected("override_conflict", {"key": key, "scope": scope})
            seen[(scope, key)] = entry.get("value")
    locked: dict[str, Any] = {}
    permits: set[str] = set()
    out: dict[str, Json] = {}
    for layer in [*base, *overrides]:
        name, version = str(layer.get("layer")), layer.get("version")
        for key, entry in sorted((layer.get("values") or {}).items()):
            op = entry.get("op")
            if op == "inherit":
                continue
            if key in locked and name != "protected":
                value = entry.get("value") if op == "explicit" else None
                if value != locked[key]:
                    raise ConfigRejected("protected_control_weakened", {"key": key})
            if op == "remove" and key not in permits:
                raise ConfigRejected("remove_not_permitted", {"key": key, "layer": name})
            shadowed = list(out[key]["shadowed"]) if key in out else []
            if key in out:
                prior = out[key]
                shadowed.append({"layer": prior["origin"], "version": prior["version"],
                                 "value": prior["value"]})
            item: Json = {"value": entry.get("value") if op == "explicit" else (
                "not_applicable" if op == "not_applicable" else None),
                "origin": name, "version": version, "shadowed": shadowed}
            if op == "remove":
                item["removed"] = True
            out[key] = item
        if name == "protected":
            for key in layer.get("locked", []):
                if key in out:
                    locked[key] = out[key]["value"]
        permits.update(layer.get("permits_remove", []))
    return {key: {k: v for k, v in item.items() if k != "version"} for key, item in
            out.items()}
