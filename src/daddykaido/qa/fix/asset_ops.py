"""Asset & timeline helper primitives supporting `qa/fix/executor.py`."""

from __future__ import annotations

import json
from pathlib import Path

from daddykaido.brain.llm_call import _run_coro_sync
from daddykaido.brain.models import FallbackStep, Orientation, Shot, ShotPlan, ShotQueries
from daddykaido.config import AppConfig
from daddykaido.hunt.apply import ResolveAssetCommand, SwapAssetCommand, _find_clip_for_shot
from daddykaido.hunt.hunter import run_hunt_pipeline
from daddykaido.hunt.library import AssetLibrary
from daddykaido.llm.vault import KeyVault
from daddykaido.project.models import Keyframe, Project, snap_to_frame
from daddykaido.qa.feedback import QAFeedbackStore
from daddykaido.storage.db import StorageDB


def motion_to_keyframes(motion: str, duration: float, fps: float) -> list[Keyframe]:
    """Build keyframe curve on a `Clip` matching the requested Phase 5 camera motion direction."""
    end_t = snap_to_frame(max(0.1, duration), fps)
    if motion == "push_in":
        return [Keyframe(property="scale", time=0.0, value=1.0, easing="ease_in_out"), Keyframe(property="scale", time=end_t, value=1.10, easing="ease_in_out")]
    if motion == "pull_out":
        return [Keyframe(property="scale", time=0.0, value=1.10, easing="ease_in_out"), Keyframe(property="scale", time=end_t, value=1.0, easing="ease_in_out")]
    if motion == "pan_left":
        return [Keyframe(property="x", time=0.0, value=18.0, easing="linear"), Keyframe(property="x", time=end_t, value=-18.0, easing="linear")]
    if motion == "pan_right":
        return [Keyframe(property="x", time=0.0, value=-18.0, easing="linear"), Keyframe(property="x", time=end_t, value=18.0, easing="linear")]
    if motion == "drift":
        return [Keyframe(property="scale", time=0.0, value=1.0, easing="ease_in_out"), Keyframe(property="scale", time=end_t, value=1.03, easing="ease_in_out")]
    return []


def reflow_video_track_contiguous(project: Project) -> None:
    """Keep primary video track strictly contiguous (`0.0s .. sum(durations)`) on exact frame boundaries."""
    fps = project.meta.fps
    for trk in project.tracks:
        if trk.kind != "video" or not trk.clips:
            continue
        cursor = 0.0
        for clp in trk.clips:
            clp.start = snap_to_frame(cursor, fps)
            clp.duration = max(snap_to_frame(0.5, fps), snap_to_frame(clp.duration, fps))
            cursor += clp.duration
        break
    project.recalculate_duration()


def swap_shot_from_backup_or_library(
    project: Project,
    shot_id: str,
    backup_index: int,
    db: StorageDB | None,
    feedback: QAFeedbackStore | None,
) -> bool:
    """Swap `shot_id` to its pre-downloaded Hunter backup or another non-rejected `AssetLibrary` item."""
    clip = _find_clip_for_shot(project, shot_id)
    if clip is None or db is None:
        return False
    old_aid = clip.asset_id
    if feedback is not None and old_aid:
        old_asset = project.assets.get(old_aid)
        feedback.reject_asset(
            project.id, old_aid, reason="swapped_by_qa", source=(old_asset.source_name if old_asset else ""), author=(old_asset.author if old_asset else "")
        )
    rej_aids, _ = feedback.rejected_exclusion_sets(project.id) if feedback else (set(), set())
    lib = AssetLibrary(db)

    with db.connection() as conn:
        row = conn.execute("SELECT result_json FROM hunt_state WHERE project_id = ? AND shot_id = ?", (project.id, shot_id)).fetchone()
    cand_aids: list[str] = []
    if row is not None:
        try:
            b_ids = list(json.loads(str(row["result_json"])).get("backup_asset_ids") or [])
            if backup_index < len(b_ids):
                cand_aids.append(str(b_ids[backup_index]))
            cand_aids.extend(str(x) for x in b_ids if str(x) not in cand_aids)
        except Exception:
            pass

    with db.connection() as conn:
        lib_rows = conn.execute("SELECT asset_id FROM asset_library ORDER BY last_used_ts DESC LIMIT 20").fetchall()
    for lr in lib_rows:
        aid = str(lr["asset_id"])
        if aid != old_aid and aid not in rej_aids and aid not in cand_aids:
            cand_aids.append(aid)

    for target_aid in cand_aids:
        if target_aid in rej_aids or target_aid == old_aid:
            continue
        if target_aid in project.assets and Path(project.assets[target_aid].path).is_file():
            SwapAssetCommand(project, shot_id=shot_id, new_asset_id=target_aid).execute()
            return True
        lib_info = lib.get(target_aid)
        if lib_info and Path(str(lib_info["local_path"])).is_file():
            ResolveAssetCommand(
                project, shot_id=shot_id, asset_id=target_aid, file_path=str(lib_info["local_path"]),
                proxy_path=str(lib_info.get("proxy_path") or ""), thumbnail_path=str(lib_info.get("thumbnail_path") or ""),
                asset_type=str(lib_info["kind"]), duration=float(lib_info.get("duration") or 0.0),
                width=int(lib_info.get("width") or 0), height=int(lib_info.get("height") or 0),
                fps=float(lib_info.get("fps") or 0.0), sha256=str(lib_info.get("sha256") or ""),
                license_id=str(lib_info["license_id"]), license_url=str(lib_info.get("license_url") or ""),
                author=str(lib_info.get("author") or ""), source_name=str(lib_info["source"]),
                source_url=str(lib_info.get("page_url") or ""),
                attribution_required=bool(lib_info.get("attribution_required")),
                requires_credit_text=bool(lib_info.get("requires_credit_text")),
                retrieved_at=str(lib_info.get("retrieved_at") or ""),
            ).execute()
            return True
    return False


def rehunt_single_shot(
    project: Project,
    shot_id: str,
    queries: list[str],
    exclude_asset_ids: list[str],
    config: AppConfig,
    db: StorageDB,
    vault: KeyVault,
    explicit_sources: list[str] | None = None,
) -> bool:
    """Re-run Phase 4 Hunter on a single shot while recording & excluding all rejected asset IDs."""
    clip = _find_clip_for_shot(project, shot_id)
    if clip is None:
        return False
    feedback = QAFeedbackStore(db)
    old_aid = clip.asset_id
    excl_set = {a for a in [old_aid, *exclude_asset_ids] if a}
    for ex_id in excl_set:
        old_a = project.assets.get(ex_id)
        feedback.reject_asset(
            project.id, ex_id, reason="qa_rehunt", source=(old_a.source_name if old_a else ""), author=(old_a.author if old_a else "")
        )

    with db.connection() as conn:
        conn.execute("DELETE FROM hunt_state WHERE project_id = ? AND shot_id = ?", (project.id, shot_id))

    orientation: Orientation = "portrait" if project.meta.height >= project.meta.width else "landscape"
    primary_q = queries[0] if queries else "cinematic studio documentary broll"
    alt_qs = list(queries[1:4])
    while len(alt_qs) < 3:
        alt_qs.append(f"{primary_q} variation {len(alt_qs) + 1}")

    one_shot = Shot(
        id=shot_id, beat_id="qa_rehunt", start=clip.start, end=round(clip.start + clip.duration, 3),
        duration=clip.duration, narration_text=primary_q, visual_intent=primary_q,
        shot_type="stock_video", produced_by="asset_hunter",
        queries=ShotQueries(primary=primary_q, alternates=alt_qs, orientation=orientation),
        camera_motion="push_in",
        fallback_chain=[
            FallbackStep(shot_type="stock_image", query=alt_qs[0], produced_by="asset_hunter"),
            FallbackStep(shot_type="text_card", query=primary_q[:40], produced_by="render_engine"),
        ],
    )
    mini_plan = ShotPlan(
        project_id=project.id,
        format="short" if orientation == "portrait" else "long",
        total_duration=max(clip.duration, project.meta.duration or clip.duration),
        shots=[one_shot],
    )
    rep = _run_coro_sync(
        run_hunt_pipeline(
            mini_plan, project, config=config, vault=vault, db=db,
            explicit_sources=explicit_sources, library_first=True, excluded_asset_ids=excl_set,
        )
    )
    return bool(rep.results and rep.results[0].status in ("resolved", "substituted"))
