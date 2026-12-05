"""Attribution & license ledger builder (`credits.md`, YouTube-ready `credits.txt`, and `licenses.json`)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from daddykaido.errors import LicenseError
from daddykaido.project.models import Asset, Project


def collect_project_license_entries(
    project: Project,
    credit_pexels: bool = True,
    credit_pixabay: bool = False,
) -> list[dict[str, Any]]:
    """Inspect all active visual/audio assets referenced on timeline tracks and verify mandatory attribution."""
    used_asset_ids: list[str] = []
    seen_ids: set[str] = set()
    for track in project.tracks:
        for clip in track.clips:
            if clip.asset_id not in seen_ids:
                seen_ids.add(clip.asset_id)
                used_asset_ids.append(clip.asset_id)
        for aclip in track.audio_clips:
            if aclip.asset_id not in seen_ids:
                seen_ids.add(aclip.asset_id)
                used_asset_ids.append(aclip.asset_id)
    for exp_aid in (project.export or {}).get("audio_asset_ids") or []:
        if isinstance(exp_aid, str) and exp_aid not in seen_ids:
            seen_ids.add(exp_aid)
            used_asset_ids.append(exp_aid)

    entries: list[dict[str, Any]] = []
    for aid in used_asset_ids:
        asset: Asset | None = project.assets.get(aid)
        if asset is None or asset.status != "ready":
            continue
        if asset.path.startswith("pending://"):
            continue

        lic_low = asset.license.lower().strip()
        is_cc_by = lic_low.startswith("cc-by")
        needs_attr = bool(asset.attribution_required or is_cc_by)
        author_clean = asset.author.strip()

        if needs_attr and not author_clean:
            raise LicenseError(
                f"Asset '{asset.id}' (license '{asset.license}', shot '{asset.shot_id}') requires creator attribution, "
                "but 'author' metadata is empty.",
                fix_hint="Swap this asset via 'daddykaido hunt swap' or populate 'author' from the original source page.",
                details={"asset_id": asset.id, "license": asset.license, "source_url": asset.source_url},
            )

        src_low = asset.source_name.lower().strip()
        wants_credit = bool(
            needs_attr
            or asset.requires_credit_text
            or (src_low == "pexels" and credit_pexels)
            or (src_low == "pixabay" and credit_pixabay)
        )

        entries.append(
            {
                "asset_id": asset.id,
                "shot_id": asset.shot_id,
                "type": asset.type,
                "source": asset.source_name or "local",
                "author": author_clean,
                "source_url": asset.source_url,
                "license": asset.license,
                "license_url": asset.license_url,
                "attribution_required": needs_attr,
                "include_in_credits_text": wants_credit,
                "retrieved_at": asset.retrieved_at,
                "sha256": asset.sha256,
                "path": asset.path,
            }
        )
    return entries


def format_credits_txt(entries: list[dict[str, Any]], project_name: str = "") -> str:
    """Format a compact, copy-paste-ready YouTube description credits block (`credits.txt`)."""
    lines: list[str] = ["Visual & Media Credits:"]
    pexels_authors: list[str] = []
    pixabay_authors: list[str] = []
    cc_lines: list[str] = []

    for e in entries:
        if not e["include_in_credits_text"]:
            continue
        src = str(e["source"]).lower()
        author = str(e["author"]).strip()
        lic = str(e["license"]).upper()
        url = str(e["source_url"]).strip()
        lic_url = str(e["license_url"]).strip()

        if src == "pexels" and not e["attribution_required"]:
            label = author if author else "Creators"
            if label not in pexels_authors:
                pexels_authors.append(label)
        elif src == "pixabay" and not e["attribution_required"]:
            label = author if author else "Creators"
            if label not in pixabay_authors:
                pixabay_authors.append(label)
        else:
            who = author or str(e["source"])
            url_part = f" ({url})" if url else ""
            lic_part = f" — licensed under {lic}" + (f" ({lic_url})" if lic_url else "")
            line = f"- {who}{url_part}{lic_part}"
            if line not in cc_lines:
                cc_lines.append(line)

    if pexels_authors:
        lines.append(f"- Footage/photos provided by Pexels ({', '.join(pexels_authors[:12])}) — https://www.pexels.com")
    if pixabay_authors:
        lines.append(f"- Footage/photos provided by Pixabay ({', '.join(pixabay_authors[:12])}) — https://pixabay.com")
    lines.extend(cc_lines)

    if len(lines) == 1:
        lines.append("- Public Domain / CC0 footage (no attribution required).")
    return "\n".join(lines) + "\n"


def format_credits_markdown(entries: list[dict[str, Any]], project_name: str = "Project") -> str:
    """Render full human/audit Markdown table (`credits.md`)."""
    lines: list[str] = [
        f"# Media License & Attribution Ledger — {project_name}",
        "",
        "| Asset ID | Shot | Source | Creator / Author | License | Source URL | Retrieved At |",
        "| :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
    ]
    for e in entries:
        lic_cell = f"[{e['license']}]({e['license_url']})" if e["license_url"] else f"`{e['license']}`"
        src_cell = f"[link]({e['source_url']})" if e["source_url"] else "-"
        lines.append(
            f"| `{e['asset_id']}` | `{e['shot_id'] or '-'}` | `{e['source']}` | "
            f"{e['author'] or '-'} | {lic_cell} | {src_cell} | `{e['retrieved_at'][:19] if e['retrieved_at'] else '-'}` |"
        )
    if not entries:
        lines.append("| _(none)_ | - | - | - | - | - | - |")
    return "\n".join(lines) + "\n"


def build_credits_files(
    project: Project,
    out_dir: Path | str,
    credit_pexels: bool = True,
    credit_pixabay: bool = False,
) -> dict[str, Any]:
    """Validate attributions and write `credits.md`, `credits.txt`, and `licenses.json` to `out_dir`."""
    entries = collect_project_license_entries(project, credit_pexels=credit_pexels, credit_pixabay=credit_pixabay)
    dest = Path(out_dir).expanduser().resolve()
    dest.mkdir(parents=True, exist_ok=True)

    md_path = dest / "credits.md"
    txt_path = dest / "credits.txt"
    json_path = dest / "licenses.json"

    md_path.write_text(format_credits_markdown(entries, project_name=project.name), encoding="utf-8")
    txt_path.write_text(format_credits_txt(entries, project_name=project.name), encoding="utf-8")
    json_path.write_text(
        json.dumps({"project_id": project.id, "project_name": project.name, "asset_count": len(entries), "licenses": entries}, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    return {
        "ok": True,
        "asset_count": len(entries),
        "credits_md": str(md_path),
        "credits_txt": str(txt_path),
        "licenses_json": str(json_path),
    }
