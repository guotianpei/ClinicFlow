"""Connected booking P1a (vbc): Vapi tool translation, binding and replay (design C2, C3).
SYNTHETIC / TEST ONLY.

SKELETON: every entry point raises NotImplementedError("VBC skeleton"); the signatures are the
P1a interface contract.

RECOVERY_PENDING replay rule (lead decision on Codex F1, e2ce091 review; refines design C3):
1. A RECOVERY_PENDING row carries a RECOVERY LEASE in its `claim_token` and `lease_until` (length
   `LEASE_S`, no renewal while held). The claim that moves an expired CLAIMED row to
   RECOVERY_PENDING gives the current request the new token and `lease_until = now + LEASE_S`;
   that request then calls VB1 `handoff(staff_request)`.
2. `m05_vbc_claim` on a RECOVERY_PENDING row with the same digest: recovery lease LIVE -> WAIT;
   recovery lease EXPIRED -> the current request takes the recovery (a new token, `lease_until =
   now + LEASE_S`; the previous token is fenced) and calls VB1 `handoff(staff_request)` itself,
   ONCE.
3. One recovery attempt: HANDOFF -> `m05_vbc_recovered` -> RECOVERED, and the reply is VB1's
   callback text. Not complete (TEMPORARILY_UNAVAILABLE, HANDOFF_QUEUED, a returned refusal, or a
   raised error) -> the row stays RECOVERY_PENDING, `recovery_attempts` + 1, the recovery lease is
   NOT released early (the next attempt is eligible only after it expires), and that request
   returns HOLDING_TEXT immediately: no further waiting and no second attempt in the same request.
   RECOVERY_PENDING is never replayed as a success or a handoff promise.
4. WAIT: the Translator re-calls `m05_vbc_claim` every `WAIT_POLL_S` until the request budget
   `BUDGET_S`, measured from receipt on the INJECTED clock (`clock()`), is exhausted, then returns
   HOLDING_TEXT with no effect. The poll pacing may await `asyncio.sleep(WAIT_POLL_S)`, but no
   deadline, budget or timeout anywhere is decided by the wall clock. `BUDGET_S` (15 s) <
   `LEASE_S` (30 s): a replay arriving when the recovery lease was just taken exhausts its budget
   before that lease expires.
5. `recovery_sweep` attempts only RECOVERY_PENDING rows whose recovery lease has expired, taking
   the token as in 2; each attempt follows 3.
6. Recovery ownership is FENCED at both recovery mutations (lead decision on Codex F1, 5829988
   review). The attempt that took the recovery passes ITS token to the gateway that ends the
   attempt: `m05_vbc_recovered(key, claim_token, kind, reply_text)` on HANDOFF, otherwise
   `m05_vbc_recovery_attempt(key, claim_token)`. Each mutates the row only when it is
   RECOVERY_PENDING AND `claim_token` is the row's CURRENT token; `m05_vbc_recovered` then also
   requires kind `HANDOFF` (else P0001 VBC_NOT_COMPLETE, nothing changed). A stale or foreign
   token (an attempt whose lease expired and was taken over under 2 or 5) RETURNS the status
   `VBC_FENCED` (never raised; the `m05_vbc_finish` convention) whatever the kind, and changes
   NOTHING: state, `recovery_attempts`, `lease_until`, `claim_token` and `reply_text` keep the new
   owner's values. The fenced request's reply is the row's stored reply when the row is terminal,
   otherwise HOLDING_TEXT; it is never stored. The ONLY token-independent case: a repeat
   `m05_vbc_recovered` on a row that is already RECOVERED returns `NOOP` with the stored reply
   whatever token it carries and changes nothing (completion is terminal and monotonic; this is
   not recovery-worker fencing). `m05_vbc_recovery_attempt` on a RECOVERED row is VBC_FENCED.
   VB1's own `handoff` is idempotent per session and reason; fencing protects the vbc row only.

7. Offer publication is ATOMIC (lead decision on Codex F2, d9d47dc review; design C2). An
   availability whose VB1 reply is OFFERS ends with exactly ONE gateway call,
   `m05_vbc_publish_offers(key, claim_token, offers)` (command shape in the `vbc_support`
   contract): in one transaction, under the binding row lock and the ledger token check, it
   inserts the option rows, advances `next_option_no` and `offer_generation` and moves the
   ledger row to DONE with the composed reply. It IS that tool call's finish: the Translator
   never calls `m05_vbc_finish` for it (a non-OFFERS availability reply is finished by
   `m05_vbc_finish` and publishes nothing). A stale or foreign token RETURNS `VBC_FENCED`
   (never raised) and changes nothing; the fenced request answers as in 6 (the stored reply
   when the row is terminal, otherwise HOLDING_TEXT).
   A failed publication call (lead decision on Codex F2, fbf41a4 review): the Translator NEVER
   infers rollback, or any other database state, from an exception. Two cases:
   (a) a KNOWN transaction abort: the gateway's own error response for that call, an error
       outcome with a SQLSTATE returned by the database from inside the transaction (a
       `vb1_support.GatewayError`-style raise of the port, e.g. the T3d trigger fault). Nothing
       of the publication is committed; the row stays CLAIMED with its token.
   (b) an AMBIGUOUS failure: transport or response loss, connection drop, timeout, or any other
       exception after which the commit outcome is unknown (the publication may have committed
       in full). The database state is whatever the gateway left: options, counters, DONE and
       the stored reply included.
   In BOTH cases the request answers HOLDING_TEXT for that tool call, stored nowhere, and the
   Translator does nothing more for it in that request: it writes nothing, resets nothing,
   does not republish, does not re-claim or re-read the row, and does not start a recovery or a
   VB1 handoff. (Recovering the authoritative reply in the same request is deliberately NOT
   done: an implementation that answers the published reply after an ambiguous failure is a
   mutant, killed by T3g's HOLDING_TEXT assertion.) A redelivery of the same tool call then
   follows the ledger: DONE -> the stored reply exactly (the R1 replay rule: no VB1 effect, no
   mint, no publication, no generation increment, no handoff), whatever the lease; CLAIMED (a
   known abort) -> C3's non-book crash rule after the lease (RECOVERY_PENDING, then VB1
   handoff; T3d).

Payload mismatch (Codex F3): when `m05_vbc_claim` raises VBC_PAYLOAD_MISMATCH the model-facing
result is `vbc_contract.MISMATCH_TEXT`, never the row's stored reply; no VB1 call is made and the
stored row is unchanged.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

_SKELETON = "VBC skeleton"


def load_display_map(path: str | Path) -> dict[str, Any]:
    """The `VBC_DISPLAY_MAP` file: provider_id and location_id to a spoken name."""
    raise NotImplementedError(_SKELETON)


class Translator:
    """One Vapi server message in, one reply out, through the vbc gateways and VB1."""

    def __init__(self, gateways: Any, vb1: Any, *, settings: Any, display_map: dict[str, Any],
                 clock: Callable[[], Any], pause: Any = None) -> None:
        self.gateways = gateways
        self.vb1 = vb1
        self.settings = settings
        self.display_map = display_map
        self.clock = clock
        self.pause = pause

    async def handle(self, message: dict[str, Any]) -> dict[str, Any]:
        raise NotImplementedError(_SKELETON)

    async def end_sweep(self) -> int:
        raise NotImplementedError(_SKELETON)

    async def recovery_sweep(self) -> int:
        raise NotImplementedError(_SKELETON)

    async def idle_sweep(self) -> int:
        raise NotImplementedError(_SKELETON)


__all__ = ["Translator", "load_display_map"]
