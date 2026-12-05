"""Phase-1 end-to-end smoke renderer: single visual track (video/image clips + trims) + single audio track to MP4."""

from __future__ import annotations

from pathlib import Path

from daddykaido.errors import MediaError
from daddykaido.media.ffmpeg import run_ffmpeg
from daddykaido.project.models import Asset, AudioClip, Clip, Project


def _require_existing_asset(project: Project, asset_id: str) -> tuple[Asset, Path]:
    asset = project.assets.get(asset_id)
    if asset is None:
        raise MediaError(
            f"Smoke render missing asset '{asset_id}' in project.assets.",
            fix_hint="Register all referenced assets before rendering.",
        )
    if asset.status in ("pending", "unresolved"):
        raise MediaError(
            f"Cannot render clip referencing '{asset_id}' because asset status is '{asset.status}'.",
            fix_hint="Resolve all pending/unresolved shot assets via 'daddykaido hunt' before rendering.",
        )
    resolved = Path(asset.path).expanduser().resolve()
    if not resolved.is_file():
        raise MediaError(
            f"Asset file '{resolved}' does not exist on disk.",
            fix_hint="Check the file path for asset_id '" + asset_id + "'.",
        )
    return asset, resolved


def render_smoke(
    project: Project,
    output_path: Path | str,
    timeout_seconds: float = 300.0,
) -> Path:
    """Render first non-muted video track (video/image clips + trims + black gaps) and first audio track to H.264/AAC MP4."""
    project.recalculate_duration()
    target = Path(output_path).expanduser().resolve()
    target.parent.mkdir(parents=True, exist_ok=True)

    video_track = next((t for t in project.tracks if t.kind == "video" and not t.muted and t.clips), None)
    audio_track = next((t for t in project.tracks if t.kind == "audio" and not t.muted and t.audio_clips), None)

    if video_track is None:
        raise MediaError(
            "Smoke render requires at least one non-muted video track containing at least one clip.",
            fix_hint="Add a video track and at least one video or image clip before running render-smoke.",
        )

    w, h = project.meta.width, project.meta.height
    fps = max(1, int(round(project.meta.fps)))
    ordered_vclips: list[Clip] = sorted(video_track.clips, key=lambda c: c.start)

    inputs: list[str] = []
    filter_parts: list[str] = []
    concat_v_labels: list[str] = []
    input_idx = 0
    cursor = 0.0

    for seg_i, clip in enumerate(ordered_vclips):
        if clip.start - cursor > 1e-3:
            gap_dur = clip.start - cursor
            gap_lbl = f"[vgap{seg_i}]"
            filter_parts.append(
                f"color=c=black:s={w}x{h}:r={fps}:d={gap_dur:.4f},format=yuv420p,setsar=1{gap_lbl}"
            )
            concat_v_labels.append(gap_lbl)

        asset, file_path = _require_existing_asset(project, clip.asset_id)
        if asset.type == "image":
            inputs.extend(["-loop", "1", "-t", f"{clip.duration:.4f}", "-i", str(file_path)])
        else:
            inputs.extend(["-i", str(file_path)])

        v_lbl = f"[vseg{seg_i}]"
        src_end = clip.in_point + clip.duration * clip.speed
        scale_pad = (
            f"scale={w}:{h}:force_original_aspect_ratio=decrease,"
            f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:color=black,fps={fps},format=yuv420p,setsar=1"
        )
        if asset.type == "image":
            filter_parts.append(
                f"[{input_idx}:v]trim=duration={clip.duration:.4f},setpts=PTS-STARTPTS,{scale_pad}{v_lbl}"
            )
        else:
            pts_expr = "PTS-STARTPTS" if abs(clip.speed - 1.0) < 1e-4 else f"(PTS-STARTPTS)/{clip.speed:.4f}"
            filter_parts.append(
                f"[{input_idx}:v]trim=start={clip.in_point:.4f}:end={src_end:.4f},setpts={pts_expr},{scale_pad}{v_lbl}"
            )
        concat_v_labels.append(v_lbl)
        input_idx += 1
        cursor = clip.start + clip.duration

    total_video_dur = max(cursor, project.meta.duration, 0.1)
    if len(concat_v_labels) == 1:
        filter_parts.append(f"{concat_v_labels[0]}null[vout]")
    else:
        joined = "".join(concat_v_labels)
        filter_parts.append(f"{joined}concat=n={len(concat_v_labels)}:v=1:a=0[vout]")

    if audio_track is not None:
        ordered_aclips: list[AudioClip] = sorted(audio_track.audio_clips, key=lambda c: c.start)
        mix_labels: list[str] = ["[abase]"]
        filter_parts.append(
            f"anullsrc=channel_layout=stereo:sample_rate=44100:d={total_video_dur:.4f}[abase]"
        )
        for a_i, aclip in enumerate(ordered_aclips):
            _, a_path = _require_existing_asset(project, aclip.asset_id)
            inputs.extend(["-i", str(a_path)])
            a_end = aclip.in_point + aclip.duration * aclip.speed
            delay_ms = max(0, int(round(aclip.start * 1000.0)))
            a_lbl = f"[aseg{a_i}]"
            filter_parts.append(
                f"[{input_idx}:a]atrim=start={aclip.in_point:.4f}:end={a_end:.4f},"
                f"asetpts=PTS-STARTPTS,volume={aclip.volume:.4f},"
                f"aresample=44100,aformat=channel_layouts=stereo,"
                f"adelay={delay_ms}|{delay_ms}{a_lbl}"
            )
            mix_labels.append(a_lbl)
            input_idx += 1
        filter_parts.append(
            f"{''.join(mix_labels)}amix=inputs={len(mix_labels)}:duration=first:normalize=0[aout]"
        )
    else:
        filter_parts.append(
            f"anullsrc=channel_layout=stereo:sample_rate=44100:d={total_video_dur:.4f}[aout]"
        )

    filter_complex = ";".join(filter_parts)
    ffmpeg_args = [
        "-y",
        *inputs,
        "-filter_complex",
        filter_complex,
        "-map",
        "[vout]",
        "-map",
        "[aout]",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "128k",
        "-shortest",
        str(target),
    ]
    run_ffmpeg(ffmpeg_args, timeout_seconds=timeout_seconds)
    return target
