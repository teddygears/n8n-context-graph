"""Pydantic models for the n8n context graph."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


class WorkflowInfo(BaseModel):
    """Top-level workflow metadata."""
    id: str = ""
    name: str
    file_path: str
    active: bool | None = None
    tags: list[str] = Field(default_factory=list)
    created_at: str | None = None
    updated_at: str | None = None
    raw_json: str | None = None


class NodePosition(BaseModel):
    """Node position in the n8n canvas."""
    x: float = 0
    y: float = 0


class ParsedNode(BaseModel):
    """A single node extracted from an n8n workflow."""
    id: str
    workflow_id: str
    name: str
    type: str
    type_version: int | float | None = None
    position: NodePosition | None = None
    disabled: bool = False
    retry_on_fail: bool | None = None
    continue_on_fail: bool | None = None
    credentials: list[str] = Field(default_factory=list)
    parameters_json: str = "{}"
    raw_json: str = "{}"


class ParsedConnection(BaseModel):
    """A directed connection between two nodes."""
    id: str
    workflow_id: str
    source_node_id: str
    source_node_name: str
    target_node_id: str
    target_node_name: str
    connection_type: str = "main"
    source_output_index: int = 0
    target_input_index: int = 0


class ParsedExpression(BaseModel):
    """An n8n expression found in a node's parameters."""
    id: str
    workflow_id: str
    node_id: str
    node_name: str
    expression_text: str
    referenced_node_names: list[str] = Field(default_factory=list)
    referenced_fields: list[str] = Field(default_factory=list)
    referenced_ids: list[str] = Field(default_factory=list)
    node_type: str = ""


class SQLReference(BaseModel):
    """A SQL table/column reference found in SQL text or a node."""
    id: str
    source_kind: Literal["sql_file", "node", "inline"]
    source_path: str | None = None
    workflow_id: str | None = None
    node_id: str | None = None
    table_name: str | None = None
    column_name: str | None = None
    operation: str | None = None
    raw_sql: str | None = None


class MessageReference(BaseModel):
    """A message template variable or reference."""
    id: str
    source_kind: Literal["template_file", "node", "inline"]
    source_path: str | None = None
    workflow_id: str | None = None
    node_id: str | None = None
    template_id: str | None = None
    channel: str | None = None
    variable_name: str | None = None
    raw_text: str | None = None


class ValidationIssue(BaseModel):
    """A single validation issue found during checking."""
    severity: Literal["error", "warning", "info"]
    rule_id: str
    workflow_id: str | None = None
    node_id: str | None = None
    node_name: str | None = None
    title: str
    details: str = ""
    suggestion: str | None = None
    created_at: str = Field(default_factory=lambda: datetime.now().isoformat())


class ParsedWorkflow(BaseModel):
    """Complete parsed representation of one workflow."""
    workflow: WorkflowInfo
    nodes: list[ParsedNode] = Field(default_factory=list)
    connections: list[ParsedConnection] = Field(default_factory=list)
    expressions: list[ParsedExpression] = Field(default_factory=list)
    sql_references: list[SQLReference] = Field(default_factory=list)
    message_references: list[MessageReference] = Field(default_factory=list)


class IndexResult(BaseModel):
    """Result of indexing one or more files."""
    workflows_indexed: int = 0
    nodes_indexed: int = 0
    connections_indexed: int = 0
    expressions_indexed: int = 0
    sql_references: int = 0
    message_references: int = 0
    errors: list[str] = Field(default_factory=list)


class CheckResult(BaseModel):
    """Result of checking a workflow."""
    workflow_name: str
    total_nodes: int = 0
    total_connections: int = 0
    total_expressions: int = 0
    total_sql_references: int = 0
    total_message_variables: int = 0
    issues: list[ValidationIssue] = Field(default_factory=list)

    @property
    def error_count(self) -> int:
        return sum(1 for i in self.issues if i.severity == "error")

    @property
    def warning_count(self) -> int:
        return sum(1 for i in self.issues if i.severity == "warning")
