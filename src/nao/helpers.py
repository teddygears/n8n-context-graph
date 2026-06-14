"""Output budget helpers for compact CLI output.

Provides truncation logic, omitted-context notices, severity-sorted
issue trimming, and default budget values.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from nao.models import ValidationIssue


@dataclass
class Budget:
    """Output budgets for compact commands.

    All values are max counts; None = unlimited.
    """
    max_nodes: int | None = 20
    max_expressions: int | None = 10
    max_issues: int | None = 15
    max_lines: int | None = 80
    max_chars: int | None = 6000

    def clone_with(self, **overrides: int | None) -> "Budget":
        """Return a new Budget with selected fields overridden."""
        kwargs = {
            "max_nodes": self.max_nodes,
            "max_expressions": self.max_expressions,
            "max_issues": self.max_issues,
            "max_lines": self.max_lines,
            "max_chars": self.max_chars,
        }
        kwargs.update(overrides)
        return Budget(**kwargs)


DEFAULT_BUDGET = Budget()
BRIEF_BUDGET = Budget(max_nodes=15, max_expressions=6, max_issues=10, max_lines=50, max_chars=4000)


def truncate_list(
    items: list[Any],
    max_count: int | None,
    label: str,
) -> list[Any]:
    """Truncate *items* to *max_count* if set; store omitted info for notice."""
    if max_count is None or len(items) <= max_count:
        return items
    return items[:max_count]


def build_omitted_notice(
    total_nodes: int,
    shown_nodes: int,
    total_exprs: int,
    shown_exprs: int,
    total_issues: int,
    shown_issues: int,
    re_run_hint: str = "Re-run with --max-* to expand.",
) -> str:
    """Build an 'Omitted: ...' line when something was truncated."""
    parts: list[str] = []
    if shown_nodes < total_nodes:
        parts.append(f"{total_nodes - shown_nodes} nodes")
    if shown_exprs < total_exprs:
        parts.append(f"{total_exprs - shown_exprs} expressions")
    if shown_issues < total_issues:
        parts.append(f"{total_issues - shown_issues} issues")
    if not parts:
        return ""
    return f"Omitted: {', '.join(parts)}. {re_run_hint}"


def sort_issues_severity(issues: list[ValidationIssue]) -> list[ValidationIssue]:
    """Sort issues: errors first, then warnings, then info."""
    order = {"error": 0, "warning": 1, "info": 2}
    return sorted(issues, key=lambda i: order.get(i.severity, 99))


def apply_budget_to_issues(
    issues: list[ValidationIssue],
    budget: Budget,
) -> tuple[list[ValidationIssue], int]:
    """Apply max_issues budget, errors/warnings always before info."""
    sorted_issues = sort_issues_severity(issues)
    if budget.max_issues is None or len(sorted_issues) <= budget.max_issues:
        return sorted_issues, len(sorted_issues)
    return sorted_issues[:budget.max_issues], len(sorted_issues)


def enforce_char_limit(text: str, max_chars: int | None, label: str = "output") -> str:
    """Enforce a character limit on text output, appending omitted notice."""
    if max_chars is None or len(text) <= max_chars:
        return text
    truncated = text[:max_chars]
    # Don't cut in the middle of a word
    last_space = truncated.rfind(" ")
    if last_space > max_chars * 0.8:
        truncated = truncated[:last_space]
    omitted = len(text) - len(truncated)
    truncated += f"\n\nOmitted: {omitted} chars ({label}). Re-run with --max-chars to expand."
    return truncated


def enforce_line_limit(text: str, max_lines: int | None, label: str = "output") -> str:
    """Enforce a line limit on text output, appending omitted notice."""
    if max_lines is None:
        return text
    lines = text.split("\n")
    if len(lines) <= max_lines:
        return text
    truncated = "\n".join(lines[:max_lines])
    omitted = len(lines) - max_lines
    truncated += f"\n\nOmitted: {omitted} lines ({label}). Re-run with --max-lines to expand."
    return truncated
