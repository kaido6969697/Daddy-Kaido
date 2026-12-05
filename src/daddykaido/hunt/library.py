"""Local reusable SQLite asset library with FTS5 (falling back to LIKE), license provenance, recent-project tracking & pruning."""

from __future__ import annotations

import json
import re
import sqlite3
import time
from pathlib import Path
from typing import Any

from daddykaido.hunt.download import DownloadedAssetInfo
from daddykaido.hunt.license import normalize_license
from daddykaido.hunt.models import Candidate, License, MediaKind, OrientationKind, Rendition
from daddykaido.storage.db import StorageDB

_TOKEN_RE = re.compile(r"[a-zA-Z0-9]{2,}")


def make_library_asset_id(source: str, source_id: str) -> str:
    """Create a deterministic safe asset_id for `source` + `source_id`."""
    clean_sid = "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in source_id)
    return f"lib_{source.lower()}_{clean_sid}"[:64]


def row_to_candidate(d: dict[str, Any]) -> Candidate:
    """Convert an `asset_library` row dict back into a `Candidate` pointing to local `file://` media."""
    lpath = Path(str(d["local_path"])).resolve()
    tpath = Path(str(d.get("thumbnail_path") or "")).resolve() if d.get("thumbnail_path") else None
    w, h = int(d.get("width") or 0), int(d.get("height") or 0)
    orient: OrientationKind = "portrait" if h > w else ("landscape" if w > h else "square")
    base_lic = normalize_license(str(d["license_id"]), str(d.get("license_url") or ""), source=str(d["source"]))
    lic = License(
        id=str(d["license_id"]),
        name=str(d["license_name"]),
        url=str(d.get("license_url") or base_lic.url),
        commercial_ok=True,
        attribution_required=bool(d.get("attribution_required")),
        share_alike="sa" in str(d["license_id"]).lower(),
        no_derivatives=False,
        requires_credit_text=bool(d.get("requires_credit_text")),
    )
    file_uri = lpath.as_uri()
    mime = "video/mp4" if d["kind"] == "video" else "image/jpeg"
    raw_meta = json.loads(str(d.get("raw_metadata_json") or "{}"))
    raw_meta["library_asset_id"] = d["asset_id"]
    fsize = lpath.stat().st_size if lpath.is_file() else 0
    return Candidate(
        source=str(d["source"]),
        source_id=str(d["source_id"]),
        kind=d["kind"],
        page_url=str(d.get("page_url") or ""),
        title=str(d.get("title") or ""),
        tags=[t.strip() for t in str(d.get("tags_text") or "").split(",") if t.strip()],
        description=str(d.get("queries_text") or ""),
        author=str(d.get("author") or ""),
        author_url=str(d.get("author_url") or ""),
        duration=float(d.get("duration") or 0.0),
        width=w,
        height=h,
        fps=float(d.get("fps") or 0.0),
        orientation=orient,
        renditions=[Rendition(url=file_uri, width=w, height=h, fps=float(d.get("fps") or 0.0), size=fsize, mime=mime, quality="local")],
        preview_url=tpath.as_uri() if (tpath and tpath.is_file()) else file_uri,
        preview_local_path=str(tpath) if (tpath and tpath.is_file()) else "",
        license=lic,
        retrieved_at=str(d.get("retrieved_at") or ""),
        raw_ref=raw_meta,
        phash=str(d.get("phash") or ""),
    )


class AssetLibrary:
    """Reusable local media catalog backed by Phase 1 SQLite (`asset_library`, `asset_library_fts`, `library_usage`, `assets`)."""

    def __init__(self, db: StorageDB) -> None:
        self.db = db

    def register_downloaded_candidate(
        self,
        candidate: Candidate,
        dl: DownloadedAssetInfo,
        matched_query: str = "",
        project_id: str = "",
        shot_id: str = "",
    ) -> str:
        """Upsert a downloaded + probed Candidate into `asset_library` and Phase 1 `assets`, returning `asset_id`."""
        asset_id = make_library_asset_id(candidate.source, candidate.source_id)
        now_ts = time.time()
        tags_str = ", ".join(candidate.tags)

        existing = self.get(asset_id)
        prev_q = {q.strip().lower() for q in (existing.get("queries_text", "").split("|") if existing else []) if q.strip()}
        if matched_query.strip():
            prev_q.add(matched_query.strip().lower())
        queries_str = " | ".join(sorted(prev_q))
        search_blob = f"{candidate.title} {tags_str} {queries_str} {candidate.description}"
        lic = candidate.license

        with self.db.connection() as conn:
            conn.execute(
                """
                INSERT INTO asset_library (
                    asset_id, source, source_id, kind, local_path, proxy_path, thumbnail_path, sha256,
                    duration, width, height, fps, phash, title, tags_text, queries_text,
                    author, author_url, page_url, license_id, license_name, license_url,
                    attribution_required, requires_credit_text, retrieved_at, raw_metadata_json, last_used_ts
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(source, source_id) DO UPDATE SET
                    local_path=excluded.local_path, proxy_path=excluded.proxy_path, thumbnail_path=excluded.thumbnail_path,
                    sha256=excluded.sha256, duration=excluded.duration, width=excluded.width, height=excluded.height,
                    fps=excluded.fps, phash=COALESCE(NULLIF(excluded.phash, ''), asset_library.phash),
                    queries_text=excluded.queries_text, last_used_ts=excluded.last_used_ts
                """,
                (
                    asset_id, candidate.source.lower(), candidate.source_id, candidate.kind,
                    dl.local_path, dl.proxy_path, dl.thumbnail_path, dl.sha256,
                    dl.duration, dl.width, dl.height, dl.fps, dl.phash or candidate.phash,
                    candidate.title, tags_str, queries_str, candidate.author, candidate.author_url, candidate.page_url,
                    lic.id, lic.name, lic.url, 1 if lic.attribution_required else 0, 1 if lic.requires_credit_text else 0,
                    candidate.retrieved_at, json.dumps(candidate.raw_ref or {}, ensure_ascii=False), now_ts,
                ),
            )
            try:
                conn.execute("DELETE FROM asset_library_fts WHERE asset_id = ?", (asset_id,))
                conn.execute("INSERT INTO asset_library_fts (asset_id, search_blob) VALUES (?, ?)", (asset_id, search_blob))
            except sqlite3.OperationalError:
                pass
            if project_id and shot_id:
                conn.execute(
                    "INSERT OR REPLACE INTO library_usage (asset_id, project_id, shot_id, used_ts) VALUES (?, ?, ?, ?)",
                    (asset_id, project_id, shot_id, now_ts),
                )

        attr = f"{candidate.author} ({candidate.source})".strip() if candidate.author else candidate.source
        self.db.upsert_asset(
            asset_id=asset_id, path=dl.local_path, asset_type=candidate.kind,
            duration=dl.duration if candidate.kind == "video" else None, license_name=lic.id,
            source_url=candidate.page_url, attribution=attr, sha256=dl.sha256,
        )
        return asset_id

    def record_usage(self, asset_id: str, project_id: str, shot_id: str) -> None:
        now_ts = time.time()
        with self.db.connection() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO library_usage (asset_id, project_id, shot_id, used_ts) VALUES (?, ?, ?, ?)",
                (asset_id, project_id, shot_id, now_ts),
            )
            conn.execute("UPDATE asset_library SET last_used_ts = ? WHERE asset_id = ?", (now_ts, asset_id))

    def get(self, asset_id: str) -> dict[str, Any] | None:
        with self.db.connection() as conn:
            row = conn.execute("SELECT * FROM asset_library WHERE asset_id = ?", (asset_id,)).fetchone()
        return dict(row) if row else None

    def list_all(self, kind: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        with self.db.connection() as conn:
            if kind:
                rows = conn.execute("SELECT * FROM asset_library WHERE kind = ? ORDER BY last_used_ts DESC LIMIT ?", (kind, limit)).fetchall()
            else:
                rows = conn.execute("SELECT * FROM asset_library ORDER BY last_used_ts DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]

    def search_candidates(self, query: str, kind: MediaKind = "video", limit: int = 15) -> list[Candidate]:
        """Search local library via SQLite FTS5 (or LIKE fallback) and return valid local `Candidate`s."""
        tokens = [t.lower() for t in _TOKEN_RE.findall(query)]
        if not tokens:
            return []
        with self.db.connection() as conn:
            try:
                fts_expr = " OR ".join(f'"{t}"*' for t in tokens[:8])
                rows = conn.execute(
                    "SELECT l.* FROM asset_library l JOIN asset_library_fts f ON l.asset_id = f.asset_id "
                    "WHERE f.asset_library_fts MATCH ? AND l.kind = ? LIMIT ?",
                    (fts_expr, kind, limit),
                ).fetchall()
            except sqlite3.OperationalError:
                clauses = " OR ".join(["(LOWER(title || ' ' || tags_text || ' ' || queries_text) LIKE ?)"] * len(tokens[:6]))
                rows = conn.execute(
                    f"SELECT * FROM asset_library WHERE ({clauses}) AND kind = ? LIMIT ?",
                    [*[f"%{t}%" for t in tokens[:6]], kind, limit],
                ).fetchall()
        return [row_to_candidate(dict(r)) for r in rows if Path(str(r["local_path"])).is_file()]

    def recent_project_usage_counts(self, current_project_id: str = "", window_projects: int = 5) -> dict[str, int]:
        with self.db.connection() as conn:
            proj_rows = conn.execute(
                "SELECT project_id, MAX(used_ts) AS latest FROM library_usage WHERE project_id != ? "
                "GROUP BY project_id ORDER BY latest DESC LIMIT ?",
                (current_project_id, max(1, window_projects)),
            ).fetchall()
            recent_pids = [str(r["project_id"]) for r in proj_rows]
            if not recent_pids:
                return {}
            ph = ",".join("?" for _ in recent_pids)
            usage_rows = conn.execute(
                f"SELECT a.source, a.source_id, COUNT(DISTINCT u.project_id) AS proj_cnt FROM library_usage u "
                f"JOIN asset_library a ON a.asset_id = u.asset_id WHERE u.project_id IN ({ph}) GROUP BY a.source, a.source_id",
                recent_pids,
            ).fetchall()
        return {f"{str(r['source']).lower()}:{r['source_id']}": int(r["proj_cnt"]) for r in usage_rows}

    def stats(self) -> dict[str, Any]:
        rows = self.list_all(limit=10000)
        total_bytes, missing = 0, 0
        by_source: dict[str, int] = {}
        by_kind: dict[str, int] = {}
        for r in rows:
            by_source[r["source"]] = by_source.get(r["source"], 0) + 1
            by_kind[r["kind"]] = by_kind.get(r["kind"], 0) + 1
            p = Path(str(r["local_path"]))
            if p.is_file():
                total_bytes += p.stat().st_size
            else:
                missing += 1
        return {"total_assets": len(rows), "total_size_mb": round(total_bytes / (1024 * 1024), 2), "by_source": by_source, "by_kind": by_kind, "missing_files": missing}

    def prune(self, unused_days: float = 30.0, remove_missing_only: bool = False, dry_run: bool = True) -> dict[str, Any]:
        cutoff = time.time() - max(0.0, unused_days) * 86400.0
        rows = self.list_all(limit=10000)
        with self.db.connection() as conn:
            used_ids = {str(r["asset_id"]) for r in conn.execute("SELECT DISTINCT asset_id FROM library_usage").fetchall()}
        to_prune: list[dict[str, Any]] = []
        for r in rows:
            aid, lpath = str(r["asset_id"]), Path(str(r["local_path"]))
            is_missing = not lpath.is_file()
            is_stale = (not remove_missing_only) and (aid not in used_ids) and (float(r.get("last_used_ts") or 0.0) < cutoff)
            if is_missing or is_stale:
                to_prune.append({"asset_id": aid, "local_path": str(lpath), "reason": "missing_file" if is_missing else "unused_stale"})

        if not dry_run and to_prune:
            with self.db.connection() as conn:
                for item in to_prune:
                    aid = item["asset_id"]
                    row = self.get(aid)
                    if row:
                        for fkey in ("local_path", "proxy_path", "thumbnail_path"):
                            Path(str(row.get(fkey) or "")).unlink(missing_ok=True)
                    conn.execute("DELETE FROM asset_library WHERE asset_id = ?", (aid,))
                    conn.execute("DELETE FROM library_usage WHERE asset_id = ?", (aid,))
                    try:
                        conn.execute("DELETE FROM asset_library_fts WHERE asset_id = ?", (aid,))
                    except sqlite3.OperationalError:
                        pass
        return {"dry_run": dry_run, "pruned_count": len(to_prune), "items": to_prune}
