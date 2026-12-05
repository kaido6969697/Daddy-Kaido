"""Query ladder, active source selector, and `HuntRunReport` model for Phase 4 Asset Hunter."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from daddykaido.brain.models import Shot, ShotPlan
from daddykaido.config import AppConfig
from daddykaido.hunt.apply import ResolveAssetCommand
from daddykaido.hunt.http import PoliteHTTPFetcher
from daddykaido.hunt.download import AssetDownloader, DownloadedAssetInfo
from daddykaido.hunt.library import AssetLibrary
from daddykaido.hunt.models import HuntResult, MediaKind, ScoredCandidate
from daddykaido.hunt.policy import LicensePolicy
from daddykaido.hunt.rank.diversity import DiversityState
from daddykaido.hunt.sources import BUILTIN_SOURCE_SPECS, AssetSource, instantiate_source
from daddykaido.llm.vault import KeyVault
from daddykaido.project.models import Asset, Clip, Project, Track, snap_to_frame

COMMON_ADJECTIVES: frozenset[str] = frozenset(
    {
        "cinematic", "dramatic", "dark", "bright", "glowing", "gleaming", "vintage", "antique",
        "modern", "clean", "moody", "aerial", "macro", "close", "closeup", "slow", "fast", "warm", "cold",
    }
)


class HuntRunReport(BaseModel):
    """Summary & per-shot outcomes produced by a Phase 4 `run_hunt` invocation."""

    project_id: str
    plan_hash: str
    estimated_max_api_calls: int = 0
    actual_network_calls: int = 0
    cache_hits: int = 0
    downloads_completed: int = 0
    resolved_count: int = 0
    substituted_count: int = 0
    skipped_render_engine_count: int = 0
    unresolved_count: int = 0
    results: list[HuntResult] = Field(default_factory=list)
    credits_files: dict[str, Any] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)


def broaden_query(primary: str) -> str:
    """Drop decorative adjectives and shorten to 1-2 core nouns as a last-resort broadened query."""
    tokens = [w for w in primary.strip().split() if w.lower() not in COMMON_ADJECTIVES]
    if len(tokens) >= 2:
        return " ".join(tokens[:2])
    return tokens[0] if tokens else primary.strip()


def shot_type_to_kind(shot_type: str) -> MediaKind:
    """Map ShotType to visual MediaKind ('video' vs 'image')."""
    return "image" if shot_type in ("stock_image", "archive_photo") else "video"


def build_query_ladder(shot: Shot) -> list[tuple[str, str, MediaKind]]:
    """Build ordered `(step_label, query_text, media_kind)` ladder for a shot."""
    base_kind = shot_type_to_kind(shot.shot_type)
    ladder: list[tuple[str, str, MediaKind]] = []
    seen: set[tuple[str, str]] = set()

    def _push(step: str, q: str, k: MediaKind) -> None:
        clean = q.strip()
        if clean and (clean.lower(), k) not in seen:
            seen.add((clean.lower(), k))
            ladder.append((step, clean, k))

    _push("primary", shot.queries.primary, base_kind)
    for i, alt in enumerate(shot.queries.alternates):
        _push(f"alt_{i + 1}", alt, base_kind)
    for j, fb in enumerate(shot.fallback_chain):
        if fb.produced_by == "asset_hunter" or fb.shot_type in ("stock_video", "stock_image", "archive_photo"):
            _push(f"fallback_{j + 1}", fb.query or shot.queries.primary, shot_type_to_kind(fb.shot_type))
    _push("broadened", broaden_query(shot.queries.primary), base_kind)
    if base_kind == "video":
        _push("image_ken_burns", shot.queries.primary, "image")
    return ladder


def select_enabled_sources(
    config: AppConfig,
    vault: KeyVault,
    fetcher: PoliteHTTPFetcher,
    policy: LicensePolicy,
    explicit_sources: list[str] | None = None,
    fake_media_dir: Path | None = None,
) -> list[AssetSource]:
    """Instantiate active visual sources respecting `--sources`, config toggles, and required API keys."""
    wanted = [s.strip().lower() for s in explicit_sources if s.strip()] if explicit_sources is not None else None
    active: list[AssetSource] = []
    for spec in BUILTIN_SOURCE_SPECS:
        sid = spec.source_id
        if wanted is not None:
            if sid not in wanted:
                continue
        else:
            src_cfg = config.hunt.sources.get(sid)
            if src_cfg is not None and not src_cfg.enabled:
                continue
            if src_cfg is None and not spec.default_enabled:
                continue
            if spec.needs_key and not vault.get_service_keys(sid, key_env_var=spec.key_env_var):
                continue

        active.append(
            instantiate_source(
                sid, fetcher=fetcher, policy=policy, vault=vault, config=config, fake_media_dir=fake_media_dir
            )
        )
    return active


def ensure_shot_placeholders(plan: ShotPlan, project: Project) -> None:
    """Ensure every shot in `plan` has a placeholder `clip_<shot.id>` + `pending_<shot.id>` on `project`."""
    v_track = next((t for t in project.tracks if t.kind == "video"), None)
    if v_track is None:
        v_track = Track(id="v1", name="Planned Visuals", kind="video")
        project.tracks.insert(0, v_track)
    existing_clip_ids = {c.id for t in project.tracks if t.kind == "video" for c in t.clips}
    fps = project.meta.fps
    for sh in plan.shots:
        cid = f"clip_{sh.id}"
        if cid in existing_clip_ids:
            continue
        s_start = snap_to_frame(sh.start, fps)
        s_end = snap_to_frame(sh.end, fps)
        s_dur = max(snap_to_frame(1.0 / fps, fps), snap_to_frame(s_end - s_start, fps))
        aid = f"pending_{sh.id}"
        atype = "image" if sh.shot_type in ("stock_image", "archive_photo") else "video"
        if aid not in project.assets:
            project.assets[aid] = Asset(
                id=aid, path=f"pending://{sh.produced_by}/{sh.shot_type}/{sh.id}", type=atype,
                duration=s_dur if atype == "video" else None, license="pending_resolution", status="pending", shot_id=sh.id,
            )
        v_track.clips.append(Clip(id=cid, asset_id=aid, start=s_start, duration=s_dur, in_point=0.0, out_point=s_dur if atype == "video" else None))
    project.recalculate_duration()


def reapply_saved_result_to_project(project: Project, shot: Shot, res: HuntResult, library: AssetLibrary) -> None:
    """Re-bind a resumed `HuntResult` onto `project` if the project file was not yet saved before interruption."""
    if res.chosen_asset_id and res.chosen_asset_id not in project.assets:
        row = library.get(res.chosen_asset_id)
        if row and Path(str(row["local_path"])).is_file():
            ResolveAssetCommand(
                project, shot_id=shot.id, asset_id=res.chosen_asset_id, file_path=str(row["local_path"]),
                proxy_path=str(row.get("proxy_path") or ""), thumbnail_path=str(row.get("thumbnail_path") or ""),
                asset_type=str(row["kind"]), duration=float(row.get("duration") or 0.0), width=int(row.get("width") or 0),
                height=int(row.get("height") or 0), fps=float(row.get("fps") or 0.0), sha256=str(row.get("sha256") or ""),
                license_id=str(row["license_id"]), license_url=str(row.get("license_url") or ""), author=str(row.get("author") or ""),
                source_name=str(row["source"]), source_url=str(row.get("page_url") or ""),
                attribution_required=bool(row.get("attribution_required")), requires_credit_text=bool(row.get("requires_credit_text")),
                retrieved_at=str(row.get("retrieved_at") or ""),
            ).execute()


async def download_winner_and_backup(
    shot: Shot,
    passing: list[ScoredCandidate],
    top_5: list[ScoredCandidate],
    attempts: list[Any],
    query: str,
    kind: MediaKind,
    orig_kind: MediaKind,
    project: Project,
    diversity: DiversityState,
    sources: list[AssetSource],
    downloader: AssetDownloader,
    library: AssetLibrary,
    download_backup: bool = True,
    min_slowdown: float = 0.75,
    max_downloads: int | None = None,
) -> HuntResult | None:
    """Download & probe the best passing candidate (+ at most 1 backup) and resolve the shot on `project`."""
    src_map = {s.capabilities().source_id: s for s in sources}
    winner_sc: ScoredCandidate | None = None
    winner_aid: str | None = None
    winner_dl: DownloadedAssetInfo | None = None
    backups_sc: list[ScoredCandidate] = []
    backup_aids: list[str] = []

    for sc in passing[:4]:
        if max_downloads is not None and downloader.downloads_completed >= max_downloads:
            break
        cand = sc.candidate
        if cand.source in src_map and (not cand.renditions or cand.source == "fake"):
            cand = await src_map[cand.source].resolve(cand)
        r_url = cand.renditions[0].url if (cand.source == "fake" and cand.renditions) else (sc.score_breakdown.chosen_rendition_url or (cand.renditions[0].url if cand.renditions else ""))
        if not r_url:
            continue
        try:
            dl = await downloader.download_and_verify(cand, r_url)
        except Exception as exc:
            sc.warnings.append(f"Download/verify failed: {exc}")
            continue

        aid = library.register_downloaded_candidate(
            cand, dl, matched_query=query, project_id=project.id if winner_sc is None else "", shot_id=shot.id if winner_sc is None else "",
        )
        if winner_sc is None:
            winner_sc, winner_aid, winner_dl = sc.model_copy(update={"candidate": cand}), aid, dl
            if not download_backup:
                break
        else:
            backups_sc.append(sc.model_copy(update={"candidate": cand}))
            backup_aids.append(aid)
            break

    if winner_sc is None or winner_aid is None or winner_dl is None:
        return None

    cand = winner_sc.candidate
    cand.phash = winner_dl.phash or cand.phash
    diversity.record_choice(cand)
    ResolveAssetCommand(
        project, shot_id=shot.id, asset_id=winner_aid, file_path=winner_dl.local_path, proxy_path=winner_dl.proxy_path,
        thumbnail_path=winner_dl.thumbnail_path, asset_type=cand.kind, duration=winner_dl.duration, width=winner_dl.width,
        height=winner_dl.height, fps=winner_dl.fps, sha256=winner_dl.sha256, license_id=cand.license.id,
        license_url=cand.license.url, author=cand.author, source_name=cand.source, source_url=cand.page_url,
        attribution_required=cand.license.attribution_required, requires_credit_text=cand.license.requires_credit_text,
        retrieved_at=cand.retrieved_at, min_slowdown=min_slowdown,
    ).execute()
    st = "substituted" if kind != orig_kind else "resolved"
    return HuntResult(
        shot_id=shot.id, status=st, chosen_asset_id=winner_aid, chosen_candidate=winner_sc, backups=backups_sc,
        backup_asset_ids=backup_aids, top_candidates=top_5, attempts=attempts, reasons=winner_sc.reasons,
        warnings=winner_sc.warnings, substituted_shot_type="stock_image" if st == "substituted" else None,
    )
