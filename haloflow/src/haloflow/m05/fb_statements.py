"""B11 FB-A statement keys (synthetic; `include_fb`). SYNTHETIC ONLY.

Contract v1r4 sections 1 and 5.0. The receipt / submit writes run under `m05.feedback.submit`,
the only capability a submission route grants (section 4.3). The render read of the case view
v2 keeps the existing eligibility case read capability `m05.followup.read` (the capability of
`m05.eligibility.case_view`, Codex REVISE 7f605c8d FBA-G1): feedback submission never widens
what a member may read, so role-only submitters (supervisor-only, admin-only) submit General
feedback but do not read a case. Not activation-protected (the synthetic install keeps
activation records sealed, as the vbc health read).
"""

from __future__ import annotations

from types import MappingProxyType
from typing import Final

from haloflow.m01.statements import StatementDefinitions, StatementMode

SUBMIT_CAPABILITY: Final = "m05.feedback.submit"
READ_CAPABILITY: Final = "m05.followup.read"
VIEW_V2_KEY: Final = "m05.el.case_view_v2"
RECEIPT_KEY: Final = "m05.fb.receipt"
SUBMIT_KEY: Final = "m05.fb.submit"

FB_STATEMENTS: Final[StatementDefinitions] = MappingProxyType({
    VIEW_V2_KEY: (StatementMode.READ, READ_CAPABILITY,
                  "SELECT m05_el_case_view_v2(%(item_id)s)"),
    RECEIPT_KEY: (StatementMode.WRITE, SUBMIT_CAPABILITY, "SELECT m05_fb_receipt_v1(%(command)s)"),
    SUBMIT_KEY: (StatementMode.WRITE, SUBMIT_CAPABILITY, "SELECT m05_fb_submit_v1(%(command)s)"),
})

__all__ = ["FB_STATEMENTS", "READ_CAPABILITY", "RECEIPT_KEY", "SUBMIT_CAPABILITY", "SUBMIT_KEY",
           "VIEW_V2_KEY"]
