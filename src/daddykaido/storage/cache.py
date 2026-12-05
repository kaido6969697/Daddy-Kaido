"""Content-addressed SHA-256 disk cache optionally indexed in StorageDB."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from daddykaido.storage.db import StorageDB


def sha256_bytes(data: bytes) -> str:
    """Compute hex SHA-256 digest of in-memory bytes."""
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path | str) -> str:
    """Compute hex SHA-256 digest of a file in 64KB chunks."""
    digest = hashlib.sha256()
    with Path(path).expanduser().open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


class ContentCache:
    """Content-hash cache storing blobs on disk by SHA-256 with optional SQLite index."""

    def __init__(self, cache_dir: Path | str, db: StorageDB | None = None) -> None:
        self.cache_dir = Path(cache_dir).expanduser().resolve()
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.db = db

    def _blob_path(self, content_hash: str, suffix: str = ".bin") -> Path:
        ext = suffix if suffix.startswith(".") else f".{suffix}"
        shard = self.cache_dir / content_hash[:2]
        shard.mkdir(parents=True, exist_ok=True)
        return shard / f"{content_hash}{ext}"

    def put_bytes(
        self,
        key: str,
        data: bytes,
        namespace: str = "default",
        suffix: str = ".bin",
        metadata: dict[str, Any] | None = None,
    ) -> Path:
        """Write raw bytes into content-addressed storage and index under namespace:key."""
        digest = sha256_bytes(data)
        target = self._blob_path(digest, suffix=suffix)
        if not target.is_file():
            temp = target.with_suffix(target.suffix + ".tmp")
            temp.write_bytes(data)
            temp.replace(target)
        full_key = f"{namespace}:{key}"
        if self.db is not None:
            self.db.upsert_cache_entry(
                cache_key=full_key,
                namespace=namespace,
                content_hash=digest,
                payload_path=str(target),
                size_bytes=len(data),
                metadata=metadata,
            )
        else:
            index_file = self.cache_dir / f"{sha256_bytes(full_key.encode('utf-8'))}.idx.json"
            index_file.write_text(
                json.dumps({"cache_key": full_key, "content_hash": digest, "payload_path": str(target)}),
                encoding="utf-8",
            )
        return target

    def get_bytes(self, key: str, namespace: str = "default") -> bytes | None:
        """Retrieve cached bytes for namespace:key if present and intact on disk."""
        full_key = f"{namespace}:{key}"
        payload_path: Path | None = None
        expected_hash: str | None = None

        if self.db is not None:
            entry = self.db.get_cache_entry(full_key)
            if entry:
                payload_path = Path(entry["payload_path"])
                expected_hash = entry["content_hash"]
        else:
            index_file = self.cache_dir / f"{sha256_bytes(full_key.encode('utf-8'))}.idx.json"
            if index_file.is_file():
                info = json.loads(index_file.read_text(encoding="utf-8"))
                payload_path = Path(info["payload_path"])
                expected_hash = info["content_hash"]

        if payload_path is None or not payload_path.is_file():
            return None
        raw = payload_path.read_bytes()
        if expected_hash and sha256_bytes(raw) != expected_hash:
            return None
        return raw

    def put_json(self, key: str, obj: Any, namespace: str = "json") -> Path:
        """Serialize JSON value canonically and store in cache."""
        encoded = json.dumps(obj, sort_keys=True, ensure_ascii=False).encode("utf-8")
        return self.put_bytes(key=key, data=encoded, namespace=namespace, suffix=".json")

    def get_json(self, key: str, namespace: str = "json") -> Any | None:
        """Read cached JSON object or return None on miss."""
        raw = self.get_bytes(key=key, namespace=namespace)
        if raw is None:
            return None
        return json.loads(raw.decode("utf-8"))
