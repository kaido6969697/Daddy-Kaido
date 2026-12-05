"""Opaque file serving, upload validation via ffprobe, traversal protection."""

from __future__ import annotations

import hashlib
import mimetypes
from pathlib import Path

from daddykaido.config import AppConfig, load_config
from daddykaido.media.probe import probe_media

MAX_UPLOAD_BYTES = 500 * 1024 * 1024
ALLOWED_MIMES = {"video/mp4", "video/quicktime", "audio/mpeg", "audio/wav", "audio/x-wav", "audio/mp4", "audio/ogg", "audio/flac", "image/jpeg", "image/png"}


def workspace_root(config: AppConfig | None = None) -> Path:
    cfg = config or load_config()
    return cfg.ensure_workspace().root


def opaque_id_for_path(path: Path, config: AppConfig | None = None, workspace_root: Path | None = None) -> str:  # type: ignore
    rel = Path(path).resolve().as_posix().encode()
    if workspace_root is not None:
        root = Path(workspace_root).resolve().as_posix().encode()
    else:
        root = workspace_root_from_cfg(config).resolve().as_posix().encode()  # type: ignore
    return hashlib.sha256(root + b"|" + rel).hexdigest()[:16]


def workspace_root_from_cfg(config: AppConfig | None = None) -> Path:
    cfg = config or load_config()
    return cfg.ensure_workspace().root


def resolve_opaque_id(oid: str, config: AppConfig | None = None, workspace_root: Path | None = None) -> Path | None:  # type: ignore
    root = Path(workspace_root).resolve() if workspace_root is not None else workspace_root_from_cfg(config)
    for p in root.rglob("*"):
        if p.is_file():
            if opaque_id_for_path(p, config, workspace_root=root) == oid:
                return p
    return None


def validate_upload(path: Path, max_bytes: int = MAX_UPLOAD_BYTES) -> dict:
    p = Path(path)
    if not p.is_file():
        return {"ok": False, "reason": "File not found"}
    sz = p.stat().st_size
    if sz > max_bytes:
        return {"ok": False, "reason": f"File too large: {sz} > {max_bytes}"}
    # ffprobe check optional — allow if mime ok or probe succeeds
    try:
        probe_media(p)
        return {"ok": True, "reason": "ok"}
    except Exception as exc:
        mime, _ = mimetypes.guess_type(str(p))
        if mime in ALLOWED_MIMES:
            return {"ok": True, "reason": "ok"}
        return {"ok": False, "reason": f"ffprobe failed: {exc}"}
