"""Closed-vocabulary fix planning, safety guards, and incremental re-render execution."""

from __future__ import annotations

from daddykaido.qa.fix.executor import execute_fix_actions
from daddykaido.qa.fix.guard import filter_fixes_with_guards
from daddykaido.qa.fix.planner import plan_fixes_for_issues
from daddykaido.qa.fix.vocabulary import validate_fix_action

__all__ = [
    "execute_fix_actions",
    "filter_fixes_with_guards",
    "plan_fixes_for_issues",
    "validate_fix_action",
]
