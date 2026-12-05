"""VoiceAnalysis JSON IO and compact LLM-ready Markdown report generator (~<=6,000 chars for 5-min VO)."""

from __future__ import annotations

import json
import os
from pathlib import Path

from daddykaido.errors import ProjectError
from daddykaido.hear.models import Sentence, VoiceAnalysis


def save_voice_analysis(analysis: VoiceAnalysis, json_path: Path | str) -> Path:
    """Atomically write voice_analysis.json to disk."""
    target = Path(json_path).expanduser().resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(analysis.model_dump(mode="json"), indent=2, ensure_ascii=False) + "\n"
    temp = target.with_name(f".{target.name}.{os.getpid()}.tmp")
    try:
        with temp.open("w", encoding="utf-8", newline="\n") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(temp, target)
    except OSError as exc:
        raise ProjectError(f"Failed saving voice_analysis.json to '{target}': {exc}", fix_hint="Check write permissions.") from exc
    return target


def load_voice_analysis(json_path: Path | str) -> VoiceAnalysis:
    """Load and validate a VoiceAnalysis JSON file."""
    target = Path(json_path).expanduser().resolve()
    if not target.is_file():
        raise ProjectError(
            f"VoiceAnalysis file not found: '{target}'.",
            fix_hint="Run 'daddykaido hear <audio>' first to generate voice_analysis.json.",
        )
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
        return VoiceAnalysis.model_validate(raw)
    except Exception as exc:
        raise ProjectError(f"Invalid VoiceAnalysis JSON in '{target}': {exc}", fix_hint="Re-run 'daddykaido hear'.") from exc


def format_analysis_markdown(analysis: VoiceAnalysis, max_chars: int = 5800) -> str:
    """Generate a compact, information-dense Markdown report designed for Phase 3 Story Brain LLM context."""
    aud = analysis.audio
    st = analysis.stats
    lang = analysis.language

    header_lines = [
        "# Voiceover Analysis (`analysis.md`)",
        "",
        "## 1. Overview & Audio Health",
        f"- **Duration:** {aud.duration:.2f}s | **Engine:** `{analysis.engine_used}` (`{analysis.model_used}`)",
        f"- **Language:** `{lang.detected_language}` (conf={lang.confidence:.2f}, script=`{lang.output_script}`)",
        (
            f"- **Loudness & Noise:** {aud.integrated_lufs:.1f} LUFS | Peak {aud.peak_db:.1f} dBFS | "
            f"Clipping: `{'YES' if aud.clipping_detected else 'no'}` | Noise Floor: {aud.noise_floor_db:.1f} dBFS"
        ),
        (
            f"- **Pacing:** {st.average_wpm:.1f} WPM | Speech Ratio: {st.speech_ratio * 100:.0f}% | "
            f"Pauses: micro={st.pause_histogram.get('micro', 0)}, short={st.pause_histogram.get('short', 0)}, "
            f"natural={st.pause_histogram.get('natural', 0)}, long={st.pause_histogram.get('long', 0)}"
        ),
    ]
    if analysis.alignment.used_script:
        al = analysis.alignment
        header_lines.append(
            f"- **Script Alignment:** {al.percent_matched:.1f}% matched "
            f"(matched={al.matched_words}, interpolated={al.interpolated_words}, extra_asr={al.extra_asr_words})"
        )

    # Top emphasis words
    top_emp = sorted(
        [w for w in analysis.words if not w.is_filler and w.emphasis >= 0.62],
        key=lambda w: (-w.emphasis, w.start),
    )[:14]
    emp_lines = ["", "## 2. Peak Emphasis Words"]
    if top_emp:
        emp_items = [f"`{w.text}` @{w.start:.2f}s ({w.emphasis:.2f})" for w in top_emp]
        emp_lines.append("- " + ", ".join(emp_items))
    else:
        emp_lines.append("- (uniform vocal emphasis)")

    # Top ranked cut candidates
    cut_lines = ["", "## 3. Top Ranked Cut Candidates"]
    for cc in analysis.cut_candidates[:12]:
        reasons = "+".join(cc.reasons)
        cut_lines.append(
            f"- **{cc.time:06.2f}s** (score={cc.score:.2f}, hold={cc.min_hold:.1f}-{cc.max_hold:.1f}s) — `{reasons}`"
        )
    if not analysis.cut_candidates:
        cut_lines.append("- (no strong cut candidates)")

    # Warnings footer
    warn_lines = ["", "## 5. Warnings & Diagnostics"]
    if analysis.warnings:
        for wn in analysis.warnings[:8]:
            warn_lines.append(f"- {wn}")
    else:
        warn_lines.append("- None.")

    fixed_overhead = "\n".join(header_lines + emp_lines + cut_lines + warn_lines)
    section_budget = max(800, max_chars - len(fixed_overhead) - 120)

    # Build Sections with spoken text budgeted cleanly so 5-min voiceovers stay under ~6,000 chars
    beats_by_id = {b.id: b for b in analysis.beats}
    sents_by_id: dict[str, Sentence] = {s.id: s for s in analysis.sentences}
    per_sec_cap = max(160, section_budget // max(1, len(analysis.sections)))

    sec_lines = ["", "## 4. Narrative Sections & Spoken Transcript"]
    if not analysis.sections:
        full_txt = " ".join(w.text for w in analysis.words)[:section_budget]
        sec_lines.append(full_txt or "(no speech detected)")
    else:
        for sec in analysis.sections:
            sec_beats = [beats_by_id[bid] for bid in sec.beat_ids if bid in beats_by_id]
            labels = ",".join(dict.fromkeys(b.label for b in sec_beats))
            seen_sids: list[str] = []
            for b in sec_beats:
                for sid in b.sentence_ids:
                    if sid not in seen_sids:
                        seen_sids.append(sid)
            sec_text = " ".join(sents_by_id[sid].text for sid in seen_sids if sid in sents_by_id).strip()
            if len(sec_text) > per_sec_cap:
                half = max(50, (per_sec_cap - 15) // 2)
                sec_text = f"{sec_text[:half].rstrip()} ... {sec_text[-half:].lstrip()}"
            sec_lines.append(f"### {sec.id} [{sec.start:05.2f}s -> {sec.end:05.2f}s] ({labels})")
            sec_lines.append(sec_text or "(empty)")

    assembled = "\n".join(header_lines + emp_lines + cut_lines + sec_lines + warn_lines)
    if len(assembled) > max_chars:
        assembled = assembled[: max_chars - 24].rsplit("\n", 1)[0] + "\n...(report truncated)\n"
    return assembled


def write_hear_reports(analysis: VoiceAnalysis, out_dir: Path | str) -> tuple[Path, Path]:
    """Write both voice_analysis.json and analysis.md into out_dir."""
    folder = Path(out_dir).expanduser().resolve()
    folder.mkdir(parents=True, exist_ok=True)
    json_path = save_voice_analysis(analysis, folder / "voice_analysis.json")
    md_path = folder / "analysis.md"
    md_path.write_text(format_analysis_markdown(analysis), encoding="utf-8")
    return json_path, md_path
