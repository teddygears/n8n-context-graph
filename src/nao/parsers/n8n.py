"""n8n workflow JSON parser.

Extracts nodes, connections, expressions, and references from n8n workflow JSON exports.
"""

from __future__ import annotations

import json
import re
import uuid
from pathlib import Path
from typing import Any

from nao.models import (
    MessageReference,
    NodePosition,
    ParsedConnection,
    ParsedExpression,
    ParsedNode,
    ParsedWorkflow,
    WorkflowInfo,
)

# Regex patterns for n8n expression types — separated by semantic role
# Patterns where group 1 = a referenced node name
NODE_EXPRESSION_PATTERNS = [
    # $('Node Name').item.json.field  or  $('Node Name').item.json.field.subfield
    re.compile(r"\$\(['\"]([^'\"]+)['\"]\)\.[a-zA-Z_][a-zA-Z0-9_.]*\.json\.([a-zA-Z_][a-zA-Z0-9_.]*)"),
    # $('Node Name').first().json.field
    re.compile(r"\$\(['\"]([^'\"]+)['\"]\)\.first\(\)\.json\.([a-zA-Z_][a-zA-Z0-9_.]*)"),
    # $('Node Name').all()
    re.compile(r"\$\(['\"]([^'\"]+)['\"]\)\.all\(\)"),
    # $node["Node Name"].json.field
    re.compile(r"""\$node\[["']([^"']+)["']\]\.json\.([a-zA-Z_][a-zA-Z0-9_.]*)"""),
]

# Patterns where group 1 = a field/property name (not a node)
FIELD_EXPRESSION_PATTERNS = [
    # $json.field
    re.compile(r"\$json\.([a-zA-Z_][a-zA-Z0-9_.]*)"),
    # $input.first().json.field
    re.compile(r"\$input\.first\(\)\.json\.([a-zA-Z_][a-zA-Z0-9_.]*)"),
    # $workflow.name
    re.compile(r"\$workflow\.([a-zA-Z_][a-zA-Z0-9_.]*)"),
    # $execution.id
    re.compile(r"\$execution\.([a-zA-Z_][a-zA-Z0-9_.]*)"),
]

SLACK_ID_PATTERN = re.compile(r"<@([A-Z0-9]+)>")
EVENT_NAME_PATTERN = re.compile(r"['\"]((?:[a-z_]+(?:_[a-z_]+)*))['\"]")
N8N_EXPRESSION_DETECT = re.compile(r"=\s*\$")

# Known common fields for detection
KNOWN_FIELDS = {
    "student_id", "user_id", "trial_lesson_id", "trial_scheduled_at",
    "trial_booked_at", "matched_mentor_id", "matched_mentor_name",
    "mentor_rank_pairs", "suggested_slots", "booking_requested_at",
    "booking_requested_slot", "conversion_offer_tier", "tier_request",
    "funnel_stage", "match_source", "recipient", "channel", "provider",
    "status", "message_preview", "provider_response", "event_name",
    "payload", "processed", "created_at", "updated_at", "validFrom", "validTo",
}

# Known table name patterns
KNOWN_TABLES = {
    "automation.phase1_lifecycle", "automation.message_send_log",
    'public."EventOutbox"', 'public."DimCoupons"', 'public."Mentors"',
    'public."Lessons"', 'public."CallQueues"',
    "phase1_lifecycle", "message_send_log",
    "EventOutbox", "DimCoupons", "Mentors", "Lessons", "CallQueues",
}

# Node types that send messages
SEND_NODE_TYPES = {
    "n8n-nodes-base.slack", "n8n-nodes-base.httpRequest",
    "n8n-nodes-base.emailSend", "n8n-nodes-base.telegram",
}

# Node types that do DB operations
DB_NODE_TYPES = {
    "n8n-nodes-base.postgres", "n8n-nodes-base.mySql",
    "n8n-nodes-base.microsoftSql",
}


def _make_id() -> str:
    return uuid.uuid4().hex[:16]


def _redact_secrets(obj: Any) -> Any:
    """Recursively redact known secret keys in JSON-like structures."""
    secret_keys = {
        "password", "apiKey", "api_key", "apikey", "secret",
        "token", "accessToken", "access_token", "refresh_token",
        "authorization", "cookie", "credential", "privateKey",
        "private_key", "client_secret", "tokenType",
    }
    if isinstance(obj, dict):
        return {
            k: (_redact_secrets(v) if k not in secret_keys else "[REDACTED]")
            for k, v in obj.items()
        }
    elif isinstance(obj, list):
        return [_redact_secrets(item) for item in obj]
    return obj


def parse_workflow_json(path: Path) -> ParsedWorkflow | None:
    """Parse a single n8n workflow JSON file.

    Returns a ParsedWorkflow or None if parsing fails.
    """
    try:
        raw = path.read_text(encoding="utf-8")
        data = json.loads(raw)
    except (json.JSONDecodeError, OSError) as e:
        return None

    return _parse_workflow_data(data, str(path), raw)


def _parse_workflow_data(
    data: dict[str, Any], file_path: str, raw_json: str | None = None,
) -> ParsedWorkflow:
    """Parse an n8n workflow dict into structured models."""
    # Workflow-level info
    wf_id = str(data.get("id", data.get("name", _make_id())))
    wf_name = data.get("name", "Unnamed Workflow")
    tags = [t.get("name", str(t)) for t in data.get("tags", []) if isinstance(t, dict)]
    if not tags and "tags" in data:
        tags = [str(t) for t in data["tags"]]

    workflow = WorkflowInfo(
        id=wf_id,
        name=wf_name,
        file_path=file_path,
        active=data.get("active", None),
        tags=tags,
        created_at=str(data.get("createdAt", "")),
        updated_at=str(data.get("updatedAt", "")),
        raw_json=raw_json,
    )

    nodes_raw: list[dict] = data.get("nodes", data.get("nodes", []))
    # Build node lookup by name
    node_map: dict[str, dict] = {}
    node_id_map: dict[str, str] = {}  # n8n_id -> name
    for n in nodes_raw:
        nid = str(n.get("id", _make_id()))
        name = str(n.get("name", "Unknown"))
        node_map[name] = n
        node_id_map[nid] = name

    # --- Extract nodes ---
    parsed_nodes: list[ParsedNode] = []
    for n in nodes_raw:
        nid = str(n.get("id", _make_id()))
        name = str(n.get("name", "Unknown"))
        pos_raw = n.get("position", {})
        if isinstance(pos_raw, dict):
            pos = NodePosition(x=float(pos_raw.get("x", 0)), y=float(pos_raw.get("y", 0)))
        else:
            pos = NodePosition()

        # Collect credential names (not values)
        creds: list[str] = []
        creds_raw = n.get("credentials", {})
        if isinstance(creds_raw, dict):
            for cname, cval in creds_raw.items():
                if isinstance(cval, dict):
                    creds.append(cname)
                elif isinstance(cval, str):
                    creds.append(cval)

        # Redact secrets from parameters
        params = _redact_secrets(n.get("parameters", {}))

        parsed_nodes.append(ParsedNode(
            id=nid,
            workflow_id=wf_id,
            name=name,
            type=str(n.get("type", "")),
            type_version=n.get("typeVersion"),
            position=pos,
            disabled=bool(n.get("disabled", False)),
            retry_on_fail=n.get("retryOnFail"),
            continue_on_fail=n.get("continueOnFail"),
            credentials=creds,
            parameters_json=json.dumps(params),
            raw_json=json.dumps(n),
        ))

    # --- Extract connections ---
    parsed_connections: list[ParsedConnection] = []
    connections_data: dict = data.get("connections", {})

    for src_name, conn_block in connections_data.items():
        if isinstance(conn_block, dict):
            connection_groups = conn_block.items()
        elif isinstance(conn_block, list):
            connection_groups = [("main", conn_block)]
        else:
            continue

        for connection_type, conn_list in connection_groups:
            if not isinstance(conn_list, list):
                continue
            for output_group_idx, group_list in enumerate(conn_list):
                if not isinstance(group_list, list):
                    continue
                for conn_entry in group_list:
                    if not isinstance(conn_entry, dict):
                        continue
                    tgt_name = str(conn_entry.get("node", ""))
                    src_idx = conn_entry.get("outputIndex", output_group_idx)
                    tgt_idx = conn_entry.get("inputIndex", conn_entry.get("index", 0))

                    src_nid = node_map.get(src_name, {}).get("id", src_name) if src_name in node_map else src_name
                    tgt_nid = node_map.get(tgt_name, {}).get("id", tgt_name) if tgt_name in node_map else tgt_name
                    # if node_map lookup fails, find by name
                    if src_name not in node_map:
                        for n_name, n_data in node_map.items():
                            if n_data.get("name") == src_name or n_name == src_name:
                                src_nid = str(n_data.get("id", src_name))
                                break

                    parsed_connections.append(ParsedConnection(
                        id=_make_id(),
                        workflow_id=wf_id,
                        source_node_id=src_nid,
                        source_node_name=src_name,
                        target_node_id=tgt_nid,
                        target_node_name=tgt_name,
                        connection_type=str(connection_type),
                        source_output_index=src_idx,
                        target_input_index=tgt_idx,
                    ))

    # --- Extract expressions from all node parameters ---
    parsed_expressions: list[ParsedExpression] = []
    for node in parsed_nodes:
        params = json.loads(node.parameters_json) if isinstance(node.parameters_json, str) else {}
        raw_node = json.loads(node.raw_json) if isinstance(node.raw_json, str) else {}

        # Walk all strings in parameters for expressions
        strings_to_check = _collect_string_values(params)

        # Also check the node's raw JSON for expressions in any nested strings
        strings_to_check.extend(_collect_string_values(raw_node))

        seen = set()
        for text in strings_to_check:
            if not N8N_EXPRESSION_DETECT.search(text):
                # Still check for Slack mentions in non-expression text
                if not _check_slack_mentions_in_text(text, node, wf_id, parsed_expressions, seen):
                    continue
            if text in seen:
                continue
            seen.add(text)

            ref_nodes: set[str] = set()
            ref_fields: set[str] = set()
            ref_ids: set[str] = set()

            # Check node patterns (group 1 = node name, group 2 = optional field)
            for pat in NODE_EXPRESSION_PATTERNS:
                for match in pat.finditer(text):
                    groups = match.groups()
                    if len(groups) >= 1:
                        ref_nodes.add(groups[0])
                    if len(groups) >= 2:
                        field = groups[1]
                        parts = field.split(".")
                        for p in parts:
                            if p not in ("item", "json", "first", "all", "params", "input"):
                                ref_fields.add(p)

            # Check field patterns (group 1 = field name)
            for pat in FIELD_EXPRESSION_PATTERNS:
                for match in pat.finditer(text):
                    field = match.group(1)
                    parts = field.split(".")
                    for p in parts:
                        if p not in ("item", "json", "first", "all", "params", "input"):
                            ref_fields.add(p)

            # Detect Slack IDs in expressions too
            for sid_match in SLACK_ID_PATTERN.finditer(text):
                ref_ids.add(sid_match.group(1))

            if ref_nodes or ref_fields or ref_ids:
                parsed_expressions.append(ParsedExpression(
                    id=_make_id(),
                    workflow_id=wf_id,
                    node_id=node.id,
                    node_name=node.name,
                    expression_text=text.strip(),
                    referenced_node_names=sorted(ref_nodes),
                    referenced_fields=sorted(ref_fields),
                    referenced_ids=sorted(ref_ids),
                    node_type=node.type,
                ))

    # --- Extract SQL references from node parameters ---
    sql_refs: list = []
    for node in parsed_nodes:
        params = json.loads(node.parameters_json)
        sql_text = _find_sql_in_params(params)
        if sql_text:
            refs = _extract_sql_references_inline(sql_text)
            for r in refs:
                sql_refs.append(r.model_copy(update={
                    "id": _make_id(),
                    "workflow_id": wf_id,
                    "node_id": node.id,
                }))

    # --- Extract template-like variables from parameters ---
    TEMPLATE_VAR_PATTERN_LOCAL = re.compile(r"\{\{([^}]+)\}\}")
    msg_refs: list = []
    for node in parsed_nodes:
        params = json.loads(node.parameters_json)
        texts = _collect_string_values(params)
        for text in texts:
            for match in TEMPLATE_VAR_PATTERN_LOCAL.finditer(text):
                var = match.group(1).strip()
                if var:
                    msg_refs.append(MessageReference(
                        id=_make_id(),
                        source_kind="node",
                        workflow_id=wf_id,
                        node_id=node.id,
                        variable_name=var,
                        raw_text=text[:200],
                    ))

    return ParsedWorkflow(
        workflow=workflow,
        nodes=parsed_nodes,
        connections=parsed_connections,
        expressions=parsed_expressions,
        sql_references=sql_refs,
        message_references=msg_refs,
    )


def _collect_string_values(obj: Any) -> list[str]:
    """Recursively collect all string values from a JSON-like structure."""
    strings: list[str] = []

    if isinstance(obj, str):
        strings.append(obj)
    elif isinstance(obj, dict):
        for val in obj.values():
            strings.extend(_collect_string_values(val))
    elif isinstance(obj, list):
        for item in obj:
            strings.extend(_collect_string_values(item))

    return strings


def _check_slack_mentions_in_text(
    text: str,
    node: ParsedNode,
    wf_id: str,
    parsed_expressions: list[ParsedExpression],
    seen: set[str],
) -> bool:
    """Check for Slack mention patterns in text that isn't an n8n expression.

    Returns True if a Slack mention was found and added to parsed_expressions.
    """
    slack_ids: set[str] = set()
    for sid_match in SLACK_ID_PATTERN.finditer(text):
        slack_ids.add(sid_match.group(1))

    if not slack_ids:
        return False

    if text in seen:
        return True
    seen.add(text)

    parsed_expressions.append(ParsedExpression(
        id=_make_id(),
        workflow_id=wf_id,
        node_id=node.id,
        node_name=node.name,
        expression_text=text.strip(),
        referenced_node_names=[],
        referenced_fields=[],
        referenced_ids=sorted(slack_ids),
        node_type=node.type,
    ))
    return True


def _find_sql_in_params(params: Any) -> str | None:
    """Search parameters for SQL queries (Postgres node)."""
    if isinstance(params, dict):
        # Common n8n Postgres node parameter keys
        for key in ("query", "sql", "operation", "values"):
            val = params.get(key)
            if isinstance(val, str) and len(val) > 20:
                # Check if it looks like SQL
                sql_indicators = re.compile(
                    r"\b(SELECT|INSERT|UPDATE|DELETE|CREATE|ALTER|DROP|WITH)\b",
                    re.IGNORECASE,
                )
                if sql_indicators.search(val):
                    return val
        # Recurse into nested params
        for val in params.values():
            result = _find_sql_in_params(val)
            if result:
                return result
    elif isinstance(params, list):
        for item in params:
            result = _find_sql_in_params(item)
            if result:
                return result
    return None


def _extract_sql_references_inline(sql: str) -> list:
    """Extract SQL references from inline SQL text."""
    from nao.parsers.sql import extract_sql_references
    return extract_sql_references(sql, source_kind="inline")


def extract_referenced_node_names(expression: str) -> list[str]:
    """Extract node names referenced in an expression string."""
    names: set[str] = set()
    for pat in NODE_EXPRESSION_PATTERNS:
        for match in pat.finditer(expression):
            names.add(match.group(1))
    return sorted(names)


def extract_referenced_fields(expression: str) -> list[str]:
    """Extract field names referenced in an expression string."""
    fields: set[str] = set()
    for pat in NODE_EXPRESSION_PATTERNS:
        for match in pat.finditer(expression):
            groups = match.groups()
            if len(groups) >= 2:
                field = groups[1]
                parts = field.split(".")
                for p in parts:
                    if p not in ("item", "json", "first", "all", "params", "input"):
                        fields.add(p)
    for pat in FIELD_EXPRESSION_PATTERNS:
        for match in pat.finditer(expression):
            field = match.group(1)
            parts = field.split(".")
            for p in parts:
                if p not in ("item", "json", "first", "all", "params", "input"):
                    fields.add(p)
    return sorted(fields)
