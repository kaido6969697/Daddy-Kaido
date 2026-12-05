"""Fix Executor: applies validated `FixAction`s via undoable commands & Hunter (honoring rejected assets) and tracks dirty shots."""

from __future__ import annotations

from typing import Any

from daddykaido.brain.models import infer_produced_by
from daddykaido.commands.clips import SplitClipCommand
from daddykaido.commands.effects import AddTransitionCommand
from daddykaido.commands.tracks import SetStyleCommand
from daddykaido.config import AppConfig, load_config
from daddykaido.hunt.apply import ResolveAssetCommand, _find_clip_for_shot, pick_best_video_segment
from daddykaido.llm.vault import KeyVault
from daddykaido.project.models import Project, snap_to_frame
from daddykaido.qa.feedback import QAFeedbackStore
from daddykaido.qa.fix.asset_ops import (
    motion_to_keyframes,
    reflow_video_track_contiguous,
    rehunt_single_shot,
    swap_shot_from_backup_or_library,
)
from daddykaido.qa.fix.vocabulary import validate_fix_action
from daddykaido.qa.models import FixAction
from daddykaido.render.commands import SetExportCommand
from daddykaido.storage.db import StorageDB


def apply_single_fix_action(
    fx_raw: FixAction,
    project: Project,
    *,
    config: AppConfig | None = None,
    db: StorageDB | None = None,
    vault: KeyVault | None = None,
    explicit_sources: list[str] | None = None,
) -> tuple[bool, set[str]]:
    """Apply a single validated `FixAction` onto `project` and return `(applied_ok, dirty_shot_ids)`."""
    fx = validate_fix_action(fx_raw)
    cfg = config or load_config()
    store_db = db or StorageDB(cfg.resolved_sqlite_path())
    kv = vault or KeyVault(secrets_path=cfg.secrets_file)
    feedback = QAFeedbackStore(store_db)
    fps = project.meta.fps
    dirty: set[str] = set()

    if fx.action == "swap_to_backup_asset":
        ok = swap_shot_from_backup_or_library(project, fx.target, int(fx.params.get("backup_index", 0)), store_db, feedback)
        if not ok:
            ok = rehunt_single_shot(project, fx.target, [], [], cfg, store_db, kv, explicit_sources=explicit_sources)
        if ok:
            dirty.add(fx.target)
        return ok, dirty

    if fx.action == "rehunt_shot":
        ok = rehunt_single_shot(
            project, fx.target, list(fx.params.get("queries") or []), list(fx.params.get("exclude_asset_ids") or []),
            cfg, store_db, kv, explicit_sources=explicit_sources,
        )
        if ok:
            dirty.add(fx.target)
        return ok, dirty

    if fx.action == "trim_asset_segment":
        clip = _find_clip_for_shot(project, fx.target)
        if clip is None:
            return False, dirty
        asset = project.assets.get(clip.asset_id)
        src_dur = float(asset.duration or 0.0) if asset else 0.0
        shift = float(fx.params.get("shift_seconds", 0.5))
        if src_dur > clip.duration + 0.1:
            new_in = snap_to_frame(max(0.0, min(src_dur - clip.duration, clip.in_point + shift)), fps)
            clip.in_point, clip.out_point = new_in, snap_to_frame(new_in + clip.duration, fps)
        else:
            clip.in_point, clip.out_point, clip.speed = pick_best_video_segment(max(src_dur, clip.duration), clip.duration, fps=fps)
        dirty.add(fx.target)
        return True, dirty

    if fx.action in ("replace_with_generated", "change_shot_type"):
        st = str(fx.params.get("shot_type", "text_card"))
        if infer_produced_by(st) == "render_engine":  # type: ignore[arg-type]
            aid = f"gen_{fx.target}"
            ResolveAssetCommand(
                project, shot_id=fx.target, asset_id=aid, file_path=f"pending://render_engine/{st}/{fx.target}",
                asset_type="video", status="pending", license_id="generated", source_name="render_engine",
            ).execute()
            headline = str(fx.params.get("headline", "")).strip()
            if headline and aid in project.assets:
                project.assets[aid].attribution = headline
            dirty.add(fx.target)
            return True, dirty
        ok = rehunt_single_shot(project, fx.target, [], [], cfg, store_db, kv, explicit_sources=explicit_sources)
        if ok:
            dirty.add(fx.target)
        return ok, dirty

    if fx.action == "change_camera_motion":
        clip = _find_clip_for_shot(project, fx.target)
        if clip is None:
            return False, dirty
        clip.keyframes = motion_to_keyframes(str(fx.params.get("motion", "push_in")), clip.duration, fps)
        dirty.add(fx.target)
        return True, dirty

    if fx.action == "reorder_motion_directions":
        pattern = list(fx.params.get("pattern") or ["push_in", "pull_out", "pan_right", "drift", "pan_left"])
        v_tracks = [t for t in project.tracks if t.kind == "video" and t.clips]
        if not v_tracks:
            return False, dirty
        for idx, clp in enumerate(v_tracks[0].clips):
            clp.keyframes = motion_to_keyframes(pattern[idx % len(pattern)], clp.duration, fps)
            sid = (project.assets.get(clp.asset_id).shot_id if clp.asset_id in project.assets else None) or clp.id.removeprefix("clip_")
            dirty.add(sid)
        return True, dirty

    if fx.action == "change_transition":
        clip = _find_clip_for_shot(project, fx.target)
        if clip is None:
            return False, dirty
        tr_name = str(fx.params.get("transition", "cut"))
        if tr_name == "cut":
            clip.transition_out = None
        else:
            AddTransitionCommand(
                project, clip_id=clip.id, position="out", plugin=f"{tr_name}_transition", duration=float(fx.params.get("duration", 0.25))
            ).execute()
        dirty.add(fx.target)
        return True, dirty

    if fx.action == "adjust_shot_duration":
        clip = _find_clip_for_shot(project, fx.target)
        if clip is None:
            return False, dirty
        clip.duration = max(0.6, snap_to_frame(clip.duration + float(fx.params.get("delta_seconds", 0.0)), fps))
        reflow_video_track_contiguous(project)
        dirty.add(fx.target)
        return True, dirty

    if fx.action == "split_shot":
        clip = _find_clip_for_shot(project, fx.target)
        if clip is None or clip.duration < 1.4:
            return False, dirty
        split_at = snap_to_frame(clip.start + clip.duration * float(fx.params.get("ratio", 0.5)), fps)
        SplitClipCommand(project, clip_id=clip.id, split_time=split_at).execute()
        dirty.add(fx.target)
        return True, dirty

    if fx.action == "merge_shots":
        v_tracks = [t for t in project.tracks if t.kind == "video" and t.clips]
        c1 = _find_clip_for_shot(project, fx.target)
        c2 = _find_clip_for_shot(project, str(fx.params.get("with_shot_id", "")))
        if not v_tracks or c1 is None or c2 is None or c1.id == c2.id:
            return False, dirty
        c1.duration = snap_to_frame(c1.duration + c2.duration, fps)
        v_tracks[0].clips = [c for c in v_tracks[0].clips if c.id != c2.id]
        reflow_video_track_contiguous(project)
        dirty.add(fx.target)
        return True, dirty

    if fx.action == "adjust_grade":
        new_grade = fx.params.get("grade") or ("crisp_neutral" if project.style.grade == "neutral" else project.style.grade)
        SetStyleCommand(project, grade=str(new_grade)).execute()
        project.export["qa_grade_offsets"] = {
            "brightness": float(fx.params.get("brightness_delta", 0.0)),
            "contrast": float(fx.params.get("contrast_delta", 0.0)),
            "saturation": float(fx.params.get("saturation_delta", 0.0)),
        }
        return True, dirty

    if fx.action == "change_caption_style":
        st_id = str(fx.params.get("style_id", "highlight_box"))
        SetStyleCommand(project, caption_style=st_id).execute()
        SetExportCommand(project, caption_style=st_id).execute()
        return True, dirty

    if fx.action == "move_caption":
        project.export["caption_margin_v"] = int(fx.params.get("margin_v", 240))
        return True, dirty

    if fx.action == "adjust_music_gain":
        cur_off = float(project.export.get("music_gain_offset_db", 0.0))
        delta_db = float(fx.params.get("delta_db", -6.0))
        project.export["music_gain_offset_db"] = round(cur_off + delta_db, 2)
        for trk in project.tracks:
            if trk.kind == "audio":
                for ac in trk.audio_clips:
                    ac.ducking = True
                    ac.volume = round(max(0.05, ac.volume * (10.0 ** (delta_db / 20.0))), 4)
        return True, dirty

    if fx.action == "adjust_sfx_density":
        project.export["sfx_density_scale"] = float(fx.params.get("density_scale", 0.5))
        return True, dirty

    return False, dirty


def execute_fix_actions(
    fixes: list[FixAction],
    project: Project,
    *,
    config: AppConfig | None = None,
    db: StorageDB | None = None,
    vault: KeyVault | None = None,
    explicit_sources: list[str] | None = None,
) -> tuple[list[FixAction], list[dict[str, Any]], set[str]]:
    """Execute a batch of guarded `FixAction`s, returning `(applied, failed, dirty_shot_ids)`."""
    applied: list[FixAction] = []
    failed: list[dict[str, Any]] = []
    dirty_shots: set[str] = set()
    for fx in fixes:
        try:
            ok, d_ids = apply_single_fix_action(fx, project, config=config, db=db, vault=vault, explicit_sources=explicit_sources)
            if ok:
                applied.append(fx)
                dirty_shots |= d_ids
            else:
                failed.append({"fix": fx.model_dump(mode="json"), "reason": "Action returned False (no matching target or backup)."})
        except Exception as exc:
            failed.append({"fix": fx.model_dump(mode="json"), "reason": str(exc)})
    return applied, failed, dirty_shots
