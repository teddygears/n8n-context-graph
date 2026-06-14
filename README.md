# n8n Context Graph

A CLI tool that indexes n8n workflow JSON files, SQL schemas, and message templates
into a searchable context graph, then validates them against configurable rules.

Reduces LLM token usage by producing compact, task-specific debug packets
instead of requiring full workflow JSON or large context files.

## Install

```bash
git clone <your-repo-url>
cd n8n-context-graph
uv venv
source .venv/bin/activate
uv pip install -e .
```

## Quick Start

```bash
# Index your n8n workflows and supporting files
nao index ./workflows ./schemas ./templates

# List all indexed workflows
nao list

# Show full details of a workflow
nao show "Workflow Name"

# Validate a workflow against built-in rules
nao check "Workflow Name"

# Validate all indexed workflows
nao check all
```

## Usage

### Indexing

```
nao index ./workflows ./schemas ./templates ./context
```

Supports n8n workflow JSON (`.json`), SQL schemas (`.sql`), template files (`.csv`, `.json`),
and Markdown context files (`.md`, `.mdx`).

### Tracing

Find where a field, node, or value is used across all workflows:

```bash
# Trace a field name across all workflows
nao trace --field user_id

# Trace a node name
nao trace --node "Build Message"

# Trace an event name
nao trace --event trial_completed

# Trace a table name
nao trace --table users

# Trace a template ID
nao trace --template KA01TP...
```

### Validation

Built-in validation rules:

| Rule | Severity | What it checks |
|---|---|---|
| `BROKEN_NODE_REFERENCE` | error | Expression references a node that doesn't exist |
| `UNREACHABLE_REFERENCED_NODE` | warning | Referenced node is not upstream in the execution path |
| `POSSIBLE_BRANCH_EXECUTION_GAP` | warning | Nodes on different branches of an IF/Switch |
| `SLACK_MENTION_FORMAT` | warning | `<@...>` mentions that may not be user IDs |
| `MISSING_ERROR_PATH` | warning | Send/DB nodes without error handlers |
| `MESSAGE_SEND_WITHOUT_LOG` | warning | Message sent without durable logging |
| `STOP_WORKFLOW_BEFORE_FALLBACK` | warning | Stop node blocks a fallback branch |

### Debug Packets

Generate compact LLM-ready debug packets:

```bash
nao packet -w "Workflow Name" -t "investigate missing sends"
nao brief -w "Workflow Name" -t "quick context overview"
```

### Patch Review

Compare live vs patched workflow JSON:

```bash
nao patch-packet --live live.json --patch patch.json -t "review changes"
nao diff old.json new.json
```

### Packet Budget

Control packet size with budget options:

```bash
nao packet -w "Workflow Name" -t "debug" \
  --max-nodes 30 \
  --max-expressions 15 \
  --max-issues 20 \
  --max-lines 100 \
  --max-chars 8000
```

## Configuration

Validation rules are configurable via the `n8n_rules` module constants:

- `REQUIRED_FIELD_SETS` — define keyword-matched required field checks
- `EVENT_ALLOWLIST` — known event names for event name validation
- `PROJECT_RULES` — project-specific rules included in every debug packet

Customize by importing and overriding before calling:

```python
from nao.validators import n8n_rules

n8n_rules.EVENT_ALLOWLIST = {"user_created", "order_placed", "email_sent"}
n8n_rules.PROJECT_RULES = ["Always log sends to send_log table."]
```

## Project Structure

```
src/nao/
├── __init__.py
├── cli.py          # CLI entry point (typer)
├── diff.py         # Workflow JSON diffing
├── helpers.py      # Budget, truncation, sorting
├── indexer.py      # File indexing orchestrator
├── models.py       # Pydantic models
├── packet.py       # LLM debug packet generator
├── storage.py      # SQLite storage (FTS5)
├── parsers/
│   ├── n8n.py      # Workflow JSON parser
│   ├── sql.py      # SQL schema parser
│   └── templates.py# Message template parser
└── validators/
    ├── base.py     # Validator base classes
    └── n8n_rules.py# Built-in validation rules
```

## Credits

Built for n8n automation workflows. CLI design inspired by n8n's developer experience.
