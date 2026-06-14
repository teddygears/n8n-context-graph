"""Tests for the n8n Context Graph tool."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

import pytest

from nao.models import (
    ParsedWorkflow,
    WorkflowInfo,
    ParsedNode,
    ParsedConnection,
    ParsedExpression,
    ValidationIssue,
)
from nao.parsers import n8n as n8n_parser
from nao.parsers import sql as sql_parser
from nao.parsers import templates as template_parser
from nao.storage import Storage
from nao.indexer import index_paths
from nao.validators import n8n_rules
from nao.packet import generate_packet
from nao.diff import diff_workflows
from nao.helpers import truncate_list, build_omitted_notice, sort_issues_severity, BRIEF_BUDGET

FIXTURES = Path(__file__).parent / "fixtures"


# ===== Fixture helpers =====

def _load_fixture(name: str) -> dict:
    path = FIXTURES / name
    return json.loads(path.read_text())


# ===== Test: Indexing =====

def test_indexes_workflow_nodes():
    """Verify that parsing extracts all nodes from a workflow JSON."""
    parsed = n8n_parser.parse_workflow_json(FIXTURES / "simple_workflow.json")
    assert parsed is not None
    assert len(parsed.nodes) == 3
    node_names = {n.name for n in parsed.nodes}
    assert "Webhook" in node_names
    assert "Set Fields" in node_names
    assert "Post to Slack" in node_names


def test_indexes_connections():
    """Verify that parsing extracts all connections."""
    parsed = n8n_parser.parse_workflow_json(FIXTURES / "simple_workflow.json")
    assert parsed is not None
    assert len(parsed.connections) == 2
    # Webhook -> Set Fields, Set Fields -> Post to Slack
    conn_pairs = {(c.source_node_name, c.target_node_name) for c in parsed.connections}
    assert ("Webhook", "Set Fields") in conn_pairs
    assert ("Set Fields", "Post to Slack") in conn_pairs


def test_extracts_expressions():
    """Verify that parsing extracts expressions from node parameters."""
    parsed = n8n_parser.parse_workflow_json(FIXTURES / "simple_workflow.json")
    assert parsed is not None
    assert len(parsed.expressions) >= 1
    # The Set node shouldn't have expressions, but Post to Slack has = $json.message
    slack_exprs = [e for e in parsed.expressions if e.node_name == "Post to Slack"]
    assert len(slack_exprs) >= 1
    assert "message" in slack_exprs[0].referenced_fields


# ===== Test: Validation =====

def test_detects_broken_node_reference():
    """BROKEN_NODE_REFERENCE: expression references a node that doesn't exist."""
    parsed = n8n_parser.parse_workflow_json(FIXTURES / "broken_node_reference.json")
    assert parsed is not None

    workflow_data = {
        "id": parsed.workflow.id,
        "name": parsed.workflow.name,
        "nodes": [n.model_dump() for n in parsed.nodes],
        "connections": [c.model_dump() for c in parsed.connections],
        "expressions": [e.model_dump() for e in parsed.expressions],
    }

    issues = n8n_rules.run_all_validators(workflow_data)
    broken_refs = [i for i in issues if i.rule_id == "BROKEN_NODE_REFERENCE"]
    assert len(broken_refs) >= 1
    assert "Lookup Assigned Rep" in broken_refs[0].details


def test_detects_unreachable_reference():
    """UNREACHABLE_REFERENCED_NODE: referenced node is not upstream."""
    parsed = n8n_parser.parse_workflow_json(FIXTURES / "unreachable_reference.json")
    assert parsed is not None

    workflow_data = {
        "id": parsed.workflow.id,
        "name": parsed.workflow.name,
        "nodes": [n.model_dump() for n in parsed.nodes],
        "connections": [c.model_dump() for c in parsed.connections],
        "expressions": [e.model_dump() for e in parsed.expressions],
    }

    issues = n8n_rules.run_all_validators(workflow_data)
    unreachable = [i for i in issues if i.rule_id == "UNREACHABLE_REFERENCED_NODE"]
    # Build Message references Branch False, but Branch False is not upstream of Build Message
    assert len(unreachable) >= 1
    assert "Build Message" in unreachable[0].node_name or "Build Message" in unreachable[0].details


def test_detects_slack_bad_mention():
    """SLACK_MENTION_FORMAT: detect D/C/G-prefix IDs in <@...>."""
    parsed = n8n_parser.parse_workflow_json(FIXTURES / "slack_bad_mention.json")
    assert parsed is not None

    workflow_data = {
        "id": parsed.workflow.id,
        "name": parsed.workflow.name,
        "nodes": [n.model_dump() for n in parsed.nodes],
        "connections": [c.model_dump() for c in parsed.connections],
        "expressions": [e.model_dump() for e in parsed.expressions],
    }

    issues = n8n_rules.run_all_validators(workflow_data)
    slack_issues = [i for i in issues if i.rule_id == "SLACK_MENTION_FORMAT"]
    assert len(slack_issues) >= 3  # Three bad IDs: D0AJ3TLEVGX, C07M37NDL2K, G01234ABCDE


# ===== Test: SQL =====

def test_extracts_sql_tables():
    """Verify SQL parser extracts table and column names."""
    sql = (FIXTURES / "sample_schema.sql").read_text()
    refs = sql_parser.extract_sql_references(sql, source_kind="sql_file")

    table_names = {r.table_name for r in refs if r.table_name}
    assert "automation.phase1_lifecycle" in table_names
    assert "test_table" in table_names

    # Check columns
    col_names = {r.column_name for r in refs if r.column_name}
    assert "student_id" in col_names
    assert "user_id" in col_names


# ===== Test: Message Variables =====

def test_extracts_message_variables():
    """Verify template parser extracts variables from template files."""
    refs = template_parser.parse_template_file(FIXTURES / "templates.json")
    assert len(refs) > 0

    var_names = {r.variable_name for r in refs if r.variable_name}
    assert "student_name" in var_names
    assert "mentor_name" in var_names
    assert "trial_lesson_id" in var_names


# ===== Test: Debug Packet =====

def test_generates_debug_packet():
    """Verify packet generator produces valid markdown."""
    # Create a minimal set of inputs
    issues = [
        ValidationIssue(
            severity="error",
            rule_id="BROKEN_NODE_REFERENCE",
            node_name="Build Slack Message",
            title="Expression references missing node",
            details='References "Lookup Assigned Rep"',
        ),
    ]
    nodes = [
        {"name": "Webhook", "type": "n8n-nodes-base.webhook"},
        {"name": "Build Slack Message", "type": "n8n-nodes-base.code"},
        {"name": "Post Slack Alert", "type": "n8n-nodes-base.slack"},
    ]
    connections = [
        {"source_node_name": "Webhook", "target_node_name": "Build Slack Message"},
        {"source_node_name": "Build Slack Message", "target_node_name": "Post Slack Alert"},
    ]
    expressions = [
        {
            "node_name": "Build Slack Message",
            "expression_text": "$('Lookup Assigned Rep').item.json.sid",
        }
    ]

    packet = generate_packet(
        workflow_name="Sales Trial Booking Needed",
        task="Fix SID not passing in Slack alert",
        nodes=nodes,
        connections=connections,
        expressions=expressions,
        issues=issues,
    )

    assert "# LLM Debug Packet" in packet
    assert "Sales Trial Booking Needed" in packet
    assert "BROKEN_NODE_REFERENCE" in packet
    assert "Lookup Assigned Rep" in packet
    assert "## Task" in packet
    assert "## Relevant Nodes" in packet


# ===== Test: Secrets Redaction =====

def test_redacts_secrets():
    """Verify that secrets are redacted from stored parameters."""
    # Create a workflow with a secret in parameters
    data = {
        "name": "Secret Test",
        "id": "wf_secret_001",
        "nodes": [
            {
                "id": "node_sec_001",
                "name": "HTTP Request",
                "type": "n8n-nodes-base.httpRequest",
                "parameters": {
                    "url": "https://api.example.com",
                    "authentication": "genericCredentialType",
                    "options": {
                        "apiKey": "sk-abc123-secret-key-here",
                        "client_secret": "my-super-secret-value",
                    }
                },
            }
        ],
        "connections": {},
    }

    # Use the parser's redaction via _parse_workflow_data
    import tempfile
    f = tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False)
    json.dump(data, f)
    f.close()

    parsed = n8n_parser.parse_workflow_json(Path(f.name))
    assert parsed is not None

    params = json.loads(parsed.nodes[0].parameters_json)
    options = params.get("options", {})
    assert options.get("apiKey") == "[REDACTED]"
    assert options.get("client_secret") == "[REDACTED]"

    Path(f.name).unlink()


# ===== Test: Storage =====

def test_storage_roundtrip( tmp_path ):
    """Verify that workflow data can be stored and retrieved."""
    db_path = tmp_path / "test_index.db"
    store = Storage(db_path)
    store.init_db()

    parsed = n8n_parser.parse_workflow_json(FIXTURES / "simple_workflow.json")
    assert parsed is not None

    store.upsert_workflow(parsed)

    # Retrieve
    workflows = store.get_workflows()
    assert len(workflows) == 1
    assert workflows[0]["name"] == "Simple Test Workflow"

    nodes = store.get_nodes(parsed.workflow.id)
    assert len(nodes) == 3

    conns = store.get_connections(parsed.workflow.id)
    assert len(conns) == 2


# ===== Test: Indexer =====

def test_indexer_integration(tmp_path):
    """Verify the full indexer pipeline works end-to-end."""
    db_path = tmp_path / "test_index.db"
    store = Storage(db_path)
    store.init_db()

    result = index_paths(store, [str(FIXTURES)])
    assert result.workflows_indexed >= 1

    workflows = store.get_workflows()
    assert len(workflows) >= 1


# ===== Test: ParsedExpression from raw =====

def test_expression_extraction_from_code_node():
    """Verify expressions are extracted from Code node parameters."""
    parsed = n8n_parser.parse_workflow_json(FIXTURES / "broken_node_reference.json")
    assert parsed is not None

    build_exprs = [e for e in parsed.expressions if e.node_name == "Build Slack Message"]
    assert len(build_exprs) >= 1

    # Should have detected the referenced node name
    assert "Lookup Assigned Rep" in build_exprs[0].referenced_node_names

    # Should have detected referenced fields
    referenced_fields = set()
    for e in build_exprs:
        referenced_fields.update(e.referenced_fields)
    assert "sid" in referenced_fields
    assert "student_name" in referenced_fields


# ===== Test: Output Budget helpers =====

def test_budget_truncates_list():
    """Verify truncate_list respects max count."""
    items = [1, 2, 3, 4, 5]
    assert len(truncate_list(items, 3, "items")) == 3


def test_budget_no_truncate_when_under():
    """Verify truncate_list does not truncate within limit."""
    items = [1, 2, 3]
    assert truncate_list(items, 5, "items") is items


def test_budget_omitted_notice_built():
    """Verify build_omitted_notice generates correct text."""
    notice = build_omitted_notice(10, 3, 20, 5, 15, 8)
    assert "7 nodes" in notice
    assert "15 expressions" in notice
    assert "7 issues" in notice
    assert "Re-run with --max-*" in notice


def test_budget_empty_notice_when_no_omission():
    """Verify no notice when nothing is omitted."""
    notice = build_omitted_notice(3, 3, 5, 5, 8, 8)
    assert notice == ""


def test_sort_issues_by_severity():
    """Verify sort_issues_severity orders errors before warnings."""
    issues = [
        ValidationIssue(severity="warning", rule_id="W1", title="w1"),
        ValidationIssue(severity="error", rule_id="E1", title="e1"),
        ValidationIssue(severity="warning", rule_id="W2", title="w2"),
        ValidationIssue(severity="info", rule_id="I1", title="i1"),
    ]
    sorted_issues = sort_issues_severity(issues)
    assert [i.rule_id for i in sorted_issues] == ["E1", "W1", "W2", "I1"]


# ===== Test: Brief =====

def test_brief_generates_compact_output():
    """Verify brief produces smaller output than packet."""
    from nao.packet import generate_packet, generate_brief
    issues = [
        ValidationIssue(severity="error", rule_id="BROKEN_NODE_REFERENCE",
                        node_name="Build Slack Message",
                        title="Expression references missing node"),
    ]
    nodes = [
        {"name": "Webhook", "type": "n8n-nodes-base.webhook"},
        {"name": "Build Slack Message", "type": "n8n-nodes-base.code"},
        {"name": "Post Slack Alert", "type": "n8n-nodes-base.slack"},
    ]
    connections = [
        {"source_node_name": "Webhook", "target_node_name": "Build Slack Message"},
        {"source_node_name": "Build Slack Message", "target_node_name": "Post Slack Alert"},
    ]
    expressions = [
        {"node_name": "Build Slack Message", "expression_text": "$('Lookup Rep').item.json.sid"},
    ]

    pkt = generate_packet("Test", "task", nodes, connections, expressions, issues)
    bf = generate_brief("Test", "task", nodes, connections, expressions, issues)

    assert len(bf) < len(pkt)  # brief should be shorter
    assert "# LLM Brief" in bf
    assert "Relevant Nodes" in bf
    assert "Suggested Next Steps" in bf


def test_brief_includes_omitted_notice():
    """Verify brief appends omitted notice when truncated."""
    from nao.packet import generate_brief
    issues = [ValidationIssue(severity="error", rule_id=f"E{i}", title=str(i))
              for i in range(20)]
    nodes = [{"name": f"Node {i}", "type": "n8n-nodes-base.noOp"} for i in range(30)]
    connections = []

    bf = generate_brief("Test", "task", nodes, connections, [], issues,
                         budget=BRIEF_BUDGET)
    assert "Omitted:" in bf


# ===== Test: Budget-aware packet =====

def test_packet_respects_budget():
    """Verify packet truncates nodes/expressions/issues when budget is tight."""
    from nao.packet import generate_packet
    from nao.helpers import Budget
    issues = [ValidationIssue(severity="error", rule_id=f"E{i}", title=str(i))
              for i in range(30)]
    nodes = [{"name": f"Node {i}", "type": "n8n-nodes-base.noOp"} for i in range(50)]
    connections = []

    pkt = generate_packet("Test", "task", nodes, connections, [], issues,
                          budget=Budget(max_nodes=5, max_issues=5, max_expressions=3))
    assert "Omitted:" in pkt or "Omitted:" in pkt


# ===== Test: Patch-packet =====

def test_patch_packet_detects_added_removed_nodes():
    """Verify patch-packet detects added, removed, and renamed nodes."""
    from nao.packet import generate_patch_packet
    from pathlib import Path

    live = str(FIXTURES / "sales_booking_live.json")
    patch = str(FIXTURES / "sales_booking_patch.json")

    result = generate_patch_packet(live, patch, "Review refactor")

    assert "# Patch Review Packet" in result
    assert "Added:" in result or "added" in result.lower()
    assert "renamed" in result.lower() or "Lookup Rep" in result
    assert "Review Checklist" in result


def test_patch_packet_shows_risky_changes():
    """Verify patch-packet highlights risky changes first."""
    from nao.packet import generate_patch_packet

    live = str(FIXTURES / "sales_booking_live.json")
    patch = str(FIXTURES / "sales_booking_patch.json")

    result = generate_patch_packet(live, patch, "Review refactor")
    assert "Risky Changes" in result
    assert "renamed" in result.lower() or "renamed" in result


def test_patch_packet_includes_validation():
    """Verify patch-packet validates the patched workflow."""
    from nao.packet import generate_patch_packet

    live = str(FIXTURES / "sales_booking_live.json")
    patch = str(FIXTURES / "sales_booking_patch.json")

    result = generate_patch_packet(live, patch, "Review refactor")
    assert "Validation" in result


# ===== Test: Diff structured =====

def test_diff_workflows_structured():
    """Verify structured diff returns correct change data."""
    import json
    from nao.parsers import n8n as n8n_parser
    from nao.diff import diff_workflows_structured

    old_data = json.loads((FIXTURES / "sales_booking_live.json").read_text())
    new_data = json.loads((FIXTURES / "sales_booking_patch.json").read_text())

    old_parsed = n8n_parser._parse_workflow_data(old_data, str(FIXTURES / "sales_booking_live.json"))
    new_parsed = n8n_parser._parse_workflow_data(new_data, str(FIXTURES / "sales_booking_patch.json"))

    result = diff_workflows_structured(old_parsed, new_parsed)

    assert len(result["renamed"]) >= 1  # Lookup Assigned Rep -> Lookup Rep
    assert len(result["added"]) >= 1    # Log Send
    assert len(result["connections_added"]) >= 1
