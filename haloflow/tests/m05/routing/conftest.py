"""D2 tests reuse the D1 fixtures (tests/m05/assessment/d1_support.py) unchanged."""

from __future__ import annotations

import sys
from pathlib import Path

_ASSESSMENT_TESTS = Path(__file__).resolve().parents[1] / "assessment"
if str(_ASSESSMENT_TESTS) not in sys.path:
    sys.path.insert(0, str(_ASSESSMENT_TESTS))
