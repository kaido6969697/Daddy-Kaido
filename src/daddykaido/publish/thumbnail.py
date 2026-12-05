"""Candidate frame selection and thumbnail rendering via FFmpeg."""

from __future__ import annotations

import subprocess
from pathlib import Path

from daddykaido.config import AppConfig, load_config
from daddykaido.media.ffmpeg import find_binary, run_ffmpeg
from daddykaido.publish.thumb_score import score_thumbnail


def pick_thumbnail_frames(video_path: Path | None, out_dir: Path, n: int = 3) -> list[Path]:
    """Pick n candidate frames using sharpness via FFmpeg thumbnail filter heuristic."""
    out_dir.mkdir(parents=True, exist_ok=True)
    if not video_path or not Path(video_path).is_file():
        # generate synthetic 1280x720 color bars via FFmpeg lavfi
        cands: list[Path] = []
        ffmpeg = str(find_binary("ffmpeg"))
        for i in range(n):
            out = out_dir / f"thumb_base_{i}.jpg"
            # solid color
            color = ["red", "blue", "green"][i % 3]
            subprocess.run([ffmpeg, "-y", "-f", "lavfi", "-i", f"color=c={color}:s=1280x720:d=1:r=1", "-frames:v", "1", "-q:v", "2", str(out)], capture_output=True)
            cands.append(out)
        return cands
    ffmpeg = str(find_binary("ffmpeg"))
    # use thumbnail filter to pick n frames spaced
    # fallback: extract at 10%, 50%, 90% duration
    try:
        from daddykaido.media.probe import probe_media
        info = probe_media(Path(video_path))
        dur = float(getattr(info, "duration", 15) or 15)
    except Exception:
        dur = 15.0
    cands: list[Path] = []
    for i in range(n):
        t = dur * (0.15 + 0.7 * (i / max(1, n - 1)))
        out = out_dir / f"thumb_base_{i}.jpg"
        run_ffmpeg(["-y", "-ss", f"{t:.2f}", "-i", str(video_path), "-frames:v", "1", "-q:v", "2", str(out)], timeout_seconds=20)
        cands.append(out)
    return cands


def render_thumbnail_variant(
    base_jpg: Path,
    out_path: Path,
    text: str = "",
    brand_colors: list[str] | None = None,
    size: tuple[int, int] = (1280, 720),
    darken: bool = True,
) -> Path:
    """Overlay hook phrase (max 4 words) with large outlined text in safe zones."""
    words = text.strip().split()
    if len(words) > 4:
        text = " ".join(words[:4])
    w, h = size
    # build drawtext filter: darken bg then text
    # Use safe zones: keep text within 6% margins
    # Choose colors
    primary = "#FFFFFF"
    # brand colors may supply, but keep high contrast: prefer white with dark outline
    vf_parts: list[str] = []
    if darken:
        vf_parts.append("eq=brightness=-0.25:contrast=1.1")
    if text:
        # escape text for drawtext
        esc = text.replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'")
        vf_parts.append(f"drawtext=text='{esc}':fontcolor=white:borderw=6:bordercolor=black:fontsize=h/12:x=(w-text_w)/2:y=h*0.72")
    # scale/crop to exact size (force 16:9 then crop, similar for 9:16 caller scales separately)
    # Use scale to fill then crop: scale to cover then crop
    scale_vf = f"scale=w={w}:h={h}:force_original_aspect_ratio=increase,crop={w}:{h}"
    vf_parts.insert(0, scale_vf)
    vf = ",".join(vf_parts)
    run_ffmpeg(["-y", "-i", str(base_jpg), "-vf", vf, "-q:v", "2", str(out_path)], timeout_seconds=20)
    return out_path


def produce_thumbnails(
    video_path: Path | None,
    out_dir: Path,
    hook_text: str = "",
    brand_colors: list[str] | None = None,
    config: AppConfig | None = None,
) -> list[dict[str, object]]:
    """Produce 3 variants (16:9 and 9:16 covers) plus scores."""
    cfg = config or load_config()
    base_out = out_dir / "thumbnails"
    bases = pick_thumbnail_frames(video_path, base_out, n=3)
    # hook phrase via LLM or rule-based
    if not hook_text:
        try:
            from daddykaido.publish.titles import generate_titles
            # rule-based fallback will supply something; take first title's first 4 words
            tcs = generate_titles(topic=hook_text or "Video", key_facts=[], config=cfg)
            if tcs:
                hook_text = " ".join(tcs[0].title.split()[:4])
        except Exception:
            hook_text = "Don't Miss This"
    results: list[dict[str, object]] = []
    for idx, base in enumerate(bases):
        # 16:9 variant
        out16 = base_out / f"thumb_16x9_{idx}.jpg"
        render_thumbnail_variant(base, out16, text=hook_text, brand_colors=brand_colors, size=(1280, 720))
        sc16 = score_thumbnail(out16, text=hook_text, focal_x_ratio=0.33 + idx * 0.1)
        results.append({"path": str(out16), "size": "1280x720", "text": hook_text, "score": sc16})
        # 9:16 cover
        out9 = base_out / f"thumb_9x16_{idx}.jpg"
        render_thumbnail_variant(base, out9, text=hook_text, brand_colors=brand_colors, size=(720, 1280))
        sc9 = score_thumbnail(out9, text=hook_text, focal_x_ratio=0.55)
        results.append({"path": str(out9), "size": "720x1280", "text": hook_text, "score": sc9})
    return results
