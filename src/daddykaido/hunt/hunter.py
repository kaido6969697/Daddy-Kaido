"""Async Phase 4 'Hunter' orchestrator: library-first -> query ladder -> parallel sources -> policy -> rank -> download -> verify -> resolve."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Callable

import httpx

from daddykaido.brain.apply import ApplyShotPlanCommand
from daddykaido.brain.llm_call import AskEngineProtocol
from daddykaido.brain.models import Shot, ShotPlan
from daddykaido.brain.style.bible import ExtendedStyleBible
from daddykaido.config import AppConfig, load_config
from daddykaido.hunt.apply import ResolveAssetCommand
from daddykaido.hunt.credits import build_credits_files
from daddykaido.hunt.download import AssetDownloader
from daddykaido.hunt.http import PoliteHTTPFetcher, create_hunt_http_client
from daddykaido.hunt.httpcache import SourceHTTPCache
from daddykaido.hunt.ladder import (
    HuntRunReport,
    build_query_ladder,
    download_winner_and_backup,
    ensure_shot_placeholders,
    reapply_saved_result_to_project,
    select_enabled_sources,
    shot_type_to_kind,
)
from daddykaido.hunt.library import AssetLibrary
from daddykaido.hunt.models import Candidate, HuntAttemptLog, HuntResult, PolicyPreset, ScoredCandidate
from daddykaido.hunt.policy import LicensePolicy
from daddykaido.hunt.rank.diversity import DiversityState
from daddykaido.hunt.rank.rerank import RerankBudget
from daddykaido.hunt.rank.score import rank_candidates_for_shot
from daddykaido.hunt.ratelimit import SourceRateLimiter
from daddykaido.hunt.sources import AssetSource
from daddykaido.hunt.state import HuntStateStore
from daddykaido.llm.vault import KeyVault
from daddykaido.plugins.events import EventBus
from daddykaido.project.models import Project
from daddykaido.storage.cache import sha256_bytes
from daddykaido.storage.db import StorageDB


class HuntOrchestrator:
    """Executes resumable, polite, legally-verified asset resolution across all `asset_hunter` shots."""

    def __init__(
        self, config: AppConfig, db: StorageDB, vault: KeyVault, sources: list[AssetSource],
        fetcher: PoliteHTTPFetcher, downloader: AssetDownloader, policy: LicensePolicy,
        preview_dir: Path, style: ExtendedStyleBible | None = None, event_bus: EventBus | None = None,
        baddy: AskEngineProtocol | None = None, enable_rerank: bool = False, library_first: bool = True,
        dry_run: bool = False, max_calls: int | None = None, max_downloads: int | None = None,
        excluded_asset_ids: set[str] | None = None,
    ) -> None:
        from daddykaido.qa.feedback import QAFeedbackStore

        self.config, self.db, self.sources, self.fetcher, self.downloader, self.policy = config, db, sources, fetcher, downloader, policy
        self.library = AssetLibrary(db)
        self.feedback = QAFeedbackStore(db)
        self.preview_dir, self.style, self.baddy = preview_dir, style, baddy
        self.bus = event_bus or EventBus()
        self.enable_rerank, self.library_first, self.dry_run = enable_rerank, library_first, dry_run
        self.max_calls, self.max_downloads = max_calls, max_downloads
        self.excluded_asset_ids: set[str] = set(excluded_asset_ids or set())
        self.rerank_budget = RerankBudget(max_calls=config.hunt.max_rerank_calls)

    async def hunt_plan(
        self,
        plan: ShotPlan,
        project: Project,
        plan_path: Path | None = None,
        out_dir: Path | None = None,
        notice_cb: Callable[[str], None] | None = None,
    ) -> HuntRunReport:
        """Resolve all `produced_by == 'asset_hunter'` shots, updating `project` and saving resumable checkpoints."""
        has_shot_clips = any(c.id.startswith("clip_") for t in project.tracks if t.kind == "video" for c in t.clips)
        if not has_shot_clips and plan_path is not None and plan_path.is_file() and not self.dry_run:
            ApplyShotPlanCommand(project, shot_plan_path=str(plan_path)).execute()
        elif not self.dry_run:
            ensure_shot_placeholders(plan, project)

        plan_hash = sha256_bytes(json.dumps(plan.model_dump(mode="json"), sort_keys=True).encode("utf-8"))[:16]
        state_store = HuntStateStore(self.db, project_id=project.id, plan_hash=plan_hash)
        diversity = DiversityState(
            recent_project_uses=self.library.recent_project_usage_counts(
                current_project_id=project.id, window_projects=self.config.hunt.weights.recent_projects_window
            )
        )

        hunter_shots = [s for s in plan.shots if s.produced_by == "asset_hunter"]
        est_calls = len(hunter_shots) * 4 * max(1, len(self.sources))
        if notice_cb is not None:
            notice_cb(
                f"Hunt estimate: up to {est_calls} source API calls ({len(hunter_shots)} shots x queries x {len(self.sources)} sources; cached & library hits use 0)."
            )

        report = HuntRunReport(project_id=project.id, plan_hash=plan_hash, estimated_max_api_calls=est_calls)
        for idx, shot in enumerate(plan.shots):
            self.bus.emit("hunt.progress", {"shot_id": shot.id, "index": idx + 1, "total": len(plan.shots)})
            resumed = None if self.dry_run else state_store.is_resumable_resolved(shot.id, library=self.library)
            if resumed is not None:
                reapply_saved_result_to_project(project, shot, resumed, self.library)
                if resumed.chosen_candidate:
                    diversity.record_choice(resumed.chosen_candidate.candidate)
                report.results.append(resumed)
                continue

            if shot.produced_by != "asset_hunter":
                res = HuntResult(shot_id=shot.id, status="skipped_render_engine", reasons=["Shot produced_by='render_engine' (handled in Phase 5)."])
                if not self.dry_run:
                    state_store.save_shot_result(res)
                report.results.append(res)
                continue

            res = await self._hunt_single_shot(shot, idx, project, diversity)
            if not self.dry_run:
                state_store.save_shot_result(res)
            report.results.append(res)
            if res.status in ("resolved", "substituted"):
                self.bus.emit("hunt.resolved", {"shot_id": shot.id, "status": res.status, "asset_id": res.chosen_asset_id})
            elif res.status == "unresolved":
                msg = f"Shot '{shot.id}' UNRESOLVED: {'; '.join(res.reasons)}"
                report.warnings.append(msg)
                self.bus.emit("hunt.warning", {"shot_id": shot.id, "message": msg})

        report.actual_network_calls = self.fetcher.network_calls
        report.cache_hits = self.fetcher.cache_hits
        report.downloads_completed = self.downloader.downloads_completed
        report.resolved_count = sum(1 for r in report.results if r.status == "resolved")
        report.substituted_count = sum(1 for r in report.results if r.status == "substituted")
        report.skipped_render_engine_count = sum(1 for r in report.results if r.status == "skipped_render_engine")
        report.unresolved_count = sum(1 for r in report.results if r.status == "unresolved")

        if not self.dry_run and out_dir is not None:
            out_dir.mkdir(parents=True, exist_ok=True)
            report.credits_files = build_credits_files(
                project, out_dir=out_dir,
                credit_pexels=self.config.hunt.credit_pexels_by_default,
                credit_pixabay=self.config.hunt.credit_pixabay_by_default,
            )
            (out_dir / "hunt_report.json").write_text(json.dumps(report.model_dump(mode="json"), indent=2, ensure_ascii=False), encoding="utf-8")
        return report

    async def _hunt_single_shot(self, shot: Shot, shot_idx: int, project: Project, diversity: DiversityState) -> HuntResult:
        threshold = self.config.hunt.weights.acceptance_threshold
        attempts: list[HuntAttemptLog] = []
        best_seen: list[ScoredCandidate] = []
        orig_kind = shot_type_to_kind(shot.shot_type)

        for step_name, q_text, kind in build_query_ladder(shot):
            pool: list[Candidate] = []
            sources_used: list[str] = []

            if self.library_first:
                lib_hits = [c for c in self.library.search_candidates(q_text, kind=kind, limit=12) if self.policy.decide(c).allowed]
                if lib_hits:
                    pool.extend(lib_hits)
                    sources_used.append("library")

            can_query_net = (self.max_calls is None) or (self.fetcher.network_calls < self.max_calls)
            if can_query_net and self.sources:
                elig = [s for s in self.sources if kind in s.capabilities().kinds]
                if elig:
                    gathered = await asyncio.gather(
                        *[s.search(q_text, kind=kind, orientation=shot.queries.orientation, min_duration=shot.duration, per_page=10) for s in elig],
                        return_exceptions=True,
                    )
                    for src, out in zip(elig, gathered):
                        sources_used.append(src.capabilities().source_id)
                        if isinstance(out, list):
                            pool.extend(out)

            policy_ok = [c for c in pool if self.policy.decide(c).allowed]
            rej_aids, rej_pairs = self.feedback.rejected_exclusion_sets(project.id)
            all_rej_aids = rej_aids | self.excluded_asset_ids
            if all_rej_aids or rej_pairs:
                policy_ok = [
                    c for c in policy_ok
                    if c.source_id not in all_rej_aids
                    and f"lib_{c.source}_{c.source_id}" not in all_rej_aids
                    and str(c.raw_metadata.get("library_asset_id", "")) not in all_rej_aids
                    and (c.source, c.source_id) not in rej_pairs
                ]
            ranked = await rank_candidates_for_shot(
                policy_ok, shot=shot, active_query=q_text, style=self.style, weights=self.config.hunt.weights,
                diversity_state=diversity, preview_dir=self.preview_dir, http_client=self.fetcher.client,
                enable_rerank=self.enable_rerank, shot_index=shot_idx, baddy=self.baddy, rerank_budget=self.rerank_budget,
            )
            top_sc = ranked[0].score if ranked else 0.0
            attempts.append(
                HuntAttemptLog(
                    step=step_name, query=q_text, kind=kind, sources_queried=sources_used,
                    candidates_found=len(pool), policy_passed=len(policy_ok), best_score=top_sc,
                )
            )
            if ranked and (not best_seen or ranked[0].score > best_seen[0].score):
                best_seen = ranked[:6]

            passing = [sc for sc in ranked if sc.score >= threshold]
            if not passing:
                continue

            if self.dry_run:
                chosen = passing[0]
                diversity.record_choice(chosen.candidate)
                st = "substituted" if kind != orig_kind else "resolved"
                return HuntResult(
                    shot_id=shot.id, status=st, chosen_candidate=chosen, backups=passing[1:3],
                    top_candidates=ranked[:5], attempts=attempts, reasons=chosen.reasons, warnings=chosen.warnings,
                )

            resolved_res = await download_winner_and_backup(
                shot, passing, ranked[:5], attempts, q_text, kind, orig_kind, project, diversity,
                sources=self.sources, downloader=self.downloader, library=self.library,
                download_backup=self.config.hunt.download_backup_per_shot,
                min_slowdown=self.config.hunt.weights.min_slowdown_factor, max_downloads=self.max_downloads,
            )
            if resolved_res is not None:
                return resolved_res

        has_render_fb = any(fb.produced_by == "render_engine" or fb.shot_type in ("text_card", "abstract_loop") for fb in shot.fallback_chain)
        if has_render_fb and not self.dry_run and (self.max_downloads is None or self.downloader.downloads_completed < self.max_downloads):
            fb_type = next((fb.shot_type for fb in shot.fallback_chain if fb.produced_by == "render_engine"), "text_card")
            aid = f"pending_{shot.id}"
            ResolveAssetCommand(
                project, shot_id=shot.id, asset_id=aid, file_path=f"pending://render_engine/{fb_type}/{shot.id}",
                asset_type="video", status="pending", license_id="generated", source_name="render_engine",
            ).execute()
            return HuntResult(
                shot_id=shot.id, status="substituted", chosen_asset_id=aid, top_candidates=best_seen, attempts=attempts,
                substituted_shot_type=fb_type, substituted_produced_by="render_engine",
                reasons=[f"No stock media passed threshold; substituted to render_engine '{fb_type}'."],
            )

        if not self.dry_run:
            ResolveAssetCommand(
                project, shot_id=shot.id, asset_id=f"unresolved_{shot.id}", file_path=f"pending://unresolved/{shot.id}",
                asset_type="video", status="unresolved", license_id="unknown", source_name="none",
            ).execute()
        return HuntResult(
            shot_id=shot.id, status="unresolved", top_candidates=best_seen, attempts=attempts,
            reasons=["Exhausted query ladder, sources, and download budget without resolving a valid licensed asset."],
        )


async def run_hunt_pipeline(
    plan: ShotPlan, project: Project, config: AppConfig | None = None, vault: KeyVault | None = None,
    db: StorageDB | None = None, explicit_sources: list[str] | None = None, policy_preset: PolicyPreset | None = None,
    style: ExtendedStyleBible | None = None, enable_rerank: bool | None = None, library_first: bool | None = None,
    dry_run: bool = False, max_calls: int | None = None, max_downloads: int | None = None,
    plan_path: Path | None = None, out_dir: Path | None = None, baddy: AskEngineProtocol | None = None,
    event_bus: EventBus | None = None, transport: httpx.AsyncBaseTransport | None = None,
    notice_cb: Callable[[str], None] | None = None, excluded_asset_ids: set[str] | None = None,
) -> HuntRunReport:
    """High-level async entrypoint wiring SQLite cache, rate limiter, HTTP client, sources, downloader, and HuntOrchestrator."""
    cfg = config or load_config()
    ws = cfg.ensure_workspace()
    store_db = db or StorageDB(cfg.resolved_sqlite_path())
    kv = vault or KeyVault(secrets_path=cfg.secrets_file)
    policy = LicensePolicy.from_hunt_config(cfg.hunt, override_preset=policy_preset)
    http_cache = SourceHTTPCache(store_db, ttl_hours_by_source={k: v.cache_ttl_hours for k, v in cfg.hunt.sources.items()})
    limiter = SourceRateLimiter(limits=cfg.hunt.sources, db=store_db)

    async with create_hunt_http_client(contact=cfg.contact, transport=transport) as client:
        fetcher = PoliteHTTPFetcher(client=client, limiter=limiter, cache=http_cache)
        sources = select_enabled_sources(cfg, kv, fetcher, policy, explicit_sources=explicit_sources, fake_media_dir=ws.cache / "fake_media")
        downloader = AssetDownloader(
            assets_dir=ws.assets, client=client, max_concurrent=cfg.hunt.max_concurrent_downloads,
            max_size_mb=cfg.hunt.weights.max_file_size_mb, timeout_seconds=cfg.hunt.download_timeout_seconds,
        )
        orch = HuntOrchestrator(
            config=cfg, db=store_db, vault=kv, sources=sources, fetcher=fetcher, downloader=downloader,
            policy=policy, preview_dir=ws.cache / "hunt_previews", style=style, event_bus=event_bus, baddy=baddy,
            enable_rerank=cfg.hunt.enable_llm_rerank if enable_rerank is None else enable_rerank,
            library_first=cfg.hunt.library_first if library_first is None else library_first,
            dry_run=dry_run, max_calls=max_calls, max_downloads=max_downloads, excluded_asset_ids=excluded_asset_ids,
        )
        return await orch.hunt_plan(plan, project, plan_path=plan_path, out_dir=out_dir or (ws.output / f"hunt_{project.id}"), notice_cb=notice_cb)
