"""Typer CLI commands for Phase 4 `sources`, `library`, and `credits`."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Literal, Optional

import typer

from daddykaido.cli_support import JsonOpt, RuntimeBundle, emit_output, handle_cli_error
from daddykaido.hunt.credits import build_credits_files
from daddykaido.hunt.http import PoliteHTTPFetcher, create_hunt_http_client
from daddykaido.hunt.httpcache import SourceHTTPCache
from daddykaido.hunt.library import AssetLibrary
from daddykaido.hunt.policy import LicensePolicy
from daddykaido.hunt.ratelimit import SourceRateLimiter
from daddykaido.hunt.sources import build_sources_hub_rows, instantiate_source
from daddykaido.project.io import load_project
from daddykaido.storage.db import StorageDB

sources_app = typer.Typer(help="Inspect, test, and manage API keys for free visual asset sources.")
sources_keys_app = typer.Typer(help="Add, list, or remove non-LLM asset source keys (Pexels, Pixabay, etc.).")
sources_app.add_typer(sources_keys_app, name="keys")

library_app = typer.Typer(help="Inspect, search, analyze, and prune the local reusable SQLite asset library.")
credits_app = typer.Typer(help="Build credits.md, YouTube-ready credits.txt, and licenses.json for a project.")


@sources_app.command("list")
def sources_list(as_json: bool = JsonOpt) -> None:
    """List all built-in visual asset sources with key status, quota remaining, and license policy."""
    try:
        rt = RuntimeBundle()
        db = StorageDB(rt.config.resolved_sqlite_path())
        rows = build_sources_hub_rows(rt.config, rt.vault, db=db)
        lines = [
            f"- {r['id']} ({r['name']}): status={r['status']}, needs_key={r['needs_key']}, quota={r['quota_remaining']}"
            for r in rows
        ]
        emit_output({"ok": True, "policy": rt.config.hunt.policy_preset, "sources": rows}, as_json, "\n".join(lines))
    except Exception as exc:
        handle_cli_error(exc, as_json)


@sources_app.command("test")
def sources_test(
    source_id: str = typer.Argument(..., help="Source ID to test (e.g. fake, nasa, wikimedia, openverse, pexels, pixabay)."),
    query: str = typer.Option("ocean waves", "--query", help="Sample query for connectivity test."),
    as_json: bool = JsonOpt,
) -> None:
    """Run a live or fake search check against SOURCE_ID and report candidate count & quota."""
    try:
        rt = RuntimeBundle()
        db = StorageDB(rt.config.resolved_sqlite_path())

        async def _run_test() -> dict[str, object]:
            async with create_hunt_http_client(contact=rt.config.contact, timeout_seconds=15.0) as client:
                limiter = SourceRateLimiter(rt.config.hunt.sources, db=db)
                fetcher = PoliteHTTPFetcher(client=client, limiter=limiter, cache=SourceHTTPCache(db), max_retries=1)
                src = instantiate_source(
                    source_id, fetcher=fetcher, policy=LicensePolicy.from_hunt_config(rt.config.hunt),
                    vault=rt.vault, config=rt.config, fake_media_dir=rt.workspace.cache / "fake_media",
                )
                kind = src.capabilities().kinds[0]
                cands = await src.search(query, kind=kind, per_page=3)
                return {
                    "ok": True,
                    "source": src.capabilities().source_id,
                    "kind": kind,
                    "candidates_returned": len(cands),
                    "sample_titles": [c.title for c in cands[:3]],
                    "quota": limiter.quota_snapshot(src.capabilities().source_id),
                }

        payload = asyncio.run(_run_test())
        emit_output(payload, as_json, f"[green]Source '{source_id}' OK[/green]: returned {payload['candidates_returned']} candidate(s).")
    except Exception as exc:
        handle_cli_error(exc, as_json)


@sources_keys_app.callback(invoke_without_command=True)
def sources_keys_default(ctx: typer.Context, as_json: bool = JsonOpt) -> None:
    """List masked service keys when `daddykaido sources keys` is run without subcommand."""
    if ctx.invoked_subcommand is not None:
        return
    sources_keys_list(as_json=as_json)


@sources_keys_app.command("list")
def sources_keys_list(as_json: bool = JsonOpt) -> None:
    """List masked API keys stored under `services` (never prints raw keys)."""
    try:
        rt = RuntimeBundle()
        rows = {
            sid: rt.vault.get_masked_service_keys(sid)
            for sid in ("pexels", "pixabay", "nasa", "openverse")
        }
        lines = [f"- {sid}: {', '.join(vals) if vals else '(none)'}" for sid, vals in rows.items()]
        emit_output({"ok": True, "service_keys_masked": rows}, as_json, "\n".join(lines))
    except Exception as exc:
        handle_cli_error(exc, as_json)


@sources_keys_app.command("add")
def sources_keys_add(
    source_id: str = typer.Argument(..., help="Service ID (pexels, pixabay, nasa, openverse)."),
    api_key: str = typer.Option(..., "--key", prompt=True, hide_input=True, help="API key string."),
    as_json: bool = JsonOpt,
) -> None:
    """Add an API key for an asset source into `~/.daddykaido/secrets.yaml` (`0600` permissions)."""
    try:
        rt = RuntimeBundle()
        masked = rt.vault.add_service_key(source_id, api_key)
        emit_output({"ok": True, "source": source_id.lower(), "masked_key": masked}, as_json, f"[green]Added key {masked} for {source_id}.[/green]")
    except Exception as exc:
        handle_cli_error(exc, as_json)


@sources_keys_app.command("remove")
def sources_keys_remove(
    source_id: str = typer.Argument(..., help="Service ID whose stored keys should be removed."),
    as_json: bool = JsonOpt,
) -> None:
    """Remove stored API keys for an asset source."""
    try:
        rt = RuntimeBundle()
        removed = rt.vault.remove_service_key(source_id)
        emit_output({"ok": True, "source": source_id.lower(), "removed": removed}, as_json, f"[yellow]Removed {removed} key(s) for {source_id}.[/yellow]")
    except Exception as exc:
        handle_cli_error(exc, as_json)


@library_app.command("list")
def library_list(
    kind: Optional[Literal["video", "image"]] = typer.Option(None, "--kind", help="Filter by media kind."),
    limit: int = typer.Option(50, "--limit", help="Max rows."),
    as_json: bool = JsonOpt,
) -> None:
    """List reusable assets stored in the local SQLite library."""
    try:
        rt = RuntimeBundle()
        lib = AssetLibrary(StorageDB(rt.config.resolved_sqlite_path()))
        items = lib.list_all(kind=kind, limit=limit)
        lines = [f"- {r['asset_id']} [{r['kind']}] ({r['source']}, {r['license_id']}): {r['title']}" for r in items]
        emit_output({"ok": True, "count": len(items), "assets": items}, as_json, "\n".join(lines) or "(library empty)")
    except Exception as exc:
        handle_cli_error(exc, as_json)


@library_app.command("search")
def library_search(
    query: str = typer.Argument(..., help="English search query."),
    kind: Literal["video", "image"] = typer.Option("video", "--kind", help="Media kind."),
    as_json: bool = JsonOpt,
) -> None:
    """Search the local SQLite asset library via FTS5 / LIKE without any network calls."""
    try:
        rt = RuntimeBundle()
        lib = AssetLibrary(StorageDB(rt.config.resolved_sqlite_path()))
        cands = lib.search_candidates(query, kind=kind, limit=20)
        dumped = [c.model_dump(mode="json") for c in cands]
        lines = [f"- {c.raw_ref.get('library_asset_id')} ({c.source}:{c.source_id}): {c.title}" for c in cands]
        emit_output({"ok": True, "query": query, "count": len(dumped), "results": dumped}, as_json, "\n".join(lines) or "(no matches)")
    except Exception as exc:
        handle_cli_error(exc, as_json)


@library_app.command("stats")
def library_stats(as_json: bool = JsonOpt) -> None:
    """Show asset counts, disk usage, and source breakdown of the local library."""
    try:
        rt = RuntimeBundle()
        lib = AssetLibrary(StorageDB(rt.config.resolved_sqlite_path()))
        st = lib.stats()
        emit_output({"ok": True, **st}, as_json, f"Library: {st['total_assets']} assets ({st['total_size_mb']} MB), by_source={st['by_source']}")
    except Exception as exc:
        handle_cli_error(exc, as_json)


@library_app.command("prune")
def library_prune(
    unused_days: float = typer.Option(30.0, "--unused-days", help="Prune unreferenced assets older than N days."),
    missing_only: bool = typer.Option(False, "--missing-only", help="Only prune entries whose files are missing on disk."),
    dry_run: bool = typer.Option(True, "--dry-run/--apply", help="Preview prune list without deleting (--apply to delete)."),
    as_json: bool = JsonOpt,
) -> None:
    """Prune stale unreferenced or missing-file library entries (defaults to safe `--dry-run`)."""
    try:
        rt = RuntimeBundle()
        lib = AssetLibrary(StorageDB(rt.config.resolved_sqlite_path()))
        res = lib.prune(unused_days=unused_days, remove_missing_only=missing_only, dry_run=dry_run)
        emit_output({"ok": True, **res}, as_json, f"Prune (dry_run={dry_run}): {res['pruned_count']} item(s).")
    except Exception as exc:
        handle_cli_error(exc, as_json)


@credits_app.command("build")
def credits_build(
    project_path: Path = typer.Argument(..., help="Project JSON file."),
    out_dir: Optional[Path] = typer.Option(None, "--out", help="Output directory for credits.md, credits.txt, licenses.json."),
    as_json: bool = JsonOpt,
) -> None:
    """Validate mandatory attributions and generate `credits.md`, `credits.txt`, and `licenses.json`."""
    try:
        rt = RuntimeBundle()
        p_file = Path(project_path).expanduser().resolve()
        proj = load_project(p_file)
        dest = Path(out_dir).expanduser().resolve() if out_dir else (rt.workspace.output / f"credits_{proj.id}")
        res = build_credits_files(
            proj, out_dir=dest,
            credit_pexels=rt.config.hunt.credit_pexels_by_default,
            credit_pixabay=rt.config.hunt.credit_pixabay_by_default,
        )
        emit_output(res, as_json, f"[green]Built credits ({res['asset_count']} assets)[/green] -> {res['credits_txt']}")
    except Exception as exc:
        handle_cli_error(exc, as_json)
