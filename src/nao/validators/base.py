"""Base validator types and utilities."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from nao.models import ValidationIssue


class Validator(ABC):
    """Abstract base for all validators."""

    @abstractmethod
    def validate(self, workflow_data: dict[str, Any]) -> list[ValidationIssue]:
        """Run validation and return a list of issues."""
        ...


def node_name_from_id(workflow_data: dict, node_id: str) -> str | None:
    """Look up a node's name by its ID."""
    for node in workflow_data.get("nodes", []):
        if str(node.get("id", "")) == node_id:
            return str(node.get("name", ""))
    return None
