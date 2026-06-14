"""SQL parser for extracting table/column references from SQL text.

Uses regex extraction in v1 — not a full SQL parser.
"""

from __future__ import annotations

import re
from typing import Any

from nao.models import SQLReference

# Extract table names from FROM/JOIN/INSERT/UPDATE/DELETE
TABLE_PATTERN = re.compile(
    r"\b(?:FROM|JOIN|INTO|TABLE|UPDATE)\s+"
    r"(?:[a-zA-Z_][a-zA-Z0-9_]*\.)?"
    r"(?:'[^']*'|\"[^\"]*\"|[a-zA-Z_][a-zA-Z0-9_]*)",
    re.IGNORECASE,
)

# Extract schema-qualified table references — handle quoted identifiers
SCHEMA_TABLE_PATTERN = re.compile(
    r"(?:FROM|JOIN|INTO|TABLE|UPDATE)\s+"
    r"""(?:'[^']*'|"([^"]+)"|([a-zA-Z_][a-zA-Z0-9_]*))"""  # schema (may be quoted)
    r"""\.(?:"([^"]+)"|([a-zA-Z_][a-zA-Z0-9_]*))""",  # table (may be quoted)
    re.IGNORECASE | re.VERBOSE,
)

# Extract selected columns after SELECT
SELECT_COLUMNS_PATTERN = re.compile(
    r"SELECT\s+(.+?)\s+FROM",
    re.IGNORECASE | re.DOTALL,
)

# Extract columns in SET clauses
SET_COLUMN_PATTERN = re.compile(
    r"SET\s+([a-zA-Z_][a-zA-Z0-9_]*)\s*=",
    re.IGNORECASE,
)

# Extract columns in INSERT column lists
INSERT_COLUMNS_PATTERN = re.compile(
    r"INSERT\s+INTO\s+(?:\w+\.)?(?:\"[^\"]+\"|\w+)\s*\(([^)]+)\)",
    re.IGNORECASE,
)

# Extract WHERE clause field references
WHERE_FIELD_PATTERN = re.compile(
    r"\b([a-zA-Z_][a-zA-Z0-9_]*)\s*(?:=|!=|<>|>|<|>=|<=|IS|IN|LIKE|BETWEEN)",
    re.IGNORECASE,
)

# Extract string literals that look like event names
EVENT_LITERAL_PATTERN = re.compile(r"""['"]((?:[a-z]+(?:_[a-z]+)*))['"]""")

# Known event name patterns
KNOWN_EVENTS = {
    "questionnaire_completed", "consultation_scheduled", "consultation_booked",
    "mentor_match", "mentor_match_chosen", "trial_reminder", "trial_reminder_6h",
    "trial_reminder_24h", "trial_completed", "conversion_offer_sent",
}

# Known table names
KNOWN_TABLES = {
    "automation.phase1_lifecycle", "automation.message_send_log",
    'public."EventOutbox"', 'public."DimCoupons"', 'public."Mentors"',
    'public."Lessons"', 'public."CallQueues"',
    "phase1_lifecycle", "message_send_log",
    "EventOutbox", "DimCoupons", "Mentors", "Lessons", "CallQueues",
}


def extract_sql_references(
    sql: str,
    source_kind: str = "sql_file",
    source_path: str | None = None,
) -> list[SQLReference]:
    """Extract table and column references from SQL text using regex.

    Args:
        sql: The SQL text to analyze.
        source_kind: 'sql_file', 'node', or 'inline'.
        source_path: Optional file path for source tracking.

    Returns:
        List of SQLReference objects.
    """
    refs: list[SQLReference] = []
    seen: set[str] = set()

    # Extract schema-qualified table names
    for match in SCHEMA_TABLE_PATTERN.finditer(sql):
        schema = match.group(1) or match.group(2) or ""
        table = match.group(3) or match.group(4) or ""
        if not table:
            continue
        full_name = f"{schema}.{table}" if schema else table
        if full_name not in seen:
            seen.add(full_name)
            refs.append(SQLReference(
                id="",
                source_kind=source_kind,  # type: ignore
                source_path=source_path,
                table_name=full_name,
                operation="referenced",
                raw_sql=sql[:200],
            ))

    # Extract simple table names
    for match in TABLE_PATTERN.finditer(sql):
        keyword = match.group(0).split()[0].upper()  # FROM, JOIN, etc.
        table_raw = match.group(0).split(None, 1)[1] if " " in match.group(0) else ""
        table = table_raw.strip("'\"")
        if table and table not in seen:
            seen.add(table)
            op = _keyword_to_operation(keyword)
            refs.append(SQLReference(
                id="",
                source_kind=source_kind,  # type: ignore
                source_path=source_path,
                table_name=table,
                column_name=None,
                operation=op,
                raw_sql=sql[:200],
            ))

    # Extract SELECT columns
    select_match = SELECT_COLUMNS_PATTERN.search(sql)
    if select_match:
        cols_text = select_match.group(1)
        cols = [c.strip().split(" as ")[0].strip() for c in cols_text.split(",")]
        for col in cols:
            col = col.strip().strip('"')
            # Skip functions and expressions
            if col and not any(c in col for c in ("(", ")", "CASE", "COUNT", "SUM", "AVG", "MIN", "MAX")):
                if col not in seen:
                    seen.add(col)
                    refs.append(SQLReference(
                        id="",
                        source_kind=source_kind,  # type: ignore
                        source_path=source_path,
                        table_name=None,
                        column_name=col,
                        operation="select",
                        raw_sql=sql[:200],
                    ))

    # Extract SET columns (UPDATE)
    for match in SET_COLUMN_PATTERN.finditer(sql):
        col = match.group(1)
        if col not in seen:
            seen.add(col)
            refs.append(SQLReference(
                id="",
                source_kind=source_kind,  # type: ignore
                source_path=source_path,
                table_name=None,
                column_name=col,
                operation="update",
                raw_sql=sql[:200],
            ))

    # Extract INSERT columns
    insert_match = INSERT_COLUMNS_PATTERN.search(sql)
    if insert_match:
        cols_text = insert_match.group(1)
        cols = [c.strip().strip('"') for c in cols_text.split(",")]
        for col in cols:
            if col not in seen:
                seen.add(col)
                refs.append(SQLReference(
                    id="",
                    source_kind=source_kind,  # type: ignore
                    source_path=source_path,
                    table_name=None,
                    column_name=col,
                    operation="insert",
                    raw_sql=sql[:200],
                ))

    return refs


def _keyword_to_operation(keyword: str) -> str:
    mapping = {
        "FROM": "select",
        "JOIN": "join",
        "INTO": "insert",
        "TABLE": "referenced",
        "UPDATE": "update",
    }
    return mapping.get(keyword, "referenced")
