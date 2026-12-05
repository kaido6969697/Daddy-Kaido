"""Compact versioned Project snapshots (`v1`, `v2`, ...), human-readable diffs, and restore (including hunt_state & RenderPlan hash)."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from daddykaido.commands.base import restore_project_in_place
from daddykaido.config import AppConfig, load_config
from daddykaido.errors import QAError
from daddykaido.project.models import Project
from daddykaido.render.caps import detect_render_capabilities
from daddykaido.render.plan import build_render_plan
from daddykaido.storage.db import StorageDB


def _utc_now() -> str:
    return datetime.now(tz=timezone.utc).isoformat()


class SnapshotMeta(BaseModel):
    """Metadata header stored inside a compact versioned QA project snapshot."""

    version: str
    created_at: str
    label: str = ""
    project_id: str
    render_plan_hash: str
    shot_count: int = 0


class SnapshotDiff(BaseModel):
    """Human-readable & machine-readable diff between two project snapshots."""

    v1: str
    v2: str
    render_plan_hash_changed: bool = False
    changed_shots: list[dict[str, Any]] = Field(default_factory=list)
    added_shots: list[str] = Field(default_factory=list)
    removed_shots: list[str] = Field(default_factory=list)
    changed_assets: list[str] = Field(default_factory=list)
    changed_styles: dict[str, tuple[Any, Any]] = Field(default_factory=dict)
    changed_export: dict[str, tuple[Any, Any]] = Field(default_factory=dict)
    summary_lines: list[str] = Field(default_factory=list)


def compute_render_plan_hash(project: Project, config: AppConfig | None = None) -> str:
    """Compute a deterministic SHA-256 hex digest of the project's current `RenderPlan` IR."""
    cfg = config or AppConfig()
    caps = detect_render_capabilities()
    try:
        plan = build_render_plan(project, cfg, caps)
        payload = plan.model_dump(mode="json")
    except Exception:
        payload = {"project": project.model_dump(mode="json")}
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()[:16]


def _dump_hunt_state_rows(db: StorageDB | None, project_id: str) -> list[dict[str, Any]]:
    if db is None:
        return []
    with db.connection() as conn:
        rows = conn.execute("SELECT * FROM hunt_state WHERE project_id = ? ORDER BY shot_id", (project_id,)).fetchall()
    return [dict(r) for r in rows]


def _restore_hunt_state_rows(db: StorageDB | None, project_id: str, rows: list[dict[str, Any]]) -> None:
    if db is None:
        return
    with db.connection() as conn:
        conn.execute("DELETE FROM hunt_state WHERE project_id = ?", (project_id,))
        for r in rows:
            conn.execute(
                """
                INSERT INTO hunt_state (project_id, shot_id, plan_hash, status, result_json, updated_ts)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    project_id,
                    str(r["shot_id"]),
                    str(r.get("plan_hash", "")),
                    str(r.get("status", "resolved")),
                    str(r.get("result_json", "{}")),
                    float(r.get("updated_ts", 0.0)),
                ),
            )


def default_snapshots_dir(project: Project, config: AppConfig | None = None) -> Path:
    """Return the default workspace snapshot folder for `project.id`."""
    cfg = config or load_config()
    ws = cfg.ensure_workspace()
    out = ws.projects / "snapshots" / project.id
    out.mkdir(parents=True, exist_ok=True)
    return out


class SnapshotStore:
    """Manages sequential `v1.json`, `v2.json`, ... snapshots with diff and restore."""

    def __init__(self, root_dir: Path, db: StorageDB | None = None, config: AppConfig | None = None) -> None:
        self.root_dir = Path(root_dir).expanduser().resolve()
        self.root_dir.mkdir(parents=True, exist_ok=True)
        self.db = db
        self.config = config

    def list_versions(self) -> list[str]:
        """Return existing version tags sorted numerically (`['v1', 'v2', ...]`)."""
        vers: list[tuple[int, str]] = []
        for f in self.root_dir.glob("v*.json"):
            stem = f.stem
            if stem.startswith("v") and stem[1:].isdigit():
                vers.append((int(stem[1:]), stem))
        vers.sort(key=lambda t: t[0])
        return [v for _, v in vers]

    def _next_version(self) -> str:
        existing = self.list_versions()
        if not existing:
            return "v1"
        last_num = int(existing[-1][1:])
        return f"v{last_num + 1}"

    def _path_for(self, version: str) -> Path:
        tag = version if version.startswith("v") else f"v{version}"
        return self.root_dir / f"{tag}.json"

    def create_snapshot(self, project: Project, label: str = "", version: str | None = None) -> SnapshotMeta:
        """Persist a compact JSON snapshot including Project, `hunt_state`, and `render_plan_hash`."""
        ver = version or self._next_version()
        v_clips = [c for t in project.tracks if t.kind == "video" for c in t.clips]
        meta = SnapshotMeta(
            version=ver,
            created_at=_utc_now(),
            label=label,
            project_id=project.id,
            render_plan_hash=compute_render_plan_hash(project, self.config),
            shot_count=len(v_clips),
        )
        bundle = {
            "meta": meta.model_dump(mode="json"),
            "project": project.model_dump(mode="json"),
            "hunt_state": _dump_hunt_state_rows(self.db, project.id),
        }
        out = self._path_for(ver)
        tmp = out.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(bundle, separators=(",", ":"), ensure_ascii=False), encoding="utf-8")
        tmp.replace(out)
        return meta

    def load_bundle(self, version: str) -> dict[str, Any]:
        """Load raw snapshot bundle for `version` or raise `QAError`."""
        path = self._path_for(version)
        if not path.is_file():
            raise QAError(
                f"Snapshot '{version}' not found at '{path}'.",
                fix_hint=f"Available snapshots: {', '.join(self.list_versions()) or 'none'}",
            )
        return json.loads(path.read_text(encoding="utf-8"))

    def restore(self, project: Project, version: str) -> SnapshotMeta:
        """Restore `project` in place (and SQLite `hunt_state`) from `version`."""
        bundle = self.load_bundle(version)
        restore_project_in_place(project, bundle["project"])
        _restore_hunt_state_rows(self.db, project.id, list(bundle.get("hunt_state") or []))
        return SnapshotMeta.model_validate(bundle["meta"])

    def diff(self, v1: str, v2: str) -> SnapshotDiff:
        """Compute a human-readable diff between two stored snapshot versions."""
        b1, b2 = self.load_bundle(v1), self.load_bundle(v2)
        p1, p2 = Project.model_validate(b1["project"]), Project.model_validate(b2["project"])
        m1, m2 = SnapshotMeta.model_validate(b1["meta"]), SnapshotMeta.model_validate(b2["meta"])

        def _shot_map(p: Project) -> dict[str, dict[str, Any]]:
            res: dict[str, dict[str, Any]] = {}
            for t in p.tracks:
                if t.kind != "video":
                    continue
                for idx, c in enumerate(t.clips):
                    sid = (p.assets.get(c.asset_id).shot_id if c.asset_id in p.assets else None) or (
                        c.id.removeprefix("clip_") if c.id.startswith("clip_") else f"shot_{idx + 1:03d}"
                    )
                    res[sid] = {
                        "asset_id": c.asset_id,
                        "start": round(c.start, 3),
                        "duration": round(c.duration, 3),
                        "in_point": round(c.in_point, 3),
                        "speed": round(c.speed, 3),
                        "transition_out": c.transition_out.plugin if c.transition_out else "cut",
                        "keyframes": [(k.property, k.value) for k in c.keyframes],
                    }
            return res

        s1, s2 = _shot_map(p1), _shot_map(p2)
        added = sorted(set(s2) - set(s1))
        removed = sorted(set(s1) - set(s2))
        changed_shots: list[dict[str, Any]] = []
        for sid in sorted(set(s1) & set(s2)):
            if s1[sid] != s2[sid]:
                fields = {k: (s1[sid][k], s2[sid][k]) for k in s1[sid] if s1[sid][k] != s2[sid][k]}
                changed_shots.append({"shot_id": sid, "changes": fields})

        a1, a2 = p1.assets, p2.assets
        changed_assets = sorted(
            [aid for aid in (set(a1) | set(a2)) if (aid not in a1) or (aid not in a2) or (a1[aid].path != a2[aid].path)]
        )
        st1, st2 = p1.style.model_dump(mode="json"), p2.style.model_dump(mode="json")
        changed_styles = {k: (st1[k], st2[k]) for k in st1 if st1[k] != st2.get(k)}
        changed_export = {
            k: (p1.export.get(k), p2.export.get(k))
            for k in sorted(set(p1.export) | set(p2.export))
            if p1.export.get(k) != p2.export.get(k)
        }

        lines: list[str] = []
        if m1.render_plan_hash != m2.render_plan_hash:
            lines.append(f"RenderPlan hash: {m1.render_plan_hash} -> {m2.render_plan_hash}")
        for cs in changed_shots:
            parts = ", ".join(f"{k}: {v[0]} -> {v[1]}" for k, v in cs["changes"].items())
            lines.append(f"Shot {cs['shot_id']}: {parts}")
        if added:
            lines.append(f"Added shots: {', '.join(added)}")
        if removed:
            lines.append(f"Removed shots: {', '.join(removed)}")
        for k, (ov, nv) in changed_styles.items():
            lines.append(f"Style.{k}: {ov} -> {nv}")
        for k, (ov, nv) in changed_export.items():
            lines.append(f"Export.{k}: {ov} -> {nv}")
        if not lines:
            lines.append("No differences detected.")

        return SnapshotDiff(
            v1=m1.version,
            v2=m2.version,
            render_plan_hash_changed=(m1.render_plan_hash != m2.render_plan_hash),
            changed_shots=changed_shots,
            added_shots=added,
            removed_shots=removed,
            changed_assets=changed_assets,
            changed_styles=changed_styles,
            changed_export=changed_export,
            summary_lines=lines,
        )
