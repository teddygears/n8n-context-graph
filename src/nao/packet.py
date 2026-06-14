"""Compact LLM debug packet generator.

Produces concise Markdown packets intended to paste into ChatGPT/Codex.

Two output modes:
- generate_packet() — full debug packet with all sections
- generate_brief() — smaller (~800-1200 word) quick-context packet
"""

from __future__ import annotations

import json
from typing import Any

from nao.helpers import (
    Budget,
    BRIEF_BUDGET,
    truncate_list,
    build_omitted_notice,
    sort_issues_severity,
)
from nao.models import ValidationIssue, CheckResult

# Default project rules included in packets.
# Override by setting nao.packet.PROJECT_RULES before calling generate_packet().
PROJECT_RULES: list[str] = [
    "Message sends should be logged to a durable send_log table.",
    "Slack user mentions must use <@U...> format.",
    "Prefer concise patches — do not rewrite full workflow JSON unless asked.",
]


def generate_packet(
    workflow_name: str,
    task: str,
    nodes: list[dict[str, Any]],
    connections: list[dict[str, Any]],
    expressions: list[dict[str, Any]],
    issues: list[ValidationIssue],
    include_full_json: bool = False,
    budget: Budget | None = None,
) -> str:
    """Generate a compact LLM debug packet.

    Args:
        workflow_name: Name of the workflow.
        task: Description of the task to fix/debug.
        nodes: List of node dicts from storage.
        connections: List of connection dicts from storage.
        expressions: List of expression dicts from storage.
        issues: List of validation issues.
        include_full_json: If True, include full workflow JSON.
        budget: Output budget for truncation. Defaults to a generous budget.

    Returns:
        Markdown string suitable for pasting into ChatGPT/Codex.
    """
    if budget is None:
        budget = Budget(max_nodes=50, max_expressions=20, max_issues=25)

    # Sort issues by severity
    sorted_issues = sort_issues_severity(issues)

    # Apply budgets
    shown_nodes = truncate_list(nodes, budget.max_nodes, "nodes")
    shown_issues = truncate_list(sorted_issues, budget.max_issues, "issues")
    shown_exprs = _budget_expressions(expressions, shown_issues, budget)

    lines: list[str] = []
    lines.append("# LLM Debug Packet")
    lines.append("")

    # Task
    lines.append("## Task")
    lines.append(task)
    lines.append("")

    # Workflow
    lines.append("## Workflow")
    lines.append(workflow_name)
    lines.append("")

    # Summary
    lines.append("## Summary")
    lines.append(f"- Nodes: {len(nodes)}")
    lines.append(f"- Connections: {len(connections)}")
    lines.append(f"- Expressions: {len(expressions)}")
    lines.append(f"- Issues: {len([i for i in sorted_issues if i.severity == 'error'])} errors, "
                 f"{len([i for i in sorted_issues if i.severity == 'warning'])} warnings")
    lines.append("")

    # Relevant nodes — include all nodes with connections
    lines.append("## Relevant Nodes")
    node_names_in_order = _order_nodes_by_connections(shown_nodes, connections)
    for i, name in enumerate(node_names_in_order, 1):
        node_type = ""
        for n in shown_nodes:
            if n["name"] == name:
                node_type = n.get("type", "")
                break
        type_hint = f" ({node_type.split('.')[-1]})" if node_type else ""
        lines.append(f"{i}. {name}{type_hint}")
    lines.append("")

    # Omitted node notice
    omitted_notice = build_omitted_notice(
        total_nodes=len(nodes), shown_nodes=len(shown_nodes),
        total_exprs=len(expressions), shown_exprs=len(shown_exprs),
        total_issues=len(sorted_issues), shown_issues=len(shown_issues),
    )
    if omitted_notice:
        lines.append(f"*{omitted_notice}*")
        lines.append("")

    # Issues
    if shown_issues:
        lines.append("## Detected Issues")
        for issue in shown_issues:
            prefix = "[ERROR]" if issue.severity == "error" else "[WARNING]"
            node_ref = f" in `{issue.node_name}`" if issue.node_name else ""
            lines.append(f"- **{prefix} {issue.rule_id}**{node_ref}")
            if issue.details:
                lines.append(f"  - {issue.details}")
            if issue.suggestion:
                lines.append(f"  - Suggestion: {issue.suggestion}")
        lines.append("")

    # Relevant expressions (only the error-causing ones)
    if shown_exprs:
        lines.append("## Relevant Expressions")
        for expr in shown_exprs:
            lines.append("```javascript")
            lines.append(expr)
            lines.append("```")
        lines.append("")

    # Recommended scope
    lines.append("## Recommended Scope")
    lines.append("Patch only the affected node expressions/code.")
    lines.append("Do not rewrite the full workflow JSON unless explicitly requested.")
    lines.append("")

    # Project rules
    lines.append("## Project Rules")
    for rule in PROJECT_RULES:
        lines.append(f"- {rule}")
    lines.append("")

    if include_full_json:
        lines.append("## Full Workflow JSON")
        lines.append("(JSON data would be included here)")
        lines.append("")

    result = "\n".join(lines)

    # Apply char/line budget at the end
    if budget.max_chars is not None and len(result) > budget.max_chars:
        result = _enforce_budget(result, budget)
    elif budget.max_lines is not None:
        result_lines = result.split("\n")
        if len(result_lines) > budget.max_lines:
            truncated = "\n".join(result_lines[:budget.max_lines])
            omitted = len(result_lines) - budget.max_lines
            truncated += f"\n\nOmitted: {omitted} lines. Re-run with --max-lines to expand."
            result = truncated

    return result


def generate_brief(
    workflow_name: str,
    task: str,
    nodes: list[dict[str, Any]],
    connections: list[dict[str, Any]],
    expressions: list[dict[str, Any]],
    issues: list[ValidationIssue],
    budget: Budget | None = None,
) -> str:
    """Generate a compact brief (~800-1200 words) for quick Codex context.

    Smaller than generate_packet. Omits full project rules list and
    recommended scope section. Includes suggested next commands.
    """
    if budget is None:
        budget = BRIEF_BUDGET

    sorted_issues = sort_issues_severity(issues)
    shown_nodes = truncate_list(nodes, budget.max_nodes, "nodes")
    shown_issues = truncate_list(sorted_issues, budget.max_issues, "issues")
    shown_exprs = _budget_expressions(expressions, shown_issues, budget)

    lines: list[str] = []
    lines.append("# LLM Brief")
    lines.append("")

    lines.append("## Task")
    lines.append(task)
    lines.append("")

    lines.append("## Workflow")
    lines.append(workflow_name)
    lines.append("")

    lines.append("## Summary")
    lines.append(f"- Nodes: {len(nodes)} | Connections: {len(connections)} | "
                 f"Expressions: {len(expressions)}")
    err_count = len([i for i in sorted_issues if i.severity == "error"])
    warn_count = len([i for i in sorted_issues if i.severity == "warning"])
    if err_count or warn_count:
        lines.append(f"- Issues: {err_count} errors, {warn_count} warnings")
    lines.append("")

    # Top relevant nodes
    lines.append("## Relevant Nodes")
    node_names_in_order = _order_nodes_by_connections(shown_nodes, connections)
    shown_count = min(len(node_names_in_order), 15)
    for i, name in enumerate(node_names_in_order[:shown_count], 1):
        node_type = ""
        for n in shown_nodes:
            if n["name"] == name:
                node_type = n.get("type", "")
                break
        type_hint = f" ({node_type.split('.')[-1]})" if node_type else ""
        lines.append(f"{i}. {name}{type_hint}")
    if shown_count < len(node_names_in_order):
        lines.append(f"  ... and {len(node_names_in_order) - shown_count} more")
    lines.append("")

    # Top validation issues
    if shown_issues:
        lines.append("## Top Issues")
        for issue in shown_issues[:8]:
            prefix = "[ERROR]" if issue.severity == "error" else "[WARNING]"
            node_ref = f" in `{issue.node_name}`" if issue.node_name else ""
            lines.append(f"- **{prefix} {issue.rule_id}**{node_ref}")
            if issue.details:
                lines.append(f"  - {issue.details[:120]}")
        lines.append("")

    # Top expressions
    if shown_exprs:
        lines.append("## Relevant Expressions")
        for expr in shown_exprs[:4]:
            lines.append("```javascript")
            lines.append(expr)
            lines.append("```")
        lines.append("")

    # Omitted context notice
    omitted = build_omitted_notice(
        total_nodes=len(nodes), shown_nodes=len(shown_nodes),
        total_exprs=len(expressions), shown_exprs=len(shown_exprs),
        total_issues=len(sorted_issues), shown_issues=len(shown_issues),
    )
    if omitted:
        lines.append(f"*{omitted}*")
        lines.append("")

    # Suggested next commands
    lines.append("## Suggested Next Steps")
    lines.append("```bash")
    lines.append(f'nao show "{workflow_name}" --max-nodes 30')
    lines.append(f'nao trace --field <field-name>')
    lines.append(f'nao packet -w "{workflow_name}" -t "<detailed-task>"')
    lines.append("```")
    lines.append("")

    result = "\n".join(lines)

    return _enforce_budget(result, budget)


def generate_patch_packet(
    old_path_str: str,
    new_path_str: str,
    task: str,
    budget: Budget | None = None,
) -> str:
    """Generate a compact refactor review packet comparing live vs patch JSON."""
    from pathlib import Path
    from nao.diff import diff_workflows, diff_workflows_structured
    from nao.parsers import n8n as n8n_parser

    if budget is None:
        budget = Budget(max_nodes=30, max_expressions=15, max_issues=15, max_lines=100, max_chars=8000)

    old_path = Path(old_path_str)
    new_path = Path(new_path_str)

    # Parse both
    import json
    try:
        old_data = json.loads(old_path.read_text(encoding="utf-8"))
        new_data = json.loads(new_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as e:
        return f"Error reading workflow files: {e}"

    old_parsed = n8n_parser._parse_workflow_data(old_data, str(old_path))
    new_parsed = n8n_parser._parse_workflow_data(new_data, str(new_path))

    # Get structured diff data
    diff_data = diff_workflows_structured(old_parsed, new_parsed)

    # Build names
    old_name = old_parsed.workflow.name
    new_name = new_parsed.workflow.name

    # Validate the patched workflow
    from nao.validators import n8n_rules
    patched_wf_data = {
        "id": new_parsed.workflow.id,
        "name": new_parsed.workflow.name,
        "nodes": [n.model_dump() for n in new_parsed.nodes],
        "connections": [c.model_dump() for c in new_parsed.connections],
        "expressions": [e.model_dump() for e in new_parsed.expressions],
    }
    patched_issues = n8n_rules.run_all_validators(patched_wf_data)
    sorted_issues = sort_issues_severity(patched_issues)

    lines: list[str] = []
    lines.append("# Patch Review Packet")
    lines.append("")

    lines.append("## Task")
    lines.append(task)
    lines.append("")

    lines.append("## Workflows")
    lines.append(f"- Live: {old_name} ({old_parsed.workflow.id})")
    lines.append(f"- Patch: {new_name} ({new_parsed.workflow.id})")
    lines.append("")

    # Risky changes first so tight line budgets keep the most important review context.
    risky = diff_data["risky_changes"]
    info = diff_data["info_changes"]

    risky_text = "\n".join(risky) if isinstance(risky, list) else risky
    info_text = "\n".join(info) if isinstance(info, list) else info

    if risky_text.strip():
        lines.append("## Risky Changes")
        if isinstance(risky, list):
            for c in risky:
                lines.append(f"- {c}")
        else:
            lines.append(risky_text)
        lines.append("")

    # Summary
    lines.append("## Summary")
    lines.append(f"- Live nodes: {len(old_parsed.nodes)}")
    lines.append(f"- Patched nodes: {len(new_parsed.nodes)}")
    lines.append(f"- Added: {len(diff_data['added'])}")
    lines.append(f"- Removed: {len(diff_data['removed'])}")
    lines.append(f"- Renamed: {len(diff_data['renamed'])}")
    lines.append(f"- Changed types: {len(diff_data['changed_types'])}")
    lines.append(f"- Connections added: {len(diff_data['connections_added'])}")
    lines.append(f"- Connections removed: {len(diff_data['connections_removed'])}")
    if sorted_issues:
        e = len([i for i in sorted_issues if i.severity == "error"])
        w = len([i for i in sorted_issues if i.severity == "warning"])
        lines.append(f"- Validation on patch: {e} errors, {w} warnings")
    lines.append("")

    if info_text.strip():
        lines.append("## Other Changes")
        if isinstance(info, list):
            for c in info:
                lines.append(f"- {c}")
        else:
            lines.append(info_text)
        lines.append("")

    # Validation issues on patched workflow
    if sorted_issues:
        lines.append("## Validation on Patched Workflow")
        shown = truncate_list(sorted_issues, budget.max_issues, "issues")
        for issue in shown:
            prefix = "[ERROR]" if issue.severity == "error" else "[WARNING]"
            lines.append(f"- **{prefix} {issue.rule_id}**"
                         f"{' in `' + issue.node_name + '`' if issue.node_name else ''}")
            if issue.details:
                lines.append(f"  - {issue.details}")
        if len(shown) < len(sorted_issues):
            lines.append(f"  ... and {len(sorted_issues) - len(shown)} more")
        lines.append("")

    # Changed expressions
    changed_exprs = diff_data.get("changed_expressions", [])
    if changed_exprs:
        lines.append("## Changed Expressions")
        for ce in changed_exprs[:budget.max_expressions]:
            lines.append(f"- Node `{ce.get('node_name', '?')}`: `{ce.get('old', '')}` → `{ce.get('new', '')}`")
        lines.append("")

    # Review checklist
    lines.append("## Review Checklist")
    lines.append("- [ ] All removed node references updated in expressions?")
    lines.append("- [ ] Renamed node references updated in downstream expressions?")
    lines.append("- [ ] New database writes have corresponding error handling?")
    lines.append("- [ ] New external sends logged to message_send_log?")
    lines.append("- [ ] Fallback branches not blocked by Stop nodes?")
    lines.append("- [ ] EventOutbox event names match allowlist?")
    lines.append("- [ ] No secrets exposed in new parameters?")
    lines.append("")

    result = "\n".join(lines)

    return _enforce_budget(result, budget)


# ====== Helpers ======

def _order_nodes_by_connections(
    nodes: list[dict], connections: list[dict],
) -> list[str]:
    """Order nodes by their connection sequence, attempting topological order."""
    from collections import defaultdict, deque

    in_degree: dict[str, int] = {n["name"]: 0 for n in nodes}
    adjacency: dict[str, list[str]] = defaultdict(list)

    for c in connections:
        src = c.get("source_node_name", "")
        tgt = c.get("target_node_name", "")
        if src in in_degree and tgt in in_degree:
            adjacency[src].append(tgt)
            in_degree[tgt] = in_degree.get(tgt, 0) + 1

    queue = deque([n for n, deg in in_degree.items() if deg == 0])
    ordered: list[str] = []

    while queue:
        node = queue.popleft()
        ordered.append(node)
        for neighbor in adjacency[node]:
            in_degree[neighbor] -= 1
            if in_degree[neighbor] == 0:
                queue.append(neighbor)

    all_names = {n["name"] for n in nodes}
    remaining = all_names - set(ordered)
    ordered.extend(sorted(remaining))
    return ordered


def _get_error_expressions(
    expressions: list[dict], issues: list[ValidationIssue],
) -> list[str]:
    """Get expression text for nodes involved in errors/warnings."""
    affected_nodes: set[str] = set()
    for issue in issues:
        if issue.node_name:
            affected_nodes.add(issue.node_name)

    result: list[str] = []
    seen: set[str] = set()
    for expr in expressions:
        if expr.get("node_name") in affected_nodes:
            text = expr.get("expression_text", "")
            if text not in seen:
                seen.add(text)
                result.append(text)
    return result


def _budget_expressions(
    expressions: list[dict],
    shown_issues: list[ValidationIssue],
    budget: Budget,
) -> list[str]:
    """Get expression text for affected nodes, truncated to budget."""
    affected = _get_error_expressions(expressions, shown_issues)
    if budget.max_expressions is not None:
        return affected[:budget.max_expressions]
    return affected


def _enforce_budget(text: str, budget: Budget) -> str:
    """Enforce both char and line budgets on text."""
    if budget.max_lines is not None:
        lines = text.split("\n")
        if len(lines) > budget.max_lines:
            truncated = "\n".join(lines[:budget.max_lines])
            omitted = len(lines) - budget.max_lines
            text = truncated + f"\n\nOmitted: {omitted} lines. Re-run with --max-lines to expand."

    if budget.max_chars is not None and len(text) > budget.max_chars:
        truncated = text[:budget.max_chars]
        last_space = truncated.rfind(" ")
        if last_space > budget.max_chars * 0.8:
            truncated = truncated[:last_space]
        omitted = len(text) - len(truncated)
        truncated += f"\n\nOmitted: {omitted} chars. Re-run with --max-chars to expand."
        return truncated
    return text
