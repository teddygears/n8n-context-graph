"""SQLite storage layer for the context graph index."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any

from nao.models import (
    ParsedConnection,
    ParsedExpression,
    ParsedNode,
    ParsedWorkflow,
    SQLReference,
    MessageReference,
    ValidationIssue,
)

CREATE_TABLES_SQL = """
CREATE TABLE IF NOT EXISTS workflows (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  file_path TEXT NOT NULL,
  active INTEGER,
  raw_json TEXT,
  indexed_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS nodes (
  id TEXT PRIMARY KEY,
  workflow_id TEXT NOT NULL,
  name TEXT NOT NULL,
  type TEXT,
  disabled INTEGER,
  parameters_json TEXT,
  raw_json TEXT,
  FOREIGN KEY(workflow_id) REFERENCES workflows(id)
);

CREATE TABLE IF NOT EXISTS connections (
  id TEXT PRIMARY KEY,
  workflow_id TEXT NOT NULL,
  source_node_id TEXT NOT NULL,
  source_node_name TEXT NOT NULL,
  target_node_id TEXT NOT NULL,
  target_node_name TEXT NOT NULL,
  connection_type TEXT,
  source_output_index INTEGER,
  target_input_index INTEGER
);

CREATE TABLE IF NOT EXISTS expressions (
  id TEXT PRIMARY KEY,
  workflow_id TEXT NOT NULL,
  node_id TEXT NOT NULL,
  node_name TEXT NOT NULL,
  expression_text TEXT NOT NULL,
  referenced_node_names_json TEXT,
  referenced_fields_json TEXT,
  referenced_ids_json TEXT
);

CREATE TABLE IF NOT EXISTS sql_references (
  id TEXT PRIMARY KEY,
  source_kind TEXT NOT NULL,
  source_path TEXT,
  workflow_id TEXT,
  node_id TEXT,
  table_name TEXT,
  column_name TEXT,
  operation TEXT,
  raw_sql TEXT
);

CREATE TABLE IF NOT EXISTS message_references (
  id TEXT PRIMARY KEY,
  source_kind TEXT NOT NULL,
  source_path TEXT,
  workflow_id TEXT,
  node_id TEXT,
  template_id TEXT,
  channel TEXT,
  variable_name TEXT,
  raw_text TEXT
);

CREATE TABLE IF NOT EXISTS validation_issues (
  id TEXT PRIMARY KEY,
  workflow_id TEXT,
  node_id TEXT,
  severity TEXT NOT NULL,
  rule_id TEXT NOT NULL,
  title TEXT NOT NULL,
  details TEXT,
  suggestion TEXT,
  created_at TEXT NOT NULL
);
"""


class Storage:
    """SQLite-backed storage for the context graph index."""

    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)
        self._conn: sqlite3.Connection | None = None

    @property
    def conn(self) -> sqlite3.Connection:
        if self._conn is None:
            self._conn = sqlite3.connect(str(self.db_path))
            self._conn.row_factory = sqlite3.Row
            self._conn.execute("PRAGMA journal_mode=WAL")
        return self._conn

    def init_db(self) -> None:
        """Create all tables if they don't exist."""
        self.conn.executescript(CREATE_TABLES_SQL)
        self.conn.commit()

    def clear_all(self) -> None:
        """Clear all data from the index."""
        tables = [
            "workflows", "nodes", "connections", "expressions",
            "sql_references", "message_references", "validation_issues",
        ]
        for table in tables:
            self.conn.execute(f"DELETE FROM {table}")
        self.conn.commit()

    def upsert_workflow(self, parsed: ParsedWorkflow) -> None:
        """Insert or replace a workflow and all its child records."""
        w = parsed.workflow
        now = datetime.now().isoformat()
        self.conn.execute(
            """INSERT OR REPLACE INTO workflows (id, name, file_path, active, raw_json, indexed_at)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (w.id, w.name, w.file_path, 1 if w.active else 0, w.raw_json, now),
        )
        # Remove old child records
        self.conn.execute("DELETE FROM nodes WHERE workflow_id = ?", (w.id,))
        self.conn.execute("DELETE FROM connections WHERE workflow_id = ?", (w.id,))
        self.conn.execute("DELETE FROM expressions WHERE workflow_id = ?", (w.id,))
        self.conn.execute("DELETE FROM validation_issues WHERE workflow_id = ?", (w.id,))

        # Insert nodes
        for node in parsed.nodes:
            self.conn.execute(
                """INSERT OR REPLACE INTO nodes
                   (id, workflow_id, name, type, disabled, parameters_json, raw_json)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (node.id, node.workflow_id, node.name, node.type,
                 1 if node.disabled else 0, node.parameters_json, node.raw_json),
            )

        # Insert connections
        for conn in parsed.connections:
            self.conn.execute(
                """INSERT OR REPLACE INTO connections
                   (id, workflow_id, source_node_id, source_node_name,
                    target_node_id, target_node_name, connection_type,
                    source_output_index, target_input_index)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (conn.id, conn.workflow_id, conn.source_node_id, conn.source_node_name,
                 conn.target_node_id, conn.target_node_name, conn.connection_type,
                 conn.source_output_index, conn.target_input_index),
            )

        # Insert expressions
        for expr in parsed.expressions:
            self.conn.execute(
                """INSERT OR REPLACE INTO expressions
                   (id, workflow_id, node_id, node_name, expression_text,
                    referenced_node_names_json, referenced_fields_json, referenced_ids_json)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (expr.id, expr.workflow_id, expr.node_id, expr.node_name,
                 expr.expression_text,
                 json.dumps(expr.referenced_node_names),
                 json.dumps(expr.referenced_fields),
                 json.dumps(expr.referenced_ids)),
            )

        # Insert SQL refs
        for s in parsed.sql_references:
            self.conn.execute(
                """INSERT OR REPLACE INTO sql_references
                   (id, source_kind, source_path, workflow_id, node_id,
                    table_name, column_name, operation, raw_sql)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (s.id, s.source_kind, s.source_path, s.workflow_id,
                 s.node_id, s.table_name, s.column_name, s.operation, s.raw_sql),
            )

        # Insert message refs
        for m in parsed.message_references:
            self.conn.execute(
                """INSERT OR REPLACE INTO message_references
                   (id, source_kind, source_path, workflow_id, node_id,
                    template_id, channel, variable_name, raw_text)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (m.id, m.source_kind, m.source_path, m.workflow_id,
                 m.node_id, m.template_id, m.channel, m.variable_name, m.raw_text),
            )

        self.conn.commit()

    def insert_validation_issues(self, issues: list[ValidationIssue]) -> None:
        """Insert validation issues into the index."""
        for issue in issues:
            self.conn.execute(
                """INSERT OR REPLACE INTO validation_issues
                   (id, workflow_id, node_id, severity, rule_id, title, details, suggestion, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (issue.rule_id + "_" + str(hash(issue.details))[-8:],
                 issue.workflow_id, issue.node_id, issue.severity,
                 issue.rule_id, issue.title, issue.details,
                 issue.suggestion, issue.created_at),
            )
        self.conn.commit()

    def get_workflows(self) -> list[dict[str, Any]]:
        """Return all indexed workflows."""
        rows = self.conn.execute(
            "SELECT id, name, file_path, active, indexed_at FROM workflows ORDER BY name"
        ).fetchall()
        return [dict(r) for r in rows]

    def get_workflow_by_name(self, name: str) -> dict[str, Any] | None:
        """Return a workflow by name."""
        row = self.conn.execute(
            "SELECT * FROM workflows WHERE name = ?", (name,)
        ).fetchone()
        return dict(row) if row else None

    def get_nodes(self, workflow_id: str) -> list[dict[str, Any]]:
        """Return all nodes for a workflow."""
        rows = self.conn.execute(
            "SELECT * FROM nodes WHERE workflow_id = ? ORDER BY name", (workflow_id,)
        ).fetchall()
        return [dict(r) for r in rows]

    def get_connections(self, workflow_id: str) -> list[dict[str, Any]]:
        """Return all connections for a workflow."""
        rows = self.conn.execute(
            "SELECT * FROM connections WHERE workflow_id = ?", (workflow_id,)
        ).fetchall()
        return [dict(r) for r in rows]

    def get_expressions(self, workflow_id: str) -> list[dict[str, Any]]:
        """Return all expressions for a workflow."""
        rows = self.conn.execute(
            "SELECT * FROM expressions WHERE workflow_id = ?", (workflow_id,)
        ).fetchall()
        return [dict(r) for r in rows]

    def get_sql_references(self, workflow_id: str | None = None) -> list[dict[str, Any]]:
        """Return SQL references, optionally filtered by workflow."""
        if workflow_id:
            rows = self.conn.execute(
                "SELECT * FROM sql_references WHERE workflow_id = ?", (workflow_id,)
            ).fetchall()
        else:
            rows = self.conn.execute("SELECT * FROM sql_references").fetchall()
        return [dict(r) for r in rows]

    def get_message_references(self, workflow_id: str | None = None) -> list[dict[str, Any]]:
        """Return message references, optionally filtered by workflow."""
        if workflow_id:
            rows = self.conn.execute(
                "SELECT * FROM message_references WHERE workflow_id = ?", (workflow_id,)
            ).fetchall()
        else:
            rows = self.conn.execute("SELECT * FROM message_references").fetchall()
        return [dict(r) for r in rows]

    def close(self) -> None:
        """Close the database connection."""
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def __enter__(self) -> "Storage":
        return self

    def __exit__(self, *args: Any) -> None:
        self.close()
