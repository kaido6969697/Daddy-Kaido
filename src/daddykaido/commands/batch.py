"""Transactional batch command execution with all-or-nothing rollback and dry-run support."""

from __future__ import annotations

from typing import Any

from daddykaido.commands.base import make_result, restore_project_in_place
from daddykaido.commands.registry import CommandRegistry, describe_commands
from daddykaido.errors import CommandError, DaddyKaidoError
from daddykaido.project.models import Project


def _extract_invocation(entry: dict[str, Any], index: int) -> tuple[str, dict[str, Any]]:
    """Support both {'command': 'add_track', 'args': {...}} and flat {'command': 'add_track', 'kind': 'video'}."""
    if not isinstance(entry, dict):
        raise CommandError(
            f"Batch item at index {index} must be a JSON object, got {type(entry).__name__}.",
            fix_hint="Format each item as {'command': '<name>', 'args': {...}}.",
        )
    cmd_name = entry.get("command") or entry.get("op") or entry.get("name")
    if not isinstance(cmd_name, str) or not cmd_name.strip():
        raise CommandError(
            f"Batch item at index {index} is missing 'command' string.",
            fix_hint="Add 'command': '<command_name>' to each batch entry.",
        )
    if "args" in entry and isinstance(entry["args"], dict):
        args = dict(entry["args"])
    elif "params" in entry and isinstance(entry["params"], dict):
        args = dict(entry["params"])
    else:
        args = {k: v for k, v in entry.items() if k not in ("command", "op", "name")}
    return cmd_name.strip(), args


def execute_batch(
    project: Project,
    operations: list[dict[str, Any]],
    dry_run: bool = False,
    registry: CommandRegistry | None = None,
) -> dict[str, Any]:
    """Execute a list of command dictionaries as an atomic all-or-nothing transaction.

    If any command fails (raises an error or returns ok=False), the entire project
    is rolled back to its exact pre-batch state. When dry_run=True, all commands
    are validated and executed against the project to verify effects, and then
    rolled back automatically before returning.
    """
    if not isinstance(operations, list):
        raise CommandError(
            "Batch payload must be a JSON list of command objects.",
            fix_hint="Wrap command objects in a JSON array: [{\"command\": \"add_track\", ...}].",
        )

    reg = registry or CommandRegistry(include_builtins=True)
    initial_snapshot = project.model_dump(mode="json")
    step_results: list[dict[str, Any]] = []
    warnings: list[str] = []

    try:
        for idx, raw_entry in enumerate(operations):
            cmd_name, cmd_args = _extract_invocation(raw_entry, idx)
            cmd = reg.create(cmd_name, project, **cmd_args)
            res = cmd.execute()
            step_results.append({"index": idx, "command": cmd_name, "result": res})
            warnings.extend(res.get("warnings", []))
            if not res.get("ok", False):
                raise CommandError(
                    f"Command '{cmd_name}' at index {idx} returned ok=False: {res.get('message')}",
                    fix_hint="Fix the failing step in the batch list.",
                )
    except DaddyKaidoError:
        restore_project_in_place(project, initial_snapshot)
        raise
    except Exception as exc:
        restore_project_in_place(project, initial_snapshot)
        raise CommandError(
            f"Unexpected failure during batch execution: {exc}",
            fix_hint="Inspect the batch arguments and run with --dry-run to debug.",
        ) from exc

    resulting_duration = project.meta.duration
    if dry_run:
        restore_project_in_place(project, initial_snapshot)
        return make_result(
            True,
            f"Dry-run succeeded for {len(step_results)} command(s); project left unchanged.",
            {
                "dry_run": True,
                "applied_count": len(step_results),
                "projected_duration": resulting_duration,
                "steps": step_results,
            },
            warnings=warnings,
        )

    return make_result(
        True,
        f"Applied {len(step_results)} command(s) successfully.",
        {
            "dry_run": False,
            "applied_count": len(step_results),
            "duration": resulting_duration,
            "steps": step_results,
        },
        warnings=warnings,
    )


__all__ = ["describe_commands", "execute_batch"]
