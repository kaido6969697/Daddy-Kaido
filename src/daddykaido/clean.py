"""Clean caches and old artifacts with size preview and optional dry-run."""

from __future__ import annotations

from pathlib import Path

from daddykaido.config import AppConfig, load_config


def dir_size_bytes(p: Path) -> int:
    total = 0
    if not p.exists():
        return 0
    for f in p.rglob("*"):
        try:
            if f.is_file():
                total += f.stat().st_size
        except Exception:
            pass
    return total


def scan_clean_targets(config: AppConfig | None = None) -> list[dict[str, object]]:
    """List cleanable targets with paths and sizes."""
    cfg = config or load_config()
    ws = cfg.ensure_workspace()
    candidates = [
        ("cache", ws.cache),
        ("segment_cache", ws.cache / "render_segments"),
        ("qa_cache", ws.cache / "qa_frames"),
        ("general_cache", ws.cache),
        ("outputs", ws.output if hasattr(ws, "output") else ws.root / "outputs"),
        ("snapshots", ws.root / "qa"),
        ("logs", ws.logs),
    ]
    out: list[dict[str, object]] = []
    for name, path in candidates:
        try:
            p = Path(path)
            sz = dir_size_bytes(p) if p.exists() else 0
            out.append({"name": name, "path": str(p), "size_bytes": sz, "size_mb": round(sz / (1024 * 1024), 1), "exists": p.exists()})
        except Exception:
            pass
    return out


def clean_targets(config: AppConfig | None = None, dry_run: bool = True, targets: list[str] | None = None) -> list[dict[str, object]]:
    """Delete selected targets (or preview if dry_run)."""
    scanned = scan_clean_targets(config)
    selected = [t for t in scanned if (not targets or t["name"] in targets)]  # type: ignore
    if dry_run:
        return selected
    import shutil
    for t in selected:
        p = Path(str(t["path"]))
        if p.exists():
            try:
                if p.is_file():
                    p.unlink(missing_ok=True)
                else:
                    shutil.rmtree(p, ignore_errors=True)
            except Exception:
                pass
    return selected
