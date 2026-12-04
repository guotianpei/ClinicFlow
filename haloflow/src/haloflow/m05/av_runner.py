"""Appointment verification D3a runner: evaluate a snapshot off-lock (D3 v2 section 6).

`evaluate_snapshot(snapshot, evaluation_instant)` resolves the D2 route of every question
instance from the snapshot's routing inputs and runs the pure D1 evaluator (schema v2) over
the request that `m05_av_snapshot` built from the current context, evidence and policy, at
the given explicit instant. The result is published by `m05_av_publish` only if its input
fingerprint is still current (compare-and-set); this module reads no clock and writes nothing.

Zone data: the D1 package never reads system zone data. This caller loads the transitions of
the request's clinic zone from the host IANA database once per process, pins them by digest,
and passes them in as immutable data with a matching request reference.
"""

from __future__ import annotations

import copy
import hashlib
import json
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from typing import Any, Final
from zoneinfo import ZoneInfo

from haloflow.m05.assessment import ZoneData, evaluate, question_instances
from haloflow.m05.routing import resolve

__all__ = ["evaluate_snapshot", "zone_data"]

_RANGE: Final = (2000, 2045)
ZONE_RELEASE: Final = "host-iana"


def _offset(zone: ZoneInfo, epoch: int) -> int:
    moment = datetime.fromtimestamp(epoch, UTC).astimezone(zone)
    delta = moment.utcoffset()
    return int(delta.total_seconds()) if delta is not None else 0


@lru_cache(maxsize=32)
def _transitions(name: str) -> tuple[tuple[int, int], ...]:
    """Ascending (utc_epoch_second, offset_seconds) pairs over the supported range."""
    zone = ZoneInfo(name)
    start = int(datetime(_RANGE[0], 1, 1, tzinfo=UTC).timestamp())
    end = int(datetime(_RANGE[1], 1, 1, tzinfo=UTC).timestamp())
    day = int(timedelta(days=1).total_seconds())
    pairs = [(start, _offset(zone, start))]
    previous = pairs[0][1]
    t = start
    while t < end:
        nxt = t + day
        current = _offset(zone, nxt)
        if current != previous:
            lo, hi = t, nxt              # the change lies in (lo, hi]
            while hi - lo > 1:
                mid = (lo + hi) // 2
                if _offset(zone, mid) == previous:
                    lo = mid
                else:
                    hi = mid
            pairs.append((hi, current))
            previous = current
        t = nxt
    return tuple(pairs)


def zone_data(zones: tuple[str, ...]) -> ZoneData:
    transitions = {name: _transitions(name) for name in sorted(set(zones))}
    payload = json.dumps({k: [list(p) for p in v] for k, v in transitions.items()},
                         sort_keys=True, separators=(",", ":")).encode("utf-8")
    return ZoneData(release=ZONE_RELEASE, digest=hashlib.sha256(payload).hexdigest(),
                    transitions=transitions)


def evaluate_snapshot(snapshot: Mapping[str, Any], evaluation_instant: str) -> dict[str, Any]:
    """The D1 assessment of `snapshot["request"]` at `evaluation_instant` (pure). The D2
    per-question-instance route map is resolved from `snapshot["routing"]` (configuration,
    readiness, restrictions, permissions) and attached as `route_decisions` (schema v2)."""
    request = copy.deepcopy(dict(snapshot["request"]))
    request["evaluation_instant"] = evaluation_instant
    routing = snapshot.get("routing") or {}
    request["snapshots"]["route_decisions"] = resolve(
        question_instances(request), routing.get("config") or {},
        routing.get("readiness") or {}, routing.get("restrictions") or {},
        list(routing.get("permissions") or []))
    zone = request.get("context", {}).get("clinic_zone")
    zones = zone_data((zone,) if isinstance(zone, str) and zone else ())
    reference = dict(request["snapshots"].get("reference") or {})
    reference["tzdata"] = {"release": zones.release, "digest": zones.digest}
    request["snapshots"]["reference"] = reference
    return dict(evaluate(request, zones=zones))


async def reassess_one(context: Any, appointment_ref: Any, *, publisher: Any) -> dict[str, Any]:
    """D3c-1: one runner pass over an appointment through the publisher (snapshot ->
    evaluate -> publish_v2 -> openings -> items, one transaction). The publisher is passed
    in: this module holds no gateway of its own."""
    return dict(await publisher.publish(context, appointment_ref))
