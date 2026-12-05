"""Description with credits appended automatically + disclosure note."""

from __future__ import annotations

from pathlib import Path

from daddykaido.config import AppConfig, load_config
from daddykaido.project.models import Project


DISCLOSURE_NOTE = (
    "Disclosure: Portions of this video may include AI-generated or synthetic media. "
    "Please verify the current disclosure requirements of your publishing platform before uploading."
)


def build_description(project: Project, summary: str, chapters_txt: str = "", hashtags: list[str] | None = None, config: AppConfig | None = None) -> str:
    """Compose description: summary + hashtags + chapters + credits + disclosure."""
    cfg = config or load_config()
    lines: list[str] = []
    lines.append(summary.strip() or f"{project.name} — edited with Daddy Kaido.")
    if hashtags:
        lines.append("")
        lines.append(" ".join(hashtags[:8]))
    if chapters_txt:
        lines.append("")
        lines.append("Chapters:")
        lines.append(chapters_txt.strip())
    # credits from Phase 4/5 ledger if present
    try:
        ws = cfg.ensure_workspace()
        # try to locate credits.txt in last hunt/render output; fallback to project assets
        # Append license attributions from project assets
        creds = []
        for aid, asset in project.assets.items():
            lic = getattr(asset, "license", None) or getattr(asset, "license_id", "unknown")
            src = getattr(asset, "source_name", "") or getattr(asset, "source", "")
            attrib = getattr(asset, "attribution", "") or getattr(asset, "author", "")
            if src:
                creds.append(f"- {src}: {attrib or 'unknown'} ({lic})")
            elif getattr(asset, "path", ""):
                creds.append(f"- local: {attrib or aid} ({lic})")
        if creds:
            lines.append("")
            lines.append("Credits & Licenses:")
            lines.extend(creds)
    except Exception:
        pass
    lines.append("")
    lines.append(DISCLOSURE_NOTE)
    return "\n".join(lines)
