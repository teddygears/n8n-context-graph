"""CLI for the n8n Context Graph tool.

Usage:
    nao init
    nao index ./workflows ./context ./schema
    nao list
    nao show "Workflow Name"
    nao check "Workflow Name"
    nao trace --field field_name
    nao packet -w "Workflow Name" -t "task description"
    nao brief -w "Workflow Name" -t "quick context"
    nao patch-packet --live live.json --patch patch.json -t "review"
    nao diff old.json new.json
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated, Optional

import typer
from rich.console import Console
from rich.table import Table
from rich.panel import Panel
from rich.syntax import Syntax

from nao import __version__
from nao.helpers import (
    Budget,
    DEFAULT_BUDGET,
    BRIEF_BUDGET,
    truncate_list,
    build_omitted_notice,
    sort_issues_severity,
)
from nao.indexer import index_paths
from nao.models import ValidationIssue
from nao.storage import Storage
from nao.diff import diff_workflows as do_diff
from nao.packet import generate_packet, generate_brief, generate_patch_packet
from nao.validators import n8n_rules

app = typer.Typer(
    name="nao",
    help="n8n Context Graph + Validator",
    no_args_is_help=True,
)
console = Console()

DEFAULT_DB_PATH = Path("~/.nao/index.db").expanduser()


def _get_storage() -> Storage:
    """Get a Storage instance for the default DB."""
    DEFAULT_DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    store = Storage(DEFAULT_DB_PATH)
    store.init_db()
    return store


def _budget_from_options(
    max_nodes: int | None = None,
    max_expressions: int | None = None,
    max_issues: int | None = None,
    max_lines: int | None = None,
    max_chars: int | None = None,
    base: Budget | None = None,
) -> Budget:
    """Build a Budget from CLI option overrides, falling back to defaults."""
    if base is None:
        base = DEFAULT_BUDGET
    return Budget(
        max_nodes=base.max_nodes if max_nodes is None else max_nodes,
        max_expressions=base.max_expressions if max_expressions is None else max_expressions,
        max_issues=base.max_issues if max_issues is None else max_issues,
        max_lines=base.max_lines if max_lines is None else max_lines,
        max_chars=base.max_chars if max_chars is None else max_chars,
    )


@app.command()
def init() -> None:
    """Initialize the local index database."""
    store = _get_storage()
    store.init_db()
    console.print(Panel.fit(
        f"[green]✓[/green] Initialized index at [bold]{DEFAULT_DB_PATH}[/bold]",
        title="nao init",
    ))


@app.command()
def index(
    paths: Annotated[list[str], typer.Argument(
        help="Files or directories to index (workflows/, context/, schema/, templates/, sql/)",
    )],
) -> None:
    """Index workflow JSON, SQL, templates, and context files."""
    if not paths:
        console.print("[red]Error:[/red] At least one path argument is required.")
        raise typer.Exit(1)

    store = _get_storage()
    result = index_paths(store, paths)

    console.print(Panel.fit(
        f"[green]✓[/green] Indexing complete\n\n"
        f"  Workflows indexed:  {result.workflows_indexed}\n"
        f"  Nodes indexed:      {result.nodes_indexed}\n"
        f"  Connections indexed: {result.connections_indexed}\n"
        f"  Expressions indexed: {result.expressions_indexed}\n"
        f"  SQL references:     {result.sql_references}\n"
        f"  Message variables:  {result.message_references}",
        title="nao index",
    ))

    if result.errors:
        console.print("\n[yellow]Errors:[/yellow]")
        for err in result.errors[:5]:
            console.print(f"  [red]✗[/red] {err}")
        if len(result.errors) > 5:
            console.print(f"  ... and {len(result.errors) - 5} more")


@app.command(name="list")
def list_workflows() -> None:
    """List indexed workflows."""
    store = _get_storage()
    all_workflows = store.get_workflows()

    if not all_workflows:
        console.print("[yellow]No workflows indexed yet. Run [bold]nao index[/bold] first.[/yellow]")
        return

    table = Table(title=f"Workflows ({len(all_workflows)})")
    table.add_column("Name", style="cyan")
    table.add_column("Active", justify="center")
    table.add_column("Indexed At", style="dim")
    table.add_column("Path", style="green")

    for wf in all_workflows:
        table.add_row(
            wf["name"],
            "✓" if wf["active"] else "✗",
            wf.get("indexed_at", ""),
            wf.get("file_path", ""),
        )

    console.print(table)


@app.command()
def show(
    workflow: Annotated[str, typer.Argument(help="Workflow name to show")],
    max_nodes: Annotated[Optional[int], typer.Option("--max-nodes", help="Max nodes to display")] = None,
    max_expressions: Annotated[Optional[int], typer.Option("--max-expressions", help="Max expressions to display")] = None,
    max_issues: Annotated[Optional[int], typer.Option("--max-issues", help="Max issues to display")] = None,
) -> None:
    """Show details of an indexed workflow."""
    store = _get_storage()
    wf = store.get_workflow_by_name(workflow)
    if not wf:
        console.print(f"[red]Workflow not found:[/red] {workflow}")
        raise typer.Exit(1)

    nodes = store.get_nodes(wf["id"])
    connections = store.get_connections(wf["id"])
    expressions = store.get_expressions(wf["id"])
    sql_refs = store.get_sql_references(wf["id"])
    msg_refs = store.get_message_references(wf["id"])

    budget = _budget_from_options(
        max_nodes=max_nodes,
        max_expressions=max_expressions,
        max_issues=max_issues,
        base=Budget(max_nodes=30, max_expressions=15, max_issues=20, max_lines=None, max_chars=None),
    )

    shown_nodes = truncate_list(nodes, budget.max_nodes, "nodes")
    shown_exprs = truncate_list(expressions, budget.max_expressions, "expressions")

    console.print(f"\n[bold cyan]Workflow:[/bold cyan] {wf['name']}")
    console.print(f"[dim]Path:[/dim] {wf['file_path']}")
    console.print(f"[dim]Active:[/dim] {'Yes' if wf.get('active') else 'No'}")
    console.print()

    console.print(f"[bold]Nodes:[/bold] {len(nodes)}")
    table = Table("Name", "Type", "Disabled")
    for n in shown_nodes:
        table.add_row(n["name"], n.get("type", ""), "✓" if n.get("disabled") else "")
    console.print(table)
    if len(shown_nodes) < len(nodes):
        console.print(f"  ... {len(nodes) - len(shown_nodes)} more nodes omitted. Use --max-nodes to expand.")

    if connections:
        console.print(f"\n[bold]Connections:[/bold] {len(connections)}")
        conn_table = Table("From", "→", "To", "OutIdx", "InIdx")
        for c in connections:
            conn_table.add_row(
                c["source_node_name"], "→", c["target_node_name"],
                str(c.get("source_output_index", 0)),
                str(c.get("target_input_index", 0)),
            )
        console.print(conn_table)

    if expressions:
        console.print(f"\n[bold]Expressions:[/bold] {len(expressions)}")
        for expr in shown_exprs:
            refs = json.loads(expr.get("referenced_node_names_json", "[]"))
            fields = json.loads(expr.get("referenced_fields_json", "[]"))
            console.print(f"  [dim]{expr['node_name']}:[/dim] {expr['expression_text'][:80]}...")
            if refs:
                console.print(f"    → Nodes: {', '.join(refs)}")
            if fields:
                console.print(f"    → Fields: {', '.join(fields)}")
        if len(shown_exprs) < len(expressions):
            console.print(f"  ... {len(expressions) - len(shown_exprs)} more expressions omitted. Use --max-expressions to expand.")

    if sql_refs:
        console.print(f"\n[bold]SQL References:[/bold] {len(sql_refs)}")
        for s in sql_refs[:5]:
            console.print(f"  [dim]{s.get('table_name', '')}[/dim] ({s.get('operation', '')})")
        if len(sql_refs) > 5:
            console.print(f"  ... and {len(sql_refs) - 5} more")

    if msg_refs:
        console.print(f"\n[bold]Message Variables:[/bold] {len(msg_refs)}")
        vars_seen = set()
        for m in msg_refs:
            vars_seen.add(m.get("variable_name", ""))
        console.print(f"  Variables: {', '.join(sorted(vars_seen - {''}))}")


@app.command()
def check(
    workflow: Annotated[str, typer.Argument(help="Workflow name or 'all' to check all")],
    max_issues: Annotated[Optional[int], typer.Option("--max-issues", help="Max issues to display")] = None,
) -> None:
    """Validate a workflow against built-in n8n rules."""
    store = _get_storage()

    if workflow.lower() == "all":
        workflows = store.get_workflows()
        if not workflows:
            console.print("[yellow]No workflows indexed. Run [bold]nao index[/bold] first.[/yellow]")
            return
        for wf in workflows:
            _check_single(store, wf["name"], max_issues)
        return

    _check_single(store, workflow, max_issues)


def _check_single(store: Storage, name: str, max_issues: int | None = None) -> None:
    """Validate a single workflow."""
    wf = store.get_workflow_by_name(name)
    if not wf:
        console.print(f"[red]Workflow not found:[/red] {name}")
        return

    nodes = store.get_nodes(wf["id"])
    connections = store.get_connections(wf["id"])
    expressions = store.get_expressions(wf["id"])
    sql_refs = store.get_sql_references(wf["id"])
    msg_refs = store.get_message_references(wf["id"])

    workflow_data = {
        "id": wf["id"],
        "name": wf["name"],
        "nodes": nodes,
        "connections": connections,
        "expressions": expressions,
    }

    all_issues = n8n_rules.run_all_validators(workflow_data)
    sorted_issues = sort_issues_severity(all_issues)
    shown_issues = truncate_list(sorted_issues, max_issues, "issues")

    console.print(f"\n[bold cyan]Workflow:[/bold cyan] {wf['name']}")
    console.print()

    summary = (
        f"Nodes: {len(nodes)} | "
        f"Connections: {len(connections)} | "
        f"Expressions: {len(expressions)} | "
        f"SQL refs: {len(sql_refs)} | "
        f"Msg vars: {len(msg_refs)}"
    )

    errors = [i for i in sorted_issues if i.severity == "error"]
    warnings = [i for i in sorted_issues if i.severity == "warning"]

    if errors or warnings:
        summary += f" | [red]{len(errors)} errors[/red], [yellow]{len(warnings)} warnings[/yellow]"
    else:
        summary += " | [green]No issues found[/green]"

    console.print(f"Summary: {summary}")
    console.print()

    if shown_issues:
        for issue in shown_issues:
            sev = issue.severity
            tag = "[red][ERROR][/red]" if sev == "error" else "[yellow][WARNING][/yellow]" if sev == "warning" else "[dim][INFO][/dim]"
            console.print(f"  {tag} [bold]{issue.rule_id}[/bold]")
            if issue.node_name:
                console.print(f"    Node: {issue.node_name}")
            if issue.details:
                console.print(f"    {issue.details}")
            if issue.suggestion:
                console.print(f"    [dim]Suggestion: {issue.suggestion}[/dim]")
            console.print()

    omitted = build_omitted_notice(0, 0, 0, 0, len(sorted_issues), len(shown_issues))
    if omitted:
        console.print(f"  [dim]*{omitted}*[/dim]")


@app.command()
def trace(
    ctx: typer.Context,
    field: Annotated[Optional[str], typer.Option("--field", "-f", help="Trace a field name")] = None,
    node: Annotated[Optional[str], typer.Option("--node", "-n", help="Trace a node name")] = None,
    event: Annotated[Optional[str], typer.Option("--event", "-e", help="Trace an event name")] = None,
    slack: Annotated[Optional[str], typer.Option("--slack", help="Trace a Slack ID")] = None,
    table: Annotated[Optional[str], typer.Option("--table", "-t", help="Trace a table name")] = None,
    template: Annotated[Optional[str], typer.Option("--template", help="Trace a template name")] = None,
    positional: Annotated[Optional[str], typer.Argument(
        help="Field, node, or event name (deprecated: use --field/--node/--event)",
    )] = None,
    max_nodes: Annotated[Optional[int], typer.Option("--max-nodes", help="Max nodes to display per workflow")] = None,
    max_expressions: Annotated[Optional[int], typer.Option("--max-expressions", help="Max expressions to display")] = None,
    max_lines: Annotated[Optional[int], typer.Option("--max-lines", help="Max output lines")] = None,
) -> None:
    """Trace where a field, node, event, Slack ID, table, or template is used."""
    store = _get_storage()

    query = field or node or event or slack or table or template or positional or ""
    if not query:
        console.print("[red]Error:[/red] Specify what to trace. Use --field, --node, --event, --slack, --table, or --template.")
        raise typer.Exit(1)

    if node:
        kind = "node"
    elif field:
        kind = "field"
    elif event:
        kind = "event"
    elif slack:
        kind = "slack"
    elif table:
        kind = "table"
    elif template:
        kind = "template"
    else:
        if query.startswith(("U", "D", "C", "G")) and len(query) > 8:
            kind = "slack"
        elif "." in query:
            kind = "table"
        elif "_" in query:
            kind = "field"
        else:
            kind = "node"

    budget = _budget_from_options(
        max_nodes=max_nodes,
        max_expressions=max_expressions,
        max_lines=max_lines,
        base=Budget(max_nodes=10, max_expressions=10, max_issues=None, max_lines=60, max_chars=None),
    )

    console.print(f"[bold cyan]Tracing[/bold cyan] {kind}: [bold]{query}[/bold]")
    console.print()

    if kind == "field":
        _trace_field(store, query, budget)
    elif kind == "node":
        _trace_node(store, query, budget)
    elif kind == "event":
        _trace_event(store, query, budget)
    elif kind == "slack":
        _trace_slack(store, query, budget)
    elif kind == "table":
        _trace_table(store, query, budget)
    elif kind == "template":
        _trace_template(store, query, budget)


def _trace_field(store: Storage, field_name: str, budget: Budget | None = None) -> None:
    """Trace a field across all workflows."""
    all_workflows = store.get_workflows()
    found = False
    lines_printed = 0
    max_lines = budget.max_lines if budget else 60

    for wf in all_workflows:
        if max_lines and lines_printed >= max_lines:
            console.print(f"[dim]... output truncated at {max_lines} lines. Use --max-lines to expand.[/dim]")
            break
        expressions = store.get_expressions(wf["id"])
        matching = [
            e for e in expressions
            if field_name in json.loads(e.get("referenced_fields_json", "[]"))
        ]
        if matching:
            found = True
            console.print(f"[bold]Workflow:[/bold] {wf['name']}")
            lines_printed += 1
            for expr in matching[:budget.max_expressions if budget else 10]:
                if max_lines and lines_printed >= max_lines:
                    break
                console.print(f"  [dim]{expr['node_name']}:[/dim]")
                console.print(f"    {expr['expression_text'][:100]}")
                lines_printed += 2

    if not found:
        console.print(f"[yellow]Field '{field_name}' not found in any indexed workflow.[/yellow]")


def _trace_node(store: Storage, node_name: str, budget: Budget | None = None) -> None:
    """Trace a node across all workflows."""
    all_workflows = store.get_workflows()
    found = False
    max_nodes_display = budget.max_nodes if budget else 10

    for wf in all_workflows:
        nodes = store.get_nodes(wf["id"])
        matching = [n for n in nodes if node_name.lower() in n["name"].lower()]
        if matching:
            found = True
            console.print(f"[bold]Workflow:[/bold] {wf['name']}")
            for n in matching[:max_nodes_display]:
                console.print(f"  Node: {n['name']} ({n.get('type', '')})")
                connections = store.get_connections(wf["id"])
                out_conns = [c for c in connections if c["source_node_name"] == n["name"]]
                in_conns = [c for c in connections if c["target_node_name"] == n["name"]]
                if in_conns:
                    console.print(f"    Receives from: {', '.join(c['source_node_name'] for c in in_conns)}")
                if out_conns:
                    console.print(f"    Sends to: {', '.join(c['target_node_name'] for c in out_conns)}")
                expressions = store.get_expressions(wf["id"])
                refs = [
                    e for e in expressions
                    if node_name in json.loads(e.get("referenced_node_names_json", "[]"))
                ]
                if refs:
                    for r in refs[:budget.max_expressions if budget else 5]:
                        console.print(f"    Referenced by: {r['node_name']}")

    if not found:
        console.print(f"[yellow]Node '{node_name}' not found in any indexed workflow.[/yellow]")


def _trace_event(store: Storage, event_name: str, budget: Budget | None = None) -> None:
    """Trace an event name across workflows."""
    all_workflows = store.get_workflows()
    found = False

    for wf in all_workflows:
        expressions = store.get_expressions(wf["id"])
        matching = [
            e for e in expressions
            if event_name in e.get("expression_text", "")
        ]
        if matching:
            found = True
            console.print(f"[bold]Workflow:[/bold] {wf['name']}")
            shown = matching[:budget.max_expressions if budget else 10]
            for expr in shown:
                console.print(f"  [dim]{expr['node_name']}:[/dim]")
                console.print(f"    {expr['expression_text'][:100]}")

    if not found:
        console.print(f"[yellow]Event '{event_name}' not found in any indexed workflow.[/yellow]")


def _trace_slack(store: Storage, slack_id: str, budget: Budget | None = None) -> None:
    """Trace a Slack ID across workflows."""
    all_workflows = store.get_workflows()
    found = False

    for wf in all_workflows:
        expressions = store.get_expressions(wf["id"])
        matching = [
            e for e in expressions
            if slack_id in e.get("expression_text", "")
            or slack_id in json.loads(e.get("referenced_ids_json", "[]"))
        ]
        if matching:
            found = True
            console.print(f"[bold]Workflow:[/bold] {wf['name']}")
            shown = matching[:budget.max_expressions if budget else 10]
            for expr in shown:
                console.print(f"  [dim]{expr['node_name']}:[/dim]")
                console.print(f"    {expr['expression_text'][:100]}")

    if not found:
        console.print(f"[yellow]Slack ID '{slack_id}' not found in any indexed workflow.[/yellow]")


def _trace_table(store: Storage, table_name: str, budget: Budget | None = None) -> None:
    """Trace a table name across workflows."""
    refs = store.get_sql_references()
    matching = [r for r in refs if table_name.lower() in (r.get("table_name", "") or "").lower()]
    if matching:
        shown = matching[:budget.max_nodes if budget else 10]
        for ref in shown:
            wf_name = "?"
            if ref.get("workflow_id"):
                wf = store.get_workflow_by_name(ref["workflow_id"])
                if wf:
                    wf_name = wf["name"]
            console.print(f"[bold]Workflow:[/bold] {wf_name}")
            console.print(f"  Table: {ref.get('table_name', '')} ({ref.get('operation', '')})")
            if ref.get("source_path"):
                console.print(f"  Source: {ref.get('source_path', '')}")
    else:
        console.print(f"[yellow]Table '{table_name}' not found in any indexed references.[/yellow]")


def _trace_template(store: Storage, template_name: str, budget: Budget | None = None) -> None:
    """Trace a template name across workflows."""
    refs = store.get_message_references()
    matching = [r for r in refs if template_name.lower() in (r.get("template_id", "") or "").lower()]
    if matching:
        shown = matching[:budget.max_nodes if budget else 10]
        for ref in shown:
            wf_name = "?"
            if ref.get("workflow_id"):
                wf = store.get_workflow_by_name(ref["workflow_id"])
                if wf:
                    wf_name = wf["name"]
            console.print(f"[bold]Workflow:[/bold] {wf_name}")
            console.print(f"  Template: {ref.get('template_id', '')}")
            if ref.get("variable_name"):
                console.print(f"  Variable: {ref.get('variable_name', '')}")
    else:
        console.print(f"[yellow]Template '{template_name}' not found in any indexed references.[/yellow]")


@app.command()
def packet(
    workflow: Annotated[str, typer.Option("--workflow", "-w", help="Workflow name")],
    task: Annotated[str, typer.Option("--task", "-t", help="Task description")],
    full_json: Annotated[bool, typer.Option("--full-json", help="Include full workflow JSON")] = False,
    max_nodes: Annotated[Optional[int], typer.Option("--max-nodes", help="Max nodes in packet")] = None,
    max_expressions: Annotated[Optional[int], typer.Option("--max-expressions", help="Max expressions in packet")] = None,
    max_issues: Annotated[Optional[int], typer.Option("--max-issues", help="Max issues in packet")] = None,
    max_lines: Annotated[Optional[int], typer.Option("--max-lines", help="Max output lines")] = None,
    max_chars: Annotated[Optional[int], typer.Option("--max-chars", help="Max output characters")] = None,
) -> None:
    """Generate a compact LLM debug packet."""
    if not workflow or not task:
        console.print("[red]Error:[/red] Both --workflow and --task are required.")
        raise typer.Exit(1)

    store = _get_storage()
    wf = store.get_workflow_by_name(workflow)
    if not wf:
        console.print(f"[red]Workflow not found:[/red] {workflow}")
        raise typer.Exit(1)

    nodes = store.get_nodes(wf["id"])
    connections = store.get_connections(wf["id"])
    expressions = store.get_expressions(wf["id"])

    workflow_data = {
        "id": wf["id"],
        "name": wf["name"],
        "nodes": nodes,
        "connections": connections,
        "expressions": expressions,
    }
    issues = n8n_rules.run_all_validators(workflow_data)

    budget = _budget_from_options(
        max_nodes=max_nodes,
        max_expressions=max_expressions,
        max_issues=max_issues,
        max_lines=max_lines,
        max_chars=max_chars,
        base=Budget(max_nodes=50, max_expressions=20, max_issues=25, max_lines=120, max_chars=12000),
    )

    packet_text = generate_packet(
        workflow_name=workflow,
        task=task,
        nodes=nodes,
        connections=connections,
        expressions=expressions,
        issues=issues,
        include_full_json=full_json,
        budget=budget,
    )

    typer.echo(packet_text)


@app.command()
def brief(
    workflow: Annotated[str, typer.Option("--workflow", "-w", help="Workflow name")],
    task: Annotated[str, typer.Option("--task", "-t", help="Task description")],
    max_nodes: Annotated[Optional[int], typer.Option("--max-nodes", help="Max nodes in brief")] = None,
    max_expressions: Annotated[Optional[int], typer.Option("--max-expressions", help="Max expressions in brief")] = None,
    max_issues: Annotated[Optional[int], typer.Option("--max-issues", help="Max issues in brief")] = None,
    max_lines: Annotated[Optional[int], typer.Option("--max-lines", help="Max output lines")] = None,
    max_chars: Annotated[Optional[int], typer.Option("--max-chars", help="Max output characters")] = None,
) -> None:
    """Generate a compact brief (~800-1200 words) for quick Codex context."""
    if not workflow or not task:
        console.print("[red]Error:[/red] Both --workflow and --task are required.")
        raise typer.Exit(1)

    store = _get_storage()
    wf = store.get_workflow_by_name(workflow)
    if not wf:
        console.print(f"[red]Workflow not found:[/red] {workflow}")
        raise typer.Exit(1)

    nodes = store.get_nodes(wf["id"])
    connections = store.get_connections(wf["id"])
    expressions = store.get_expressions(wf["id"])

    workflow_data = {
        "id": wf["id"],
        "name": wf["name"],
        "nodes": nodes,
        "connections": connections,
        "expressions": expressions,
    }
    issues = n8n_rules.run_all_validators(workflow_data)

    budget = _budget_from_options(
        max_nodes=max_nodes,
        max_expressions=max_expressions,
        max_issues=max_issues,
        max_lines=max_lines,
        max_chars=max_chars,
        base=BRIEF_BUDGET,
    )

    brief_text = generate_brief(
        workflow_name=workflow,
        task=task,
        nodes=nodes,
        connections=connections,
        expressions=expressions,
        issues=issues,
        budget=budget,
    )

    typer.echo(brief_text)


@app.command(name="patch-packet")
def patch_packet(
    live: Annotated[str, typer.Option("--live", "-l", help="Path to live/exported workflow JSON")],
    patch: Annotated[str, typer.Option("--patch", "-p", help="Path to patched workflow JSON")],
    task: Annotated[str, typer.Option("--task", "-t", help="Task description")],
    max_nodes: Annotated[Optional[int], typer.Option("--max-nodes", help="Max nodes in packet")] = None,
    max_expressions: Annotated[Optional[int], typer.Option("--max-expressions", help="Max expressions in packet")] = None,
    max_issues: Annotated[Optional[int], typer.Option("--max-issues", help="Max issues in packet")] = None,
    max_lines: Annotated[Optional[int], typer.Option("--max-lines", help="Max output lines")] = None,
    max_chars: Annotated[Optional[int], typer.Option("--max-chars", help="Max output characters")] = None,
) -> None:
    """Generate a compact refactor review packet comparing live and patch JSON."""
    if not live or not patch or not task:
        console.print("[red]Error:[/red] --live, --patch, and --task are required.")
        raise typer.Exit(1)

    budget = _budget_from_options(
        max_nodes=max_nodes,
        max_expressions=max_expressions,
        max_issues=max_issues,
        max_lines=max_lines,
        max_chars=max_chars,
        base=Budget(max_nodes=30, max_expressions=15, max_issues=15, max_lines=100, max_chars=8000),
    )

    result = generate_patch_packet(live, patch, task, budget=budget)
    typer.echo(result)


@app.command()
def diff(
    old_file: Annotated[str, typer.Argument(help="Path to old workflow JSON")],
    new_file: Annotated[str, typer.Argument(help="Path to new/updated workflow JSON")],
) -> None:
    """Compare two n8n workflow JSON files."""
    old_path = Path(old_file).expanduser()
    new_path = Path(new_file).expanduser()

    if not old_path.exists():
        console.print(f"[red]Error:[/red] File not found: {old_path}")
        raise typer.Exit(1)
    if not new_path.exists():
        console.print(f"[red]Error:[/red] File not found: {new_path}")
        raise typer.Exit(1)

    diff_text = do_diff(old_path, new_path)
    console.print(Syntax(diff_text, "markdown", theme="github-dark"))


@app.command()
def version() -> None:
    """Show version information."""
    console.print(f"n8n-context-graph v{__version__}")


if __name__ == "__main__":
    app()
