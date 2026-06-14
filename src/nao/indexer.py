"""Indexer: orchestrates parsing of workflows, SQL, templates, and context files.

Walks input directories, dispatches to the appropriate parser,
and stores results in the SQLite index.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from nao.models import (
    IndexResult,
    MessageReference,
    ParsedWorkflow,
    SQLReference,
)
from nao.parsers import n8n as n8n_parser
from nao.parsers import sql as sql_parser
from nao.parsers import templates as template_parser
from nao.storage import Storage


def index_paths(
    storage: Storage,
    paths: list[str],
    redact_secrets: bool = True,
) -> IndexResult:
    """Walk input paths, parse all recognized files, and store results.

    Args:
        storage: Initialized Storage instance.
        paths: List of file or directory paths to index.
        redact_secrets: Whether to redact secrets in stored workflow JSON.

    Returns:
        IndexResult with counts of indexed artifacts.
    """
    result = IndexResult()

    workflow_files: list[Path] = []
    sql_files: list[Path] = []
    template_files: list[Path] = []
    context_files: list[Path] = []

    for path_str in paths:
        p = Path(path_str).expanduser().resolve()
        if not p.exists():
            result.errors.append(f"Path does not exist: {path_str}")
            continue

        if p.is_file():
            _categorize_file(p, workflow_files, sql_files, template_files, context_files)
        elif p.is_dir():
            for f in sorted(p.rglob("*")):
                if f.is_file() and not f.name.startswith("."):
                    _categorize_file(f, workflow_files, sql_files, template_files, context_files)

    # Index workflow files
    for wf_path in workflow_files:
        try:
            parsed = n8n_parser.parse_workflow_json(wf_path)
            if parsed is None:
                result.errors.append(f"Failed to parse workflow: {wf_path}")
                continue

            storage.upsert_workflow(parsed)
            result.workflows_indexed += 1
            result.nodes_indexed += len(parsed.nodes)
            result.connections_indexed += len(parsed.connections)
            result.expressions_indexed += len(parsed.expressions)
        except Exception as e:
            result.errors.append(f"Error indexing {wf_path}: {e}")

    # Index SQL files
    for sql_path in sql_files:
        try:
            text = sql_path.read_text(encoding="utf-8")
            refs = sql_parser.extract_sql_references(
                text,
                source_kind="sql_file",
                source_path=str(sql_path),
            )
            for ref in refs:
                ref.id = _make_id()
                _store_sql_ref(storage, ref)
            result.sql_references += len(refs)
        except Exception as e:
            result.errors.append(f"Error indexing SQL {sql_path}: {e}")

    # Index template files
    for tmpl_path in template_files:
        try:
            refs = template_parser.parse_template_file(tmpl_path)
            for ref in refs:
                ref.id = _make_id()
                _store_msg_ref(storage, ref)
            result.message_references += len(refs)
        except Exception as e:
            result.errors.append(f"Error indexing templates {tmpl_path}: {e}")

    # Index context files (Markdown) for message variables
    for ctx_path in context_files:
        try:
            text = ctx_path.read_text(encoding="utf-8")
            refs = template_parser._parse_template_text(text, ctx_path)
            for ref in refs:
                ref.id = _make_id()
                _store_msg_ref(storage, ref)
            result.message_references += len(refs)
        except Exception as e:
            result.errors.append(f"Error indexing context {ctx_path}: {e}")

    storage.conn.commit()
    return result


def _categorize_file(
    f: Path,
    workflow_files: list[Path],
    sql_files: list[Path],
    template_files: list[Path],
    context_files: list[Path],
) -> None:
    """Route a file to the appropriate list based on extension and content."""
    ext = f.suffix.lower()
    if ext == ".json":
        # Check if it looks like an n8n workflow (has "nodes" key)
        try:
            content = f.read_text(encoding="utf-8", errors="ignore")[:2000]
            if '"nodes"' in content or ('"name"' in content and '"connections"' in content[:1000]):
                workflow_files.append(f)
                return
        except Exception:
            pass
        # Fallback: treat as template JSON
        template_files.append(f)
    elif ext == ".sql":
        sql_files.append(f)
    elif ext in (".md", ".txt"):
        context_files.append(f)
    elif ext == ".csv":
        context_files.append(f)


def _store_sql_ref(storage: Storage, ref: SQLReference) -> None:
    """Store a single SQL reference."""
    storage.conn.execute(
        """INSERT OR REPLACE INTO sql_references
           (id, source_kind, source_path, workflow_id, node_id,
            table_name, column_name, operation, raw_sql)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (ref.id, ref.source_kind, ref.source_path, ref.workflow_id,
         ref.node_id, ref.table_name, ref.column_name, ref.operation, ref.raw_sql),
    )


def _store_msg_ref(storage: Storage, ref: MessageReference) -> None:
    """Store a single message reference."""
    storage.conn.execute(
        """INSERT OR REPLACE INTO message_references
           (id, source_kind, source_path, workflow_id, node_id,
            template_id, channel, variable_name, raw_text)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (ref.id, ref.source_kind, ref.source_path, ref.workflow_id,
         ref.node_id, ref.template_id, ref.channel, ref.variable_name, ref.raw_text),
    )


def _make_id() -> str:
    import uuid
    return uuid.uuid4().hex[:16]
