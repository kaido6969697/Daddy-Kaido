"""Content-addressed SHA-256 segment cache with atomic write-through and LRU disk-size eviction."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import time
from pathlib import Path
from typing import Any

ENGINE_SEGMENT_CACHE_VERSION = "0.5.0-seg1"


class SegmentCache:
    """Deterministic content-addressed MP4 segment cache bounded by `max_bytes` LRU eviction."""

    def __init__(self, cache_dir: Path, max_mb: int = 2048, enabled: bool = True) -> None:
        self.cache_dir = cache_dir.expanduser().resolve()
        self.max_bytes = max(1, int(max_mb)) * 1024 * 1024
        self.enabled = enabled
        self.cache_dir.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def compute_key(
        *,
        asset_sha256: str,
        shot_spec: dict[str, Any],
        style_spec: dict[str, Any],
        preset_spec: dict[str, Any],
        engine_version: str = ENGINE_SEGMENT_CACHE_VERSION,
    ) -> str:
        """Compute canonical SHA-256 hex digest over `(asset_sha, shot_params, style, preset, engine_version)`."""
        payload = {
            "engine_version": engine_version,
            "asset_sha256": asset_sha256,
            "shot": shot_spec,
            "style": style_spec,
            "preset": preset_spec,
        }
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def _entry_path(self, key: str, ext: str = ".mp4") -> Path:
        sub = self.cache_dir / key[:2]
        sub.mkdir(parents=True, exist_ok=True)
        return sub / f"{key}{ext}"

    def lookup(self, key: str, dest_path: Path | None = None) -> Path | None:
        """Return cached MP4 path (touching mtime for LRU) and optionally copy to `dest_path`."""
        if not self.enabled:
            return None
        entry = self._entry_path(key)
        if not entry.is_file() or entry.stat().st_size == 0:
            return None
        now = time.time()
        try:
            os.utime(entry, (now, now))
        except OSError:
            pass
        if dest_path is not None and dest_path.resolve() != entry.resolve():
            dest_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = dest_path.with_suffix(".tmp.mp4")
            shutil.copy2(entry, tmp)
            tmp.replace(dest_path)
            return dest_path
        return entry

    def store(self, key: str, rendered_file: Path, metadata: dict[str, Any] | None = None) -> Path:
        """Atomically persist `rendered_file` under `key` and run LRU eviction if over budget."""
        if not self.enabled or not rendered_file.is_file():
            return rendered_file
        entry = self._entry_path(key)
        tmp = entry.with_suffix(".tmp.mp4")
        shutil.copy2(rendered_file, tmp)
        tmp.replace(entry)
        if metadata is not None:
            meta_p = self._entry_path(key, ext=".json")
            meta_p.write_text(json.dumps(metadata, sort_keys=True), encoding="utf-8")
        self.evict_lru()
        return entry

    def load_metadata(self, key: str) -> dict[str, Any]:
        """Return persisted JSON metadata (e.g., speed strategy) for a cached segment."""
        if not self.enabled:
            return {}
        meta_p = self._entry_path(key, ext=".json")
        if meta_p.is_file():
            try:
                data = json.loads(meta_p.read_text(encoding="utf-8"))
                return data if isinstance(data, dict) else {}
            except (OSError, ValueError):
                return {}
        return {}

    def total_bytes(self) -> int:
        """Compute total byte footprint of `.mp4` files inside `cache_dir`."""
        total = 0
        for p in self.cache_dir.rglob("*.mp4"):
            if not p.name.endswith(".tmp.mp4"):
                try:
                    total += p.stat().st_size
                except OSError:
                    pass
        return total

    def evict_lru(self) -> list[str]:
        """Evict oldest-accessed cached `.mp4` segments until total size <= `self.max_bytes`."""
        entries: list[tuple[float, int, Path]] = []
        total = 0
        for p in self.cache_dir.rglob("*.mp4"):
            if p.name.endswith(".tmp.mp4"):
                continue
            try:
                st = p.stat()
                entries.append((st.st_mtime, st.st_size, p))
                total += st.st_size
            except OSError:
                continue
        if total <= self.max_bytes:
            return []
        entries.sort(key=lambda item: item[0])  # oldest mtime first
        evicted: list[str] = []
        for _mtime, size, path in entries:
            if total <= self.max_bytes:
                break
            stem = path.stem
            meta_p = path.with_suffix(".json")
            try:
                path.unlink(missing_ok=True)
                meta_p.unlink(missing_ok=True)
                total -= size
                evicted.append(stem)
            except OSError:
                continue
        return evicted
