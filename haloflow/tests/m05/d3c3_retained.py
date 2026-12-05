"""D3c-3 GREEN v1r1 (Codex GREEN v1 review F5; v1r1 delta B4/G03): the retained D3c-1 and D3c-2
PostgreSQL rows re-collected with their `install` fixtures bound to a REAL t218 install and the
matching t218 runtime. The original modules keep running at 208 / 215 as the original-target
controls; nothing in them is changed or relaxed.

`rebind(namespace, original, overrides)` copies every public and private name of the original
test module (rows, fixtures, helpers, `pytestmark`) into the re-collecting module, except the
rows listed in `excluded` (rows whose subject IS the original target - see each module) and the
fixtures in `overrides`.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import Any

import d3a_support as d
import d3c3_support as z
import m02_support


def recorded_version(inst: Any) -> int:
    (row,) = d.q(inst, "SELECT schema_version FROM shared.tenants WHERE tenant_id = %s",
                 (inst.tenant_id,))
    return int(row[0])


def t218_install(request: Any, ids: m02_support.Identities,
                 reset: Callable[[tuple[str, str]], None], label: str
                 ) -> Iterator[z.D3C3Install]:
    """A provisioned t218 tenant; the installed AND the runtime targets are asserted before
    the row runs and again after it."""
    for inst in z.module_install(request, ids, reset, label):
        inst.require()
        assert recorded_version(inst) == z.D3C3_TARGET, recorded_version(inst)
        assert inst.runtime_target == z.D3C3_TARGET
        assert int(inst.runtime_registry().target_version) == z.D3C3_TARGET
        yield inst
        assert recorded_version(inst) == z.D3C3_TARGET
        assert inst.runtime_target == z.D3C3_TARGET


def rebind(namespace: dict[str, Any], original: Any, excluded: frozenset[str],
           overrides: frozenset[str]) -> list[str]:
    """Copy `original`'s names into `namespace`; returns the re-collected row names."""
    names = [n for n in vars(original) if not n.startswith("__")]
    unknown = excluded - set(names)
    assert not unknown, f"excluded rows not in {original.__name__}: {sorted(unknown)}"
    rows = []
    for n in names:
        if n in excluded or n in overrides:
            continue
        namespace[n] = vars(original)[n]
        if n.startswith("test_"):
            rows.append(n)
    return rows
