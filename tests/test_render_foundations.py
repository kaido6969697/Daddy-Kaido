"""Phase 5 Part 1 unit & FFmpeg smoke tests: escaping, FilterGraph, and keyframe/easing compilation."""

from __future__ import annotations

from pathlib import Path

import pytest

from daddykaido.errors import RenderError
from daddykaido.media.ffmpeg import run_ffmpeg
from daddykaido.render.escape import (
    escape_ass_text,
    escape_concat_demuxer_path,
    escape_drawtext_text,
    escape_filter_path,
    escape_filter_value,
    normalize_ffmpeg_path_slashes,
)
from daddykaido.render.expr import (
    Keyframe,
    compile_keyframes_ffmpeg,
    eval_easing_python,
    eval_keyframes_python,
)
from daddykaido.render.filtergraph import DrawtextVal, FilterGraph, PathVal, RawVal


@pytest.mark.parametrize(
    ("raw_text", "label"),
    [
        ("It's 99%: simple", "apostrophe_percent_colon"),
        ("नमस्ते दुनिया: 100% भारत!", "devanagari_unicode"),
        ('Brackets [A,B]; "quotes" & spaces', "brackets_comma_semicolon_quotes"),
        ("Line 1: Hello\nLine 2: World!", "multiline_newline"),
        ("C:\\Users\\kaido\\sub:file.ass", "windows_backslashes"),
        ("  leading and trailing spaces  ", "edge_spaces"),
    ],
)
def test_escape_drawtext_roundtrip_on_real_ffmpeg(tmp_path: Path, raw_text: str, label: str) -> None:
    escaped = escape_drawtext_text(raw_text)
    out_mp4 = tmp_path / f"dt_{label}.mp4"
    run_ffmpeg(
        [
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=0x112233:s=320x180:r=10:d=0.3",
            "-vf",
            f"drawtext=text={escaped}:fontsize=14:fontcolor=white:x=8:y=16",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            str(out_mp4),
        ]
    )
    assert out_mp4.is_file() and out_mp4.stat().st_size > 200


def test_escape_windows_paths_ass_text_and_concat_manifest(tmp_path: Path) -> None:
    win_p = r"C:\Users\Kaido's PC\Videos [2026]\sub,1.ass"
    norm = normalize_ffmpeg_path_slashes(win_p)
    assert norm == "C:/Users/Kaido's PC/Videos [2026]/sub,1.ass"

    esc_p = escape_filter_path(win_p)
    assert "C" in esc_p and "\\:" in esc_p and "/" in esc_p

    ass_txt = escape_ass_text("Hello {override}!\nनमस्ते")
    assert ass_txt == r"Hello \{override\}!\Nनमस्ते"

    concat_line = escape_concat_demuxer_path(win_p)
    assert concat_line == r"file 'C:/Users/Kaido'\''s PC/Videos [2026]/sub,1.ass'"

    weird = tmp_path / "dir, [brackets] & 'q'"
    weird.mkdir(parents=True)
    ass_f = weird / "cap:test.ass"
    ass_f.write_text(
        "[Script Info]\nScriptType: v4.00+\nPlayResX: 320\nPlayResY: 180\n\n"
        "[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
        "Style: Default,DejaVu Sans,20,&H00FFFFFF,&H0000FFFF,&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,2,0,2,10,10,15,1\n\n"
        "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
        "Dialogue: 0,0:00:00.00,0:00:00.30,Default,,0,0,0,,Escaped Path OK\n",
        encoding="utf-8",
    )
    out = tmp_path / "ass_out.mp4"
    run_ffmpeg(
        [
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=0x1E293B:s=320x180:r=10:d=0.3",
            "-vf",
            f"ass=filename={escape_filter_path(ass_f)}",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            str(out),
        ]
    )
    assert out.is_file()


def test_escape_filter_value_handles_commas_and_expressions() -> None:
    expr = "if(lt(t,0.5),1.0,1.05)"
    assert "\\," in escape_filter_value(expr)


def test_filtergraph_rejects_empty_dangling_unknown_and_double_consumption() -> None:
    with pytest.raises(RenderError, match="no filter nodes"):
        FilterGraph().compile()

    g_no_out = FilterGraph()
    g_no_out.add("scale", g_no_out.input_video(0), w=320, h=180)
    with pytest.raises(RenderError, match="no marked final outputs"):
        g_no_out.compile()

    g_dangling = FilterGraph()
    a, _b = g_dangling.split(g_dangling.input_video(0), count=2)
    g_dangling.mark_output(g_dangling.add("scale", a, w=320, h=180))
    with pytest.raises(RenderError, match="dangling unconsumed"):
        g_dangling.compile()

    g_double = FilterGraph()
    x1 = g_double.add("scale", g_double.input_video(0), w=320, h=180)
    g_double.add("fps", x1, fps=10)
    with pytest.raises(RenderError, match="consumed more than once"):
        g_double.add("crop", x1, w=160, h=90)


def test_filtergraph_deterministic_serialization_with_wrappers(tmp_path: Path) -> None:
    g = FilterGraph()
    src = g.add_source("color", kind="video", c="0x0F172A", s="320x180", r=10, d=0.2)
    b1, b2 = g.split(src, count=2)
    b1 = g.add("drawtext", b1, text=DrawtextVal("Hello: 50%"), fontsize=16, fontcolor="white", x="10", y="10")
    b2 = g.add("scale", b2, w=RawVal("160"), h=RawVal("90"))
    ov = g.add("overlay", [b1, b2], x=10, y=60)
    g.mark_output(ov)

    assert g.compile() == g.compile()
    assert g.map_args() == ["-map", "[v6]"]
    assert PathVal(tmp_path / "f.ass") is not None


@pytest.mark.parametrize(
    "easing",
    [
        "linear",
        "ease_in",
        "ease_out",
        "ease_in_out",
        "ease_in_cubic",
        "ease_out_cubic",
        "ease_in_out_cubic",
        "ease_in_expo",
        "ease_out_expo",
        "ease_in_out_expo",
        "ease_in_back",
        "ease_out_back",
        "ease_in_out_back",
    ],
)
def test_easings_boundary_invariants_and_ffmpeg_expression_validity(tmp_path: Path, easing: str) -> None:
    assert abs(eval_easing_python(easing, 0.0) - 0.0) < 1e-6  # type: ignore[arg-type]
    assert abs(eval_easing_python(easing, 1.0) - 1.0) < 1e-6  # type: ignore[arg-type]
    assert -0.5 <= eval_easing_python(easing, 0.5) <= 1.5  # type: ignore[arg-type]

    kfs = [
        Keyframe(0.0, 10.0, easing=easing),  # type: ignore[arg-type]
        Keyframe(0.2, 80.0, easing="linear"),
        Keyframe(0.3, 40.0, easing="linear"),
    ]
    assert abs(eval_keyframes_python(kfs, 0.0) - 10.0) < 1e-6
    assert abs(eval_keyframes_python(kfs, 0.2) - 80.0) < 1e-6
    assert abs(eval_keyframes_python(kfs, 0.3) - 40.0) < 1e-6

    ff_expr = compile_keyframes_ffmpeg(kfs)
    out_mp4 = tmp_path / f"ease_{easing}.mp4"
    run_ffmpeg(
        [
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=0x111827:s=160x90:r=10:d=0.3",
            "-vf",
            f"drawbox=x={escape_filter_value(ff_expr)}:y=10:w=20:h=20:color=red:t=fill",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            str(out_mp4),
        ]
    )
    assert out_mp4.is_file()
