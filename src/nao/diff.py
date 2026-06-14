"""Workflow diff command.

Compares two n8n workflow JSON files and reports risky changes.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from nao.parsers import n8n as n8n_parser


def diff_workflows(old_path: Path, new_path: Path) -> str:
    """Compare two n8n workflow JSON files and produce a diff report.

    Args:
        old_path: Path to the old workflow JSON.
        new_path: Path to the new workflow JSON.

    Returns:
        Formatted diff report string.
    """
    try:
        old_data = json.loads(old_path.read_text(encoding="utf-8"))
        new_data = json.loads(new_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as e:
        return f"Error reading workflow files: {e}"

    old_parsed = n8n_parser._parse_workflow_data(old_data, str(old_path))
    new_parsed = n8n_parser._parse_workflow_data(new_data, str(new_path))

    return _generate_diff_report(old_parsed, new_parsed)


def diff_workflows_structured(old_parsed: Any, new_parsed: Any) -> dict:
    """Compare two parsed workflows and return a structured dict of changes.

    Returns:
        dict with keys: added, removed, renamed, changed_types,
                        connections_added, connections_removed,
                        risky_changes, info_changes, changed_expressions,
                        added_sends, removed_sends, added_db, removed_db
    """
    old_nodes_by_name = {n.name: n for n in old_parsed.nodes}
    new_nodes_by_name = {n.name: n for n in new_parsed.nodes}
    old_names = set(old_nodes_by_name.keys())
    new_names = set(new_nodes_by_name.keys())

    result: dict = {
        "added": [],
        "removed": [],
        "renamed": [],
        "changed_types": [],
        "connections_added": [],
        "connections_removed": [],
        "risky_changes": [],
        "info_changes": [],
        "changed_expressions": [],
        "added_sends": [],
        "removed_sends": [],
        "added_db": [],
        "removed_db": [],
    }

    send_types = {
        "n8n-nodes-base.slack", "n8n-nodes-base.httpRequest",
        "n8n-nodes-base.emailSend", "n8n-nodes-base.telegram",
    }
    db_types = {
        "n8n-nodes-base.postgres", "n8n-nodes-base.microsoftSql",
        "n8n-nodes-base.mySql",
    }

    added = new_names - old_names
    removed = old_names - new_names

    for name in sorted(added):
        node = new_nodes_by_name[name]
        result["added"].append({"name": name, "type": node.type})
        result["info_changes"].append(f"Added: {name} ({node.type})")

    for name in sorted(removed):
        node = old_nodes_by_name[name]
        refs = _find_expression_refs(name, new_parsed.expressions)
        entry = {"name": name, "type": node.type, "stale_refs": len(refs)}
        result["removed"].append(entry)
        if refs:
            result["risky_changes"].append(
                f"Node removed: \"{name}\" — Impact: {len(refs)} expressions still reference it."
            )

    # Renamed
    old_nid_map = {n.id: n for n in old_parsed.nodes}
    for new_name, new_node in new_nodes_by_name.items():
        old_node = old_nid_map.get(new_node.id)
        if old_node and old_node.name != new_name:
            refs = _find_expression_refs(old_node.name, new_parsed.expressions)
            entry = {"old_name": old_node.name, "new_name": new_name, "stale_refs": len(refs)}
            result["renamed"].append(entry)
            impact = f" — Impact: {len(refs)} expressions still reference old name." if refs else ""
            result["risky_changes"].append(
                f"Node renamed: \"{old_node.name}\" -> \"{new_name}\"{impact}"
            )

    # Changed types
    for common_name in old_names & new_names:
        old_node = old_nodes_by_name[common_name]
        new_node = new_nodes_by_name[common_name]
        if old_node.type != new_node.type:
            entry = {"name": common_name, "old_type": old_node.type, "new_type": new_node.type}
            result["changed_types"].append(entry)
            result["risky_changes"].append(
                f"Node type changed: \"{common_name}\" ({old_node.type} -> {new_node.type})"
            )

    # Connections
    old_conns = {(c.source_node_name, c.target_node_name, c.source_output_index, c.target_input_index)
                 for c in old_parsed.connections}
    new_conns = {(c.source_node_name, c.target_node_name, c.source_output_index, c.target_input_index)
                 for c in new_parsed.connections}
    for entry in sorted(new_conns - old_conns):
        result["connections_added"].append({"from": entry[0], "to": entry[1]})
        result["info_changes"].append(f"Connection added: \"{entry[0]}\" -> \"{entry[1]}\"")
    for entry in sorted(old_conns - new_conns):
        result["connections_removed"].append({"from": entry[0], "to": entry[1]})
        result["risky_changes"].append(f"Connection removed: \"{entry[0]}\" -> \"{entry[1]}\"")

    # Sends
    old_sends = {n.name for n in old_parsed.nodes if n.type in send_types}
    new_sends = {n.name for n in new_parsed.nodes if n.type in send_types}
    for name in sorted(new_sends - old_sends):
        result["added_sends"].append(name)
        result["info_changes"].append(f"Added external send: {name}")
    for name in sorted(old_sends - new_sends):
        result["removed_sends"].append(name)
        result["risky_changes"].append(f"Removed external send: {name}")

    # DB
    old_db = {n.name for n in old_parsed.nodes if n.type in db_types}
    new_db = {n.name for n in new_parsed.nodes if n.type in db_types}
    for name in sorted(new_db - old_db):
        result["added_db"].append(name)
        result["info_changes"].append(f"Added DB write: {name}")
    for name in sorted(old_db - new_db):
        result["removed_db"].append(name)
        result["risky_changes"].append(f"Removed DB write: {name}")

    # Changed expressions
    old_expr_map = _build_expression_map(old_parsed.expressions)
    new_expr_map = _build_expression_map(new_parsed.expressions)
    for node_name in sorted(set(list(old_expr_map.keys()) + list(new_expr_map.keys()))):
        old_text = old_expr_map.get(node_name, "")
        new_text = new_expr_map.get(node_name, "")
        if old_text and new_text and old_text != new_text:
            result["changed_expressions"].append({
                "node_name": node_name,
                "old": old_text[:100],
                "new": new_text[:100],
            })
        elif old_text and not new_text:
            result["info_changes"].append(f"Expression removed from node: {node_name}")
        elif not old_text and new_text:
            result["info_changes"].append(f"Expression added to node: {node_name}")

    return result


def _build_expression_map(expressions: list) -> dict[str, str]:
    """Build a node_name -> expression_text map for comparison."""
    result: dict[str, str] = {}
    for expr in expressions:
        result.setdefault(expr.node_name, "")
        if expr.expression_text:
            result[expr.node_name] = expr.expression_text
    return result


def _generate_diff_report(old_parsed: Any, new_parsed: Any) -> str:
    """Generate human-readable diff report."""
    lines: list[str] = []
    lines.append("# Workflow Diff Report")
    lines.append("")
    lines.append(f"Old: {old_parsed.workflow.name} ({old_parsed.workflow.file_path})")
    lines.append(f"New: {new_parsed.workflow.name} ({new_parsed.workflow.file_path})")
    lines.append("")

    # Build name maps
    old_nodes_by_name = {n.name: n for n in old_parsed.nodes}
    new_nodes_by_name = {n.name: n for n in new_parsed.nodes}
    old_names = set(old_nodes_by_name.keys())
    new_names = set(new_nodes_by_name.keys())

    risky_changes: list[str] = []
    info_changes: list[str] = []

    # --- Added nodes ---
    added = new_names - old_names
    if added:
        info_changes.append(f"### Added Nodes ({len(added)})")
        for name in sorted(added):
            node = new_nodes_by_name[name]
            info_changes.append(f"- Added: {name} ({node.type})")

    # --- Removed nodes ---
    removed = old_names - new_names
    if removed:
        info_changes.append(f"### Removed Nodes ({len(removed)})")
        for name in sorted(removed):
            node = old_nodes_by_name[name]
            info_changes.append(f"- Removed: {name} ({node.type})")
            # Check if any expressions reference this name
            refs = _find_expression_refs(name, new_parsed.expressions)
            if refs:
                risky_changes.append(
                    f"- **Node removed**: \"{name}\"\n"
                    f"  Impact: {len(refs)} expressions still reference this node."
                )

    # --- Renamed nodes ---
    old_nid_map = {n.id: n for n in old_parsed.nodes}
    for new_name, new_node in new_nodes_by_name.items():
        # Find nodes with same ID but different name
        old_node = old_nid_map.get(new_node.id)
        if old_node and old_node.name != new_name:
            refs = _find_expression_refs(old_node.name, new_parsed.expressions)
            risky_text = (
                f"- **Node renamed**: \"{old_node.name}\" -> \"{new_name}\"\n"
                f"  Type: {old_node.type}"
            )
            if refs:
                risky_text += f"\n  Impact: {len(refs)} expressions still reference \"{old_node.name}\""
            risky_changes.append(risky_text)

    # --- Changed node types ---
    for common_name in old_names & new_names:
        old_node = old_nodes_by_name[common_name]
        new_node = new_nodes_by_name[common_name]
        if old_node.type != new_node.type:
            risky_changes.append(
                f"- **Node type changed**: \"{common_name}\"\n"
                f"  Old: {old_node.type} -> New: {new_node.type}"
            )

    # --- Changed connections ---
    old_conns = {(c.source_node_name, c.target_node_name) for c in old_parsed.connections}
    new_conns = {(c.source_node_name, c.target_node_name) for c in new_parsed.connections}
    added_conns = new_conns - old_conns
    removed_conns = old_conns - new_conns

    for src, tgt in sorted(removed_conns):
        risky_changes.append(
            f"- **Removed connection**: \"{src}\" -> \"{tgt}\""
        )

    for src, tgt in sorted(added_conns):
        info_changes.append(f"- Added connection: \"{src}\" -> \"{tgt}\"")

    # --- Detect Stop nodes added before fallback ---
    for new_name, new_node in new_nodes_by_name.items():
        if "stop" in new_name.lower() and new_name not in old_nodes_by_name:
            # Check if it connects to something that looks like fallback
            for c in new_parsed.connections:
                if c.source_node_name == new_name and "fallback" in c.target_node_name.lower():
                    risky_changes.append(
                        f"- **Added Stop node** before fallback branch \"{c.target_node_name}\"\n"
                        f"  Impact: fallback may not execute"
                    )

    # --- Detect added/removed external sends ---
    send_types = {
        "n8n-nodes-base.slack", "n8n-nodes-base.httpRequest",
        "n8n-nodes-base.emailSend", "n8n-nodes-base.telegram",
    }
    old_sends = {n.name for n in old_parsed.nodes if n.type in send_types}
    new_sends = {n.name for n in new_parsed.nodes if n.type in send_types}
    added_sends = new_sends - old_sends
    removed_sends = old_sends - new_sends

    if added_sends:
        info_changes.append(f"### Added External Sends")
        for name in sorted(added_sends):
            info_changes.append(f"- {name}")
    if removed_sends:
        risky_changes.append(f"### Removed External Sends")
        for name in sorted(removed_sends):
            risky_changes.append(f"- {name}")

    # --- Detect DB write changes ---
    db_types = {
        "n8n-nodes-base.postgres", "n8n-nodes-base.microsoftSql",
        "n8n-nodes-base.mySql",
    }
    old_db = {n.name for n in old_parsed.nodes if n.type in db_types}
    new_db = {n.name for n in new_parsed.nodes if n.type in db_types}
    added_db = new_db - old_db
    removed_db = old_db - new_db
    if added_db:
        info_changes.append(f"### Added DB Writes")
        for name in sorted(added_db):
            info_changes.append(f"- {name}")
    if removed_db:
        risky_changes.append(f"### Removed DB Writes")
        for name in sorted(removed_db):
            risky_changes.append(f"- {name}")

    # --- Output ---
    if risky_changes:
        lines.append("## Risky Changes")
        for change in risky_changes:
            lines.append(change)
        lines.append("")

    if info_changes:
        lines.append("## Info Changes")
        for change in info_changes:
            lines.append(change)
        lines.append("")

    if not risky_changes and not info_changes:
        lines.append("No changes detected.")
        lines.append("")

    lines.append("---")
    lines.append(f"Summary: {len(added)} added, {len(removed)} removed, "
                 f"{len(added_conns)} connections added, {len(removed_conns)} connections removed, "
                 f"{len(risky_changes)} risky changes.")
    lines.append("")

    return "\n".join(lines)


def _find_expression_refs(node_name: str, expressions: list) -> list[str]:
    """Find expressions that reference a given node name."""
    found: list[str] = []
    for expr in expressions:
        if node_name in expr.referenced_node_names:
            found.append(expr.expression_text)
    return found
