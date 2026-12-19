"""Connected booking P1a (vbc): controlled-test staging for A6b and A7 (design C4s).
SYNTHETIC / TEST ONLY.

SKELETON: every entry point raises NotImplementedError("VBC skeleton"); the signatures are the
P1a interface contract (pinned by `tests/m05/test_vbc_staging_postgres.py`, S1-S6).

- `StagedAdapter(inner)` wraps any `SchedulingAdapter`. Only `build_controlled_test_service`
  constructs one, and that builder refuses unless `VBC_CONTROLLED_TEST=1` in `environ`.
- The normal builder `build_service` lives in `vbc_service` (never imports this module); it has
  no staging parameter (no `**kwargs`) and no code path that reaches `StagedAdapter` (S6).
- The controlled-test service's `control_gateways` is the vbc gateway port of the controlled-test
  role: the only port that calls `m05_vbc_read_canonical` and `m05_vbc_reconcile`.

The reconcile driver `service.reconcile(*, clinic_id, op_id, probe_record_id)` (C4s steps 2-5):
read_canonical through `control_gateways`; an independent inner `list_patient_appointments` in
the op's window; VB1's `r10_match` (vb_booking.py) applied to EVERY returned record against the
stored canonical; `m05_vbc_reconcile` only when EXACTLY ONE record is a MATCH (whatever the raw
list length; non-matching records are ignored, never counted) -> "LINKED"; zero or several MATCHes
-> "UNKNOWN" with no reconcile call.

`attr_digest` (the reconcile command's evidence digest): the lowercase hex SHA-256 of the UTF-8
bytes of `json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)`, where `obj`
is the dict of the MATCHED record's attributes that r10_match checked, keys `ATTR_DIGEST_KEYS`:
appointment_ref, status, practice_id, patient_ref, provider_id, department_id, location_id,
vendor_visit_type_id (the binding's vendor id for the op's internal visit type, the one found in
the record's visit_type_ids), start_utc and end_utc (each "%Y-%m-%dT%H:%M:%SZ" in UTC); every
value is a string.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final

from haloflow.m05.vb_booking import Clock, GatewayPort
from haloflow.m05.vb_contract import SchedulingAdapter

_SKELETON: Final = "VBC skeleton"

#: the environment switch the controlled builder requires (exactly "1")
CONTROLLED_ENV: Final = "VBC_CONTROLLED_TEST"
#: A6b: the book latch releases anyway this many seconds (injected clock) after it closed
A6B_DEADLINE_S: Final = 10.0
#: the keys of the attr_digest object (module docstring), in sorted (serialisation) order
ATTR_DIGEST_KEYS: Final = ("appointment_ref", "department_id", "end_utc", "location_id",
                           "patient_ref", "practice_id", "provider_id", "start_utc", "status",
                           "vendor_visit_type_id")


class StagedAdapter:
    """Wraps any `SchedulingAdapter`, with the `attribution_hold` (A7) and `book_hold` (A6b)
    latches. Every method not staged forwards to `inner` unchanged."""

    def __init__(self, inner: SchedulingAdapter) -> None:
        raise NotImplementedError(_SKELETON)


def build_controlled_test_service(*, vb1_gateways: GatewayPort, vbc_gateways: Any,
                                  control_gateways: Any, inner: SchedulingAdapter,
                                  settings: Any, display_map: dict[str, Any], clock: Clock,
                                  worker_id: str, environ: Mapping[str, str] | None = None,
                                  pause: Any = None) -> Any:
    """The controlled-test service (`vbc_serve --controlled-test`): a `StagedAdapter` over
    `inner`, the unchanged VB1 `VoiceBookingService` over it, and a `Translator`. Refuses unless
    `environ` (default `os.environ`) has `VBC_CONTROLLED_TEST=1`."""
    raise NotImplementedError(_SKELETON)


__all__ = ["A6B_DEADLINE_S", "ATTR_DIGEST_KEYS", "CONTROLLED_ENV", "StagedAdapter",
           "build_controlled_test_service"]
