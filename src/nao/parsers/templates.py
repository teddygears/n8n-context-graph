"""Message template parser.

Extracts template variables, channels, and metadata from template files.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from nao.models import MessageReference, SQLReference

# Template variable patterns
TEMPLATE_VAR_PATTERN = re.compile(r"\{\{([^}]+)\}\}")
JS_TEMPLATE_VAR_PATTERN = re.compile(r"""['"]([a-z_]+(?:_[a-z_]+)*)['"]\s*[+:]""")

# Known channel names
KNOWN_CHANNELS = {"kakao", "sms", "email", "slack", "telegram", "push"}

# Common template variable names
KNOWN_TEMPLATE_VARS = {
    "student_name", "mentor_name", "lesson_time", "trial_lesson_id",
    "dashboard_url", "booking_url", "phone", "student_phone",
    "parent_phone", "mentor_phone", "date", "time", "location",
    "student_id", "user_id", "mentor_id", "tier", "tier_request",
    "funnel_stage", "match_source", "recipient", "channel",
}


def parse_template_file(path: Path) -> list[MessageReference]:
    """Parse a template file (JSON or text) for message references.

    Handles:
    - JSON template collections
    - Markdown/text template files with {{variable}} syntax
    """
    refs: list[MessageReference] = []
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return refs

    # Try as JSON
    try:
        data = json.loads(text)
        refs.extend(_parse_template_json(data, path))
    except json.JSONDecodeError:
        pass

    # Always check for template variables in raw text
    refs.extend(_parse_template_text(text, path))

    return refs


def _parse_template_json(
    data: Any, path: Path, source_kind: str = "template_file",
) -> list[MessageReference]:
    """Parse template references from JSON data."""
    refs: list[MessageReference] = []

    if isinstance(data, dict):
        # Single template or a collection
        tid = str(data.get("id", data.get("name", data.get("templateId", ""))))
        channel = _detect_channel(data)
        variables: list[str] = []

        # Check all string values for template variables
        _extract_vars_from_obj(data, variables)

        if "variables" in data and isinstance(data["variables"], list):
            variables.extend(data["variables"])
        elif "variables" in data and isinstance(data["variables"], dict):
            variables.extend(data["variables"].keys())

        if tid:
            for var in set(variables):
                refs.append(MessageReference(
                    id="", source_kind=source_kind,  # type: ignore
                    source_path=str(path),
                    template_id=tid,
                    channel=channel,
                    variable_name=var,
                    raw_text=json.dumps(data)[:200],
                ))

        # Recurse into nested dicts/lists
        for val in data.values():
            if isinstance(val, (dict, list)):
                refs.extend(_parse_template_json(val, path, source_kind))

    elif isinstance(data, list):
        for item in data:
            refs.extend(_parse_template_json(item, path, source_kind))

    return refs


def _parse_template_text(text: str, path: Path) -> list[MessageReference]:
    """Extract template variables from raw text."""
    refs: list[MessageReference] = []
    seen_vars: set[str] = set()

    for match in TEMPLATE_VAR_PATTERN.finditer(text):
        var = match.group(1).strip()
        if var in KNOWN_TEMPLATE_VARS or var not in seen_vars:
            # Also accept unknown vars found in template context
            seen_vars.add(var)
            refs.append(MessageReference(
                id="",
                source_kind="template_file",
                source_path=str(path),
                template_id=path.stem,
                variable_name=var,
                raw_text=match.group(0),
            ))

    return refs


def _detect_channel(data: dict[str, Any]) -> str | None:
    """Detect channel from template metadata."""
    for key in ("channel", "provider", "type"):
        val = data.get(key)
        if isinstance(val, str):
            val_lower = val.lower()
            if val_lower in KNOWN_CHANNELS:
                return val_lower
    return None


def _extract_vars_from_obj(obj: Any, vars_list: list[str]) -> None:
    """Recursively extract {{variable}} references from an object's string values."""
    if isinstance(obj, str):
        for match in TEMPLATE_VAR_PATTERN.finditer(obj):
            vars_list.append(match.group(1).strip())
    elif isinstance(obj, dict):
        for val in obj.values():
            _extract_vars_from_obj(val, vars_list)
    elif isinstance(obj, list):
        for item in obj:
            _extract_vars_from_obj(item, vars_list)
