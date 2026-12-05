"""Compact, plain-text timeline summary tailored for AI agents and human inspection."""

from __future__ import annotations

from daddykaido.project.models import Project, Track
from daddykaido.project.validate import ValidationIssue, validate_project


def _fmt_time(seconds: float) -> str:
    return f"{seconds:06.2f}s"


def _describe_gaps_and_spans(
    spans: list[tuple[float, float, str]],
) -> list[str]:
    """Interleave sorted item descriptions with explicit [GAP] lines where silence/black occurs."""
    lines: list[str] = []
    ordered = sorted(spans, key=lambda x: (x[0], x[1]))
    cursor = 0.0
    for start, end, desc in ordered:
        if start - cursor > 1e-3:
            gap_len = start - cursor
            lines.append(f"    [GAP] {_fmt_time(cursor)} -> {_fmt_time(start)} ({gap_len:.2f}s)")
        lines.append(f"    {desc}")
        cursor = max(cursor, end)
    return lines


def _summarize_track(track: Track) -> list[str]:
    flags: list[str] = []
    if track.muted:
        flags.append("MUTED")
    if track.locked:
        flags.append("LOCKED")
    flag_str = f" [{' '.join(flags)}]" if flags else ""
    total_items = len(track.clips) + len(track.audio_clips) + len(track.captions)
    header = f"  Track {track.id} ({track.kind}) '{track.name}'{flag_str} - {total_items} item(s)"
    lines = [header]

    spans: list[tuple[float, float, str]] = []
    for clip in track.clips:
        end = clip.start + clip.duration
        fx_names = ",".join(fx.plugin for fx in clip.effects) or "none"
        trans = []
        if clip.transition_in:
            trans.append(f"in:{clip.transition_in.plugin}({clip.transition_in.duration:.2f}s)")
        if clip.transition_out:
            trans.append(f"out:{clip.transition_out.plugin}({clip.transition_out.duration:.2f}s)")
        trans_str = f" trans=[{', '.join(trans)}]" if trans else ""
        desc = (
            f"[{_fmt_time(clip.start)} -> {_fmt_time(end)} | {clip.duration:.2f}s] "
            f"Clip {clip.id} asset={clip.asset_id} trim=({clip.in_point:.2f}s..{(clip.out_point or 0.0):.2f}s) "
            f"speed={clip.speed:.2f}x fx=[{fx_names}]{trans_str}"
        )
        spans.append((clip.start, end, desc))

    for aclip in track.audio_clips:
        end = aclip.start + aclip.duration
        duck = " ducking" if aclip.ducking else ""
        desc = (
            f"[{_fmt_time(aclip.start)} -> {_fmt_time(end)} | {aclip.duration:.2f}s] "
            f"AudioClip {aclip.id} asset={aclip.asset_id} vol={aclip.volume:.2f} "
            f"fades=({aclip.fade_in:.2f}s/{aclip.fade_out:.2f}s){duck}"
        )
        spans.append((aclip.start, end, desc))

    for cap in track.captions:
        end = cap.start + cap.duration
        snippet = cap.text.replace("\n", " ")
        if len(snippet) > 48:
            snippet = snippet[:45] + "..."
        desc = (
            f"[{_fmt_time(cap.start)} -> {_fmt_time(end)} | {cap.duration:.2f}s] "
            f"Caption {cap.id} style={cap.style} \"{snippet}\""
        )
        spans.append((cap.start, end, desc))

    if not spans:
        lines.append("    (empty track)")
    else:
        lines.extend(_describe_gaps_and_spans(spans))
    return lines


def summarize_project(
    project: Project,
    known_plugins: set[str] | None = None,
    issues: list[ValidationIssue] | None = None,
) -> str:
    """Build a compact plain-text overview of tracks, clips, gaps, markers, and warnings."""
    project.recalculate_duration()
    computed_issues = issues if issues is not None else validate_project(project, known_plugins=known_plugins)

    lines: list[str] = [
        f"PROJECT: {project.name} (id={project.id}, schema={project.schema_version})",
        (
            f"FORMAT: {project.meta.width}x{project.meta.height} @ {project.meta.fps:g}fps "
            f"({project.meta.aspect}) | TOTAL DURATION: {project.meta.duration:.2f}s"
        ),
        (
            f"STYLE: grade={project.style.grade}, motion={project.style.motion_style}, "
            f"captions={project.style.caption_style}, music={project.style.music_mood}"
        ),
        f"ASSETS ({len(project.assets)}):",
    ]
    if not project.assets:
        lines.append("  (none)")
    else:
        for asset in project.assets.values():
            dur_str = f"{asset.duration:.2f}s" if asset.duration is not None else "n/a"
            lines.append(f"  - {asset.id}: type={asset.type} duration={dur_str} license={asset.license} path={asset.path}")

    lines.append(f"TRACKS ({len(project.tracks)}):")
    if not project.tracks:
        lines.append("  (no tracks)")
    else:
        for track in project.tracks:
            lines.extend(_summarize_track(track))

    if project.markers:
        lines.append(f"MARKERS ({len(project.markers)}):")
        for mkr in sorted(project.markers, key=lambda m: m.time):
            lines.append(f"  - {_fmt_time(mkr.time)} [{mkr.type}] {mkr.label} (id={mkr.id})")

    lines.append(f"WARNINGS & ISSUES ({len(computed_issues)}):")
    if not computed_issues:
        lines.append("  OK - No validation issues detected.")
    else:
        for item in computed_issues:
            lines.append(
                f"  [{item.severity.upper()}] {item.code} @ {item.location}: {item.message} "
                f"(Fix: {item.fix_hint})"
            )

    return "\n".join(lines)
