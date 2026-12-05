"""Typer CLI commands for Phase 4 'Hunter': `hunt` (run, report, preview, swap)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, Literal, Optional

import typer
from typer.core import TyperGroup

from daddykaido.brain.models import Shot, ShotQueries
from daddykaido.brain.plan_io import load_shot_plan, load_style_bible_json
from daddykaido.cli_support import JsonOpt, RuntimeBundle, emit_output, handle_cli_error
from daddykaido.errors import HuntError
from daddykaido.hunt.apply import ResolveAssetCommand, SwapAssetCommand
from daddykaido.hunt.download import AssetDownloader
from daddykaido.hunt.http import PoliteHTTPFetcher, create_hunt_http_client
from daddykaido.hunt.httpcache import SourceHTTPCache
from daddykaido.hunt.hunter import run_hunt_pipeline
from daddykaido.hunt.ladder import select_enabled_sources
from daddykaido.hunt.library import AssetLibrary
from daddykaido.hunt.policy import LicensePolicy
from daddykaido.hunt.rank.score import rank_candidates_for_shot
from daddykaido.hunt.ratelimit import SourceRateLimiter
from daddykaido.hunt.state import HuntStateStore
from daddykaido.llm.baddy import BaddyEngine
from daddykaido.llm.hub import count_configured_providers
from daddykaido.project.io import load_project, save_project
from daddykaido.project.models import Project
from daddykaido.storage.db import StorageDB


class DefaultHuntGroup(TyperGroup):
    """Route `daddykaido hunt PLAN.json ...` to the default `run` command while preserving `report|preview|swap`."""

    def parse_args(self, ctx: Any, args: list[str]) -> list[str]:
        if args and args[0] not in self.commands and args[0] not in ("-h", "--help"):
            args = ["run", *args]
        return super().parse_args(ctx, args)


hunt_app = typer.Typer(
    cls=DefaultHuntGroup,
    help="Phase 4 'Hunter' (Asset Hunter): search, legally verify, rank, download, and resolve shot assets.",
)


@hunt_app.command("run")
def hunt_run(
    plan_path: Path = typer.Argument(..., help="Path to shot_plan.json (or edited shot_plan.md)."),
    project_path: Path = typer.Option(..., "--project", help="Target project JSON file to resolve."),
    sources: Optional[str] = typer.Option(None, "--sources", help="Comma-separated source IDs (e.g. pexels,pixabay,fake)."),
    policy: Optional[Literal["strict", "relaxed", "custom"]] = typer.Option(None, "--policy", help="License policy preset."),
    rerank: bool = typer.Option(False, "--rerank", help="Enable bounded LLM metadata re-ranking on hook/low-conf shots."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Search & rank without downloading or modifying project JSON."),
    max_calls: Optional[int] = typer.Option(None, "--max-calls", help="Hard cap on outbound source API calls."),
    max_downloads: Optional[int] = typer.Option(None, "--max-downloads", help="Hard cap on media file downloads."),
    library_first: bool = typer.Option(True, "--library-first/--no-library-first", help="Query local library before network APIs."),
    fmt: Optional[Literal["short", "long"]] = typer.Option(None, "--format", help="Override ShotPlan format ('short'|'long')."),
    out_dir: Optional[Path] = typer.Option(None, "--out", help="Output folder for hunt_report.json and credits files."),
    as_json: bool = JsonOpt,
) -> None:
    """Resolve every `asset_hunter` shot in PLAN.json, download verified local assets, and write credits."""
    try:
        rt = RuntimeBundle()
        p_plan = Path(plan_path).expanduser().resolve()
        plan = load_shot_plan(p_plan)
        if fmt is not None:
            plan = plan.model_copy(update={"format": fmt})

        sb_path = p_plan.parent / "style_bible.json"
        style = load_style_bible_json(sb_path) if sb_path.is_file() else None

        p_proj = Path(project_path).expanduser().resolve()
        proj = load_project(p_proj) if p_proj.is_file() else Project(name=p_plan.stem)
        src_list = [s.strip() for s in sources.split(",") if s.strip()] if sources else None

        baddy = None
        if rerank and count_configured_providers(rt.registry, rt.vault, rt.config) > 0:
            baddy = BaddyEngine(config=rt.config, registry=rt.registry, vault=rt.vault, logger=rt.logger)

        notice_fn = (lambda m: rt.console.print(f"[cyan]{m}[/cyan]")) if not as_json else None
        target_out = Path(out_dir).expanduser().resolve() if out_dir else (rt.workspace.output / f"hunt_{proj.id}")

        report = asyncio.run(
            run_hunt_pipeline(
                plan=plan, project=proj, config=rt.config, vault=rt.vault,
                db=StorageDB(rt.config.resolved_sqlite_path()), explicit_sources=src_list,
                policy_preset=policy, style=style, enable_rerank=rerank, library_first=library_first,
                dry_run=dry_run, max_calls=max_calls, max_downloads=max_downloads,
                plan_path=p_plan, out_dir=target_out, baddy=baddy, notice_cb=notice_fn,
            )
        )
        if not dry_run:
            save_project(proj, p_proj)

        payload = {"ok": True, "project_path": str(p_proj), "report": report.model_dump(mode="json")}
        human = (
            f"[green]Hunt complete[/green] — resolved={report.resolved_count}, substituted={report.substituted_count}, "
            f"skipped_render={report.skipped_render_engine_count}, unresolved={report.unresolved_count} "
            f"(net_calls={report.actual_network_calls}, cache_hits={report.cache_hits}, downloads={report.downloads_completed})"
        )
        emit_output(payload, as_json, human)
    except Exception as exc:
        handle_cli_error(exc, as_json)


@hunt_app.command("report")
def hunt_report(
    project_path: Path = typer.Option(..., "--project", help="Project JSON file."),
    as_json: bool = JsonOpt,
) -> None:
    """Show persisted hunt resolution state and shot statuses for a project."""
    try:
        rt = RuntimeBundle()
        proj = load_project(project_path)
        db = StorageDB(rt.config.resolved_sqlite_path())
        results = HuntStateStore(db, project_id=proj.id).load_all_results()
        rows = {k: v.model_dump(mode="json") for k, v in results.items()}
        lines = [f"- {sid}: {r.status} -> {r.chosen_asset_id or '-'}" for sid, r in results.items()]
        emit_output({"ok": True, "project_id": proj.id, "shot_count": len(rows), "results": rows}, as_json, "\n".join(lines) or "(no saved hunt state)")
    except Exception as exc:
        handle_cli_error(exc, as_json)


@hunt_app.command("preview")
def hunt_preview(
    shot_id: str = typer.Argument(..., help="Shot ID to inspect."),
    project_path: Path = typer.Option(..., "--project", help="Project JSON file."),
    as_json: bool = JsonOpt,
) -> None:
    """Display top ranked candidates, scores, breakdowns, and reasons recorded for SHOT_ID."""
    try:
        rt = RuntimeBundle()
        proj = load_project(project_path)
        db = StorageDB(rt.config.resolved_sqlite_path())
        res = HuntStateStore(db, project_id=proj.id).get_shot_result(shot_id)
        if res is None:
            raise HuntError(f"No hunt state found for shot '{shot_id}' in project '{proj.id}'.", fix_hint="Run 'daddykaido hunt' first.")
        cands = [sc.model_dump(mode="json") for sc in res.top_candidates]
        lines = [
            f"#{i+1} [{sc.score:.3f}] {sc.candidate.source}:{sc.candidate.source_id} ({sc.candidate.title}) — {', '.join(sc.reasons[:3])}"
            for i, sc in enumerate(res.top_candidates)
        ]
        emit_output({"ok": True, "shot_id": shot_id, "status": res.status, "chosen_asset_id": res.chosen_asset_id, "candidates": cands}, as_json, "\n".join(lines) or "(no candidates)")
    except Exception as exc:
        handle_cli_error(exc, as_json)


@hunt_app.command("swap")
def hunt_swap(
    shot_id: str = typer.Argument(..., help="Shot ID whose clip should be swapped."),
    project_path: Path = typer.Option(..., "--project", help="Project JSON file."),
    next_backup: bool = typer.Option(False, "--next", help="Swap to the pre-downloaded backup asset for this shot."),
    query: Optional[str] = typer.Option(None, "--query", help="Search enabled sources with a fresh English query and swap."),
    asset_id: Optional[str] = typer.Option(None, "--asset", help="Swap to a specific library/project asset ID."),
    sources: Optional[str] = typer.Option(None, "--sources", help="Optional comma-separated source override when using --query."),
    as_json: bool = JsonOpt,
) -> None:
    """Swap SHOT_ID to its backup (`--next`), a specific library/project asset (`--asset`), or a fresh `--query`."""
    try:
        rt = RuntimeBundle()
        p_proj = Path(project_path).expanduser().resolve()
        proj = load_project(p_proj)
        db = StorageDB(rt.config.resolved_sqlite_path())
        lib = AssetLibrary(db)
        store = HuntStateStore(db, project_id=proj.id)
        state = store.get_shot_result(shot_id)

        target_aid = asset_id
        if next_backup:
            if state and state.backup_asset_ids:
                target_aid = state.backup_asset_ids[0]
            else:
                raise HuntError(f"No downloaded backup asset recorded for shot '{shot_id}'.", fix_hint="Pass --query '<english query>' or --asset <ID>.")

        if query:
            target_aid = asyncio.run(_search_and_download_for_swap(rt, db, lib, proj, shot_id, query, sources))

        if not target_aid:
            raise HuntError("Specify one of --next, --asset <ID>, or --query <TEXT>.")

        if target_aid not in proj.assets:
            row = lib.get(target_aid)
            if not row:
                raise HuntError(f"Asset '{target_aid}' not found in project or local library.")
            ResolveAssetCommand(
                proj, shot_id=shot_id, asset_id=target_aid, file_path=str(row["local_path"]),
                proxy_path=str(row.get("proxy_path") or ""), thumbnail_path=str(row.get("thumbnail_path") or ""),
                asset_type=str(row["kind"]), duration=float(row.get("duration") or 0.0), width=int(row.get("width") or 0),
                height=int(row.get("height") or 0), fps=float(row.get("fps") or 0.0), sha256=str(row.get("sha256") or ""),
                license_id=str(row["license_id"]), license_url=str(row.get("license_url") or ""), author=str(row.get("author") or ""),
                source_name=str(row["source"]), source_url=str(row.get("page_url") or ""),
                attribution_required=bool(row.get("attribution_required")), requires_credit_text=bool(row.get("requires_credit_text")),
                retrieved_at=str(row.get("retrieved_at") or ""),
            ).execute()
            res = {"ok": True, "shot_id": shot_id, "new_asset_id": target_aid}
        else:
            res = SwapAssetCommand(proj, shot_id=shot_id, new_asset_id=target_aid).execute()

        save_project(proj, p_proj)
        emit_output({"ok": True, "shot_id": shot_id, "new_asset_id": target_aid, "result": res}, as_json, f"[green]Swapped {shot_id} -> {target_aid}[/green]")
    except Exception as exc:
        handle_cli_error(exc, as_json)


async def _search_and_download_for_swap(
    rt: RuntimeBundle, db: StorageDB, lib: AssetLibrary, proj: Project, shot_id: str, query: str, sources_opt: str | None
) -> str:
    pol = LicensePolicy.from_hunt_config(rt.config.hunt)
    src_list = [s.strip() for s in sources_opt.split(",") if s.strip()] if sources_opt else None
    async with create_hunt_http_client(contact=rt.config.contact) as client:
        fetcher = PoliteHTTPFetcher(client=client, limiter=SourceRateLimiter(rt.config.hunt.sources, db=db), cache=SourceHTTPCache(db))
        srcs = select_enabled_sources(rt.config, rt.vault, fetcher, pol, explicit_sources=src_list, fake_media_dir=rt.workspace.cache / "fake_media")
        cands = lib.search_candidates(query, kind="video", limit=6)
        for s in srcs:
            if "video" in s.capabilities().kinds:
                cands.extend(await s.search(query, kind="video", orientation="portrait" if proj.meta.height > proj.meta.width else "landscape", per_page=8))
        if not cands:
            raise HuntError(f"No licensed candidates found for swap query '{query}'.")
        dummy_shot = Shot(id=shot_id, start=0.0, end=3.0, duration=3.0, queries=ShotQueries(primary=query))
        ranked = await rank_candidates_for_shot(cands, shot=dummy_shot, active_query=query, weights=rt.config.hunt.weights)
        top = ranked[0].candidate
        src_map = {s.capabilities().source_id: s for s in srcs}
        if top.source in src_map and (not top.renditions or top.source == "fake"):
            top = await src_map[top.source].resolve(top)
        dl = await AssetDownloader(rt.workspace.assets, client).download_and_verify(top, top.renditions[0].url)
        return lib.register_downloaded_candidate(top, dl, matched_query=query, project_id=proj.id, shot_id=shot_id)
