"""Final composite muxing, audio-stem pipeline orchestration, and Phase 6 artifact writers used by `render/engine.py`."""

from __future__ import annotations

from pathlib import Path

from daddykaido.config import AppConfig
from daddykaido.media.ffmpeg import run_ffmpeg
from daddykaido.project.models import Asset, Project
from daddykaido.render.assemble.overlays import append_overlays_to_graph
from daddykaido.render.audio.master import master_audio_track
from daddykaido.render.audio.mix import mix_audio_stems
from daddykaido.render.audio.music import build_music_bed_wav, select_music_asset
from daddykaido.render.audio.sfx import plan_sfx_events, render_sfx_stem_wav
from daddykaido.render.audio.sources import ResolvedAudioAsset
from daddykaido.render.audio.voice import process_voice_track
from daddykaido.render.caps import FFmpegCapabilities
from daddykaido.render.captions.ass import append_captions_to_graph
from daddykaido.render.captions.layout import CaptionCard
from daddykaido.render.captions.styles import CaptionStyleSpec
from daddykaido.render.encoders import SelectedEncoder
from daddykaido.render.filtergraph import FilterGraph
from daddykaido.render.plan import RenderPlan


def register_audio_asset_on_project(project: Project, aud: ResolvedAudioAsset) -> None:
    """Attach resolved music/SFX license metadata onto `project.assets` & `project.export['audio_asset_ids']` for `credits.py`."""
    project.assets[aud.id] = Asset(
        id=aud.id,
        path=str(aud.path.resolve()),
        type="audio",
        duration=aud.duration if aud.duration > 0 else None,
        license=aud.license.id,
        license_url=aud.license.url,
        author=aud.author,
        source_name=aud.source_name,
        source_url=aud.source_url,
        attribution=f"{aud.author} ({aud.source_name})".strip(),
        attribution_required=aud.license.attribution_required,
        requires_credit_text=aud.license.requires_credit_text,
        status="ready",
    )
    exp_list = list((project.export or {}).get("audio_asset_ids") or [])
    if aud.id not in exp_list:
        exp_list.append(aud.id)
    if project.export is None:
        project.export = {}
    project.export["audio_asset_ids"] = exp_list


def filter_captions_to_window(
    cards: list[CaptionCard],
    window_start: float,
    window_end: float,
) -> list[CaptionCard]:
    """Shift and clip caption cards when rendering a partial `--range` or `--shots` preview."""
    shifted: list[CaptionCard] = []
    for c in cards:
        if c.end <= window_start or c.start >= window_end:
            continue
        ns = max(0.0, c.start - window_start)
        ne = min(window_end - window_start, c.end - window_start)
        if ne > ns + 0.05:
            shifted.append(CaptionCard(index=len(shifted), start=ns, end=ne, lines=list(c.lines), tokens=list(c.tokens)))
    return shifted


def build_mastered_audio_for_plan(
    plan: RenderPlan,
    project: Project,
    config: AppConfig,
    *,
    target_dur: float,
    cards: list[CaptionCard],
    is_partial: bool,
    audio_dir: Path,
    caps: FFmpegCapabilities,
) -> Path:
    """Execute Voice -> Music Bed -> SFX -> Ducking Mix -> 2-Pass EBU R128 Master and return `master.wav`."""
    audio_dir.mkdir(parents=True, exist_ok=True)
    voice_wav: Path | None = None
    if plan.audio.voice_path and Path(plan.audio.voice_path).is_file():
        v_src = Path(plan.audio.voice_path)
        if is_partial and plan.segments:
            w0 = plan.segments[0].timeline_start
            trimmed_v = audio_dir / "voice_window.wav"
            run_ffmpeg(["-y", "-ss", f"{w0:.4f}", "-t", f"{target_dur:.4f}", "-i", str(v_src), str(trimmed_v)])
            v_src = trimmed_v
        voice_wav, _vd = process_voice_track(
            v_src,
            audio_dir / "voice_clean.wav",
            target_duration=target_dur,
            sample_rate=plan.preset.sample_rate,
            highpass_hz=config.render.audio.voice_highpass_hz,
            caps=caps,
        )

    music_asset = select_music_asset(
        plan.audio.music_mood,
        config,
        audio_dir,
        desired_duration=min(14.0, target_dur + 1.0),
    )
    plan.audio.music_path = str(music_asset.path)
    plan.audio.music_source = music_asset.source_name
    register_audio_asset_on_project(project, music_asset)

    music_gain_offset_db = float((project.export or {}).get("music_gain_offset_db", 0.0))
    music_wav = build_music_bed_wav(
        music_asset,
        audio_dir / "music_bed.wav",
        target_duration=target_dur,
        base_db=(config.render.audio.music_base_db if voice_wav else -8.0) + music_gain_offset_db,
        sample_rate=plan.preset.sample_rate,
        caps=caps,
    )

    sfx_events = plan_sfx_events(plan, config, audio_dir)
    sfx_density = float((project.export or {}).get("sfx_density_scale", 1.0))
    if sfx_density < 0.99 and sfx_events:
        keep_every = max(1, int(round(1.0 / max(0.1, sfx_density))))
        sfx_events = [ev for i, ev in enumerate(sfx_events) if i % keep_every == 0]
    for ev in sfx_events:
        register_audio_asset_on_project(project, ev.asset)
    sfx_wav = render_sfx_stem_wav(
        sfx_events,
        audio_dir / "sfx_stem.wav",
        target_duration=target_dur,
        sample_rate=plan.preset.sample_rate,
    )

    speech_wins = [(c.start, c.end) for c in cards] if cards else None
    premaster_wav, used_duck = mix_audio_stems(
        voice_wav=voice_wav,
        music_wav=music_wav,
        sfx_wav=sfx_wav,
        output_wav=audio_dir / "premaster_mix.wav",
        target_duration=target_dur,
        sample_rate=plan.preset.sample_rate,
        duck_amount_db=config.render.audio.duck_amount_db,
        duck_attack_ms=config.render.audio.duck_attack_ms,
        duck_release_ms=config.render.audio.duck_release_ms,
        speech_windows=speech_wins,
        caps=caps,
    )
    plan.audio.ducking_mode = used_duck

    master_wav, _loud = master_audio_track(
        premaster_wav,
        audio_dir / "master.wav",
        target_duration=target_dur,
        target_lufs=plan.preset.target_lufs,
        target_tp_db=plan.preset.target_tp_db,
        sample_rate=plan.preset.sample_rate,
        caps=caps,
    )
    return master_wav


def mux_final_mp4(
    plan: RenderPlan,
    project: Project,
    config: AppConfig,
    *,
    concat_mp4: Path,
    master_wav: Path,
    out_mp4: Path,
    target_dur: float,
    cards: list[CaptionCard],
    ass_path: Path,
    cap_style: CaptionStyleSpec,
    font_file: Path | None,
    libass_fonts_dir: Path | None,
    encoder: SelectedEncoder,
    caps: FFmpegCapabilities,
) -> Path:
    """Composite post-concat overlays + captions and mux with `master_wav` into `+faststart` MP4."""
    need_visual_pass = bool(plan.overlays or cards)
    tmp_final = out_mp4.with_suffix(".final.tmp.mp4")
    faststart_args = ["-movflags", "+faststart"] if plan.preset.faststart else []
    audio_enc_args = [
        "-c:a",
        plan.preset.audio_codec,
        "-b:a",
        f"{plan.preset.audio_bitrate_kbps}k",
        "-ar",
        str(plan.preset.sample_rate),
        "-ac",
        str(plan.preset.channels),
        "-t",
        f"{target_dur:.6f}",
        *faststart_args,
    ]

    if need_visual_pass:
        fg = FilterGraph()
        v_in = fg.input_video(0)
        if plan.overlays:
            v_in = append_overlays_to_graph(
                fg,
                v_in,
                plan.overlays,
                width=plan.preset.width,
                height=plan.preset.height,
                total_duration=target_dur,
                style=project.style,
                font_file=font_file,
                caps=caps,
            )
        if cards:
            v_in, used_cap_renderer = append_captions_to_graph(
                fg,
                v_in,
                cards,
                ass_path=ass_path,
                width=plan.preset.width,
                height=plan.preset.height,
                style=cap_style,
                safe_zones=config.render.safe_zones,
                font_file=font_file,
                fonts_dir=libass_fonts_dir,
                caps=caps,
            )
            plan.captions.renderer = used_cap_renderer  # type: ignore[assignment]
        fg.mark_output(v_in)
        run_ffmpeg(
            [
                "-y",
                "-i",
                str(concat_mp4),
                "-i",
                str(master_wav),
                "-filter_complex",
                fg.compile(),
                *fg.map_args(),
                "-map",
                "1:a:0",
                *encoder.video_args(plan.preset, intermediate=False),
                *audio_enc_args,
                str(tmp_final),
            ],
            timeout_seconds=300.0,
        )
    else:
        run_ffmpeg(
            [
                "-y",
                "-i",
                str(concat_mp4),
                "-i",
                str(master_wav),
                "-map",
                "0:v:0",
                "-map",
                "1:a:0",
                "-c:v",
                "copy",
                *audio_enc_args,
                str(tmp_final),
            ],
            timeout_seconds=180.0,
        )
    tmp_final.replace(out_mp4)
    return out_mp4
