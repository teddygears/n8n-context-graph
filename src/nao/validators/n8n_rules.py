"""n8n workflow validation rules.

Implements deterministic validators for common n8n workflow patterns.
Rules are designed to be generic and configurable.
"""

from __future__ import annotations

import json
import re
from typing import Any

import networkx as nx

from nao.models import ValidationIssue

# Default sets — override via environment or config file for project-specific rules.
REQUIRED_FIELD_SETS: list[dict[str, Any]] = [
    {
        "keywords": ["trial", "reminder", "booking"],
        "fields": {
            "user_id", "recipient", "channel",
            "scheduled_at", "student_id",
        },
    },
]

# Example event allowlist — customize for your project's event names.
EVENT_ALLOWLIST: set[str] = set()

STOP_NODE_NAMES = {"stop and error", "stop workflow", "terminate", "noop stop"}

SEND_NODE_TYPES = {
    "n8n-nodes-base.slack",
    "n8n-nodes-base.httpRequest",
    "n8n-nodes-base.emailSend",
    "n8n-nodes-base.telegram",
    "n8n-nodes-base.twilio",
}


def run_all_validators(workflow_data: dict[str, Any]) -> list[ValidationIssue]:
    """Run all validation rules against a workflow's stored data.

    Args:
        workflow_data: Dict with keys for the workflow from storage,
                       including 'nodes', 'connections', 'expressions', etc.

    Returns:
        List of ValidationIssue objects.
    """
    issues: list[ValidationIssue] = []
    wf_id = workflow_data.get("id", "")

    nodes = workflow_data.get("nodes", [])
    connections = workflow_data.get("connections", [])
    expressions = workflow_data.get("expressions", [])

    node_names = {n["name"] for n in nodes}
    node_map = {n["name"]: n for n in nodes}

    # Build a directed graph from connections
    graph = nx.DiGraph()
    for c in connections:
        src = c.get("source_node_name", "")
        tgt = c.get("target_node_name", "")
        graph.add_edge(src, tgt)

    # Add all node names as vertices (in case some have no edges)
    for n in nodes:
        graph.add_node(n["name"])

    # --- Rule: BROKEN_NODE_REFERENCE ---
    issues.extend(
        _check_broken_node_references(expressions, node_names, wf_id, node_map)
    )

    # --- Rule: UNREACHABLE_REFERENCED_NODE ---
    issues.extend(
        _check_unreachable_references(expressions, graph, wf_id, node_map)
    )

    # --- Rule: POSSIBLE_BRANCH_EXECUTION_GAP ---
    issues.extend(
        _check_branch_gaps(expressions, nodes, connections, graph, wf_id, node_map)
    )

    # --- Rule: SLACK_MENTION_FORMAT ---
    issues.extend(
        _check_slack_mention_format(expressions, wf_id, node_map)
    )

    # --- Rule: MISSING_ERROR_PATH ---
    issues.extend(
        _check_missing_error_path(nodes, connections, graph, wf_id)
    )

    # --- Rule: MESSAGE_SEND_WITHOUT_LOG ---
    issues.extend(
        _check_message_send_without_log(nodes, expressions, wf_id, node_map)
    )

    # --- Rule: EVENT_NAME_CHECK ---
    if EVENT_ALLOWLIST:
        issues.extend(
            _check_event_name(expressions, wf_id, node_map)
        )

    # --- Rule: REQUIRED_FIELD_MISSING ---
    issues.extend(
        _check_required_fields(expressions, nodes, wf_id, node_map)
    )

    # --- Rule: STOP_WORKFLOW_BEFORE_FALLBACK ---
    issues.extend(
        _check_stop_before_fallback(nodes, connections, graph, wf_id)
    )

    return issues


def _safe_json_list(key: str, fallback_key: str, expr: dict) -> list:
    """Read a JSON list from an expression dict, trying two key names."""
    val = expr.get(key)
    if val is None:
        val = expr.get(fallback_key)
    if val is None:
        return []
    if isinstance(val, list):
        return val
    if isinstance(val, str):
        try:
            return json.loads(val)
        except (json.JSONDecodeError, TypeError):
            return []
    return []


def _check_broken_node_references(
    expressions: list[dict],
    node_names: set[str],
    wf_id: str,
    node_map: dict,
) -> list[ValidationIssue]:
    """Rule: BROKEN_NODE_REFERENCE — expression references non-existent node."""
    issues: list[ValidationIssue] = []
    for expr in expressions:
        ref_nodes = _safe_json_list("referenced_node_names", "referenced_node_names_json", expr)
        for ref_name in ref_nodes:
            if ref_name not in node_names:
                issues.append(ValidationIssue(
                    severity="error",
                    rule_id="BROKEN_NODE_REFERENCE",
                    workflow_id=wf_id,
                    node_id=expr.get("node_id"),
                    node_name=expr.get("node_name"),
                    title="Expression references missing node",
                    details=(
                        f'Node "{expr.get("node_name")}" references '
                        f'non-existent node "{ref_name}"'
                    ),
                    suggestion=f'Verify "{ref_name}" exists in the workflow, or update the expression.',
                ))
    return issues


def _check_unreachable_references(
    expressions: list[dict],
    graph: nx.DiGraph,
    wf_id: str,
    node_map: dict,
) -> list[ValidationIssue]:
    """Rule: UNREACHABLE_REFERENCED_NODE — referenced node is not upstream."""
    issues: list[ValidationIssue] = []
    for expr in expressions:
        source_name = expr.get("node_name", "")
        ref_nodes = _safe_json_list("referenced_node_names", "referenced_node_names_json", expr)
        for ref_name in ref_nodes:
            if ref_name == source_name:
                continue
            if ref_name not in graph:
                continue
            try:
                if not nx.has_path(graph, ref_name, source_name):
                    issues.append(ValidationIssue(
                        severity="warning",
                        rule_id="UNREACHABLE_REFERENCED_NODE",
                        workflow_id=wf_id,
                        node_id=expr.get("node_id"),
                        node_name=source_name,
                        title="Referenced node is not upstream",
                        details=(
                            f'Node "{source_name}" references "{ref_name}", '
                            f"but {ref_name} is not guaranteed to execute before {source_name}."
                        ),
                        suggestion="Ensure data from referenced node flows into this node via a connection.",
                    ))
            except nx.NetworkXNoPath:
                issues.append(ValidationIssue(
                    severity="warning",
                    rule_id="UNREACHABLE_REFERENCED_NODE",
                    workflow_id=wf_id,
                    node_id=expr.get("node_id"),
                    node_name=source_name,
                    title="Referenced node is not upstream",
                    details=(
                        f'Node "{source_name}" references "{ref_name}", '
                        f"but there is no execution path from {ref_name} to {source_name}."
                    ),
                    suggestion="Check workflow connections or rewrite the expression.",
                ))
    return issues


def _check_branch_gaps(
    expressions: list[dict],
    nodes: list[dict],
    connections: list[dict],
    graph: nx.DiGraph,
    wf_id: str,
    node_map: dict,
) -> list[ValidationIssue]:
    """Rule: POSSIBLE_BRANCH_EXECUTION_GAP — nodes on different branches."""
    issues: list[ValidationIssue] = []

    rev_graph = graph.reverse()

    def _get_branch_parents(node_name: str) -> set[str]:
        """Find IF/Switch nodes that are ancestors of this node."""
        parents: set[str] = set()
        visited: set[str] = set()
        queue = [node_name]
        while queue:
            current = queue.pop(0)
            if current in visited:
                continue
            visited.add(current)
            predecessors = list(rev_graph.predecessors(current))
            for pred in predecessors:
                pred_node = node_map.get(pred, {})
                if isinstance(pred_node, dict) and pred_node.get("type", "") in (
                    "n8n-nodes-base.if",
                    "n8n-nodes-base.switch",
                ):
                    parents.add(pred)
                queue.append(pred)
        return parents

    for expr in expressions:
        source_name = expr.get("node_name", "")
        ref_nodes = _safe_json_list("referenced_node_names", "referenced_node_names_json", expr)
        for ref_name in ref_nodes:
            if ref_name == source_name:
                continue
            if ref_name not in graph:
                continue
            source_branches = _get_branch_parents(source_name)
            ref_branches = _get_branch_parents(ref_name)
            if source_branches and ref_branches and source_branches != ref_branches:
                common = source_branches & ref_branches
                if common:
                    issues.append(ValidationIssue(
                        severity="warning",
                        rule_id="POSSIBLE_BRANCH_EXECUTION_GAP",
                        workflow_id=wf_id,
                        node_id=expr.get("node_id"),
                        node_name=source_name,
                        title="Nodes on different execution branches",
                        details=(
                            f'Node "{source_name}" references "{ref_name}", '
                            f"but they may be on different branches of a conditional node."
                        ),
                        suggestion="Ensure the referenced node executes on the same path.",
                    ))
    return issues


def _check_slack_mention_format(
    expressions: list[dict],
    wf_id: str,
    node_map: dict,
) -> list[ValidationIssue]:
    """Rule: SLACK_MENTION_FORMAT — detect D/C/G-prefix IDs in <@...>."""
    issues: list[ValidationIssue] = []
    slack_pattern = re.compile(r"<@([A-Z0-9]+)>")

    for expr in expressions:
        text = expr.get("expression_text", "")
        for match in slack_pattern.finditer(text):
            sid = match.group(1)
            if sid.startswith(("D", "C", "G")):
                issues.append(ValidationIssue(
                    severity="warning",
                    rule_id="SLACK_MENTION_FORMAT",
                    workflow_id=wf_id,
                    node_id=expr.get("node_id"),
                    node_name=expr.get("node_name"),
                    title="Slack mention may not be a user ID",
                    details=f"Found <@{sid}> — IDs starting with {sid[0]} are typically "
                            f"{'DMs' if sid[0] == 'D' else 'channels' if sid[0] == 'C' else 'groups'}.",
                    suggestion=f"Use <@U...> format for Slack user mentions. "
                               f"Verify {sid} is actually a user ID.",
                ))

    return issues


def _check_missing_error_path(
    nodes: list[dict],
    connections: list[dict],
    graph: nx.DiGraph,
    wf_id: str,
) -> list[ValidationIssue]:
    """Rule: MISSING_ERROR_PATH — no error handler for send/production nodes."""
    issues: list[ValidationIssue] = []

    has_error_connections = set()
    for c in connections:
        if c.get("source_output_index", 0) > 0:
            has_error_connections.add(c["source_node_name"])

    error_node_names = {
        n["name"].lower() for n in nodes
        if "error" in n["name"].lower() or "alert" in n["name"].lower()
    }

    for node in nodes:
        node_type = node.get("type", "")
        node_name = node.get("name", "")

        is_send = node_type in SEND_NODE_TYPES
        is_db = "postgres" in node_type.lower() or "database" in node_type.lower()

        if is_send or is_db:
            if node_name not in has_error_connections:
                has_handler = False
                try:
                    for err_name in error_node_names:
                        if nx.has_path(graph, node_name, err_name) or nx.has_path(graph, err_name, node_name):
                            has_handler = True
                            break
                except Exception:
                    pass

                if not has_handler:
                    issues.append(ValidationIssue(
                        severity="warning",
                        rule_id="MISSING_ERROR_PATH",
                        workflow_id=wf_id,
                        node_id=node.get("id"),
                        node_name=node_name,
                        title="No error handling path detected",
                        details=f'Node "{node_name}" ({node_type}) sends data externally but has no error handler.',
                        suggestion="Add an error handler (e.g., Slack notification, log) on output index 1 or 2.",
                    ))

    return issues


def _check_message_send_without_log(
    nodes: list[dict],
    expressions: list[dict],
    wf_id: str,
    node_map: dict,
) -> list[ValidationIssue]:
    """Rule: MESSAGE_SEND_WITHOUT_LOG — sends message but doesn't log the send."""
    issues: list[ValidationIssue] = []

    has_send_nodes = any(
        n.get("type", "") in SEND_NODE_TYPES for n in nodes
    )
    if not has_send_nodes:
        return issues

    # Check if any expression references a logging table
    has_log_ref = False
    for expr in expressions:
        text = expr.get("expression_text", "")
        if "log" in text.lower() or "send_log" in text.lower():
            has_log_ref = True
            break

    for node in nodes:
        params_str = node.get("parameters_json", "{}")
        if isinstance(params_str, str) and ("log" in params_str.lower() or "send_log" in params_str.lower()):
            has_log_ref = True
            break

    if not has_log_ref:
        issues.append(ValidationIssue(
            severity="warning",
            rule_id="MESSAGE_SEND_WITHOUT_LOG",
            workflow_id=wf_id,
            title="Message send without logging",
            details="Workflow sends messages (Slack/HTTP/Email/SMS) but no reference to a send log was detected.",
            suggestion="Add a database or logging node to record the send (e.g., INSERT into a send_log table).",
        ))

    return issues


def _check_event_name(
    expressions: list[dict],
    wf_id: str,
    node_map: dict,
) -> list[ValidationIssue]:
    """Rule: EVENT_NAME_CHECK — check event names against allowlist."""
    issues: list[ValidationIssue] = []
    event_pattern = re.compile(r"['\"]((?:[a-z]+(?:_[a-z]+)*))['\"]")

    for expr in expressions:
        text = expr.get("expression_text", "")
        if "event" not in text.lower():
            continue
        for match in event_pattern.finditer(text):
            event = match.group(1)
            if event not in EVENT_ALLOWLIST and event not in (
                "event", "payload", "processed", "created_at",
            ):
                issues.append(ValidationIssue(
                    severity="info",
                    rule_id="EVENT_NAME_CHECK",
                    workflow_id=wf_id,
                    node_id=expr.get("node_id"),
                    node_name=expr.get("node_name"),
                    title="Unrecognized event name",
                    details=f'Event name "{event}" is not in the configured allowlist.',
                    suggestion=f'Add "{event}" to EVENT_ALLOWLIST if valid, or check for typos.',
                ))

    return issues


def _check_required_fields(
    expressions: list[dict],
    nodes: list[dict],
    wf_id: str,
    node_map: dict,
) -> list[ValidationIssue]:
    """Rule: REQUIRED_FIELD_MISSING — check for required fields based on workflow type."""
    issues: list[ValidationIssue] = []

    all_fields: set[str] = set()
    for expr in expressions:
        fields = _safe_json_list("referenced_fields", "referenced_fields_json", expr)
        all_fields.update(fields)

    node_names_lower = {n["name"].lower() for n in nodes}

    for field_set in REQUIRED_FIELD_SETS:
        keywords = field_set.get("keywords", [])
        if any(kw in " ".join(node_names_lower) for kw in keywords):
            required = field_set.get("fields", set())
            missing = required - all_fields
            for node in nodes:
                params_str = node.get("parameters_json", "{}")
                for field in list(missing):
                    if field in params_str:
                        missing.discard(field)
                        all_fields.add(field)
            for field in sorted(missing):
                issues.append(ValidationIssue(
                    severity="info",
                    rule_id="REQUIRED_FIELD_MISSING",
                    workflow_id=wf_id,
                    title=f"Workflow may be missing field: {field}",
                    details=f"Workflow with keywords {keywords} typically includes '{field}'.",
                    suggestion=f"Ensure '{field}' is available in the data flow if applicable.",
                ))

    return issues


def _check_stop_before_fallback(
    nodes: list[dict],
    connections: list[dict],
    graph: nx.DiGraph,
    wf_id: str,
) -> list[ValidationIssue]:
    """Rule: STOP_WORKFLOW_BEFORE_FALLBACK — Stop node before fallback branch."""
    issues: list[ValidationIssue] = []

    stop_nodes = [
        n for n in nodes
        if n["name"].lower() in STOP_NODE_NAMES
        or "stop" in n["name"].lower()
    ]

    fallback_names = {
        n["name"] for n in nodes
        if "fallback" in n["name"].lower()
        or "alternative" in n["name"].lower()
        or "backup" in n["name"].lower()
    }

    if not stop_nodes or not fallback_names:
        return issues

    for stop_node in stop_nodes:
        stop_name = stop_node["name"]
        for fb_name in fallback_names:
            try:
                if nx.has_path(graph, stop_name, fb_name):
                    issues.append(ValidationIssue(
                        severity="warning",
                        rule_id="STOP_WORKFLOW_BEFORE_FALLBACK",
                        workflow_id=wf_id,
                        node_id=stop_node.get("id"),
                        node_name=stop_name,
                        title="Stop node before fallback branch",
                        details=f'Node "{stop_name}" may block fallback branch "{fb_name}".',
                        suggestion="Move the Stop node after the fallback branch, "
                                   "or remove it if the fallback should still execute.",
                    ))
            except Exception:
                pass

    return issues
