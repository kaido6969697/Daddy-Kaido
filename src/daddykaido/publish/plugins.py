"""Publisher plugin interface (type publisher) with export_pack implementation."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from daddykaido.project.models import Project
from daddykaido.config import AppConfig

# Publisher plugin interface:
#   type: "publisher"
#   method: publish_pack(project: Project, out_dir: Path, config: AppConfig) -> dict
#
# DO NOT implement automatic uploading here.
# Platform APIs (e.g., YouTube Data API) may restrict uploads from unverified apps.
# Users should verify current platform policy before building an uploader plugin.
# See docs/SECURITY.md for publisher plugin contract.


def export_pack(project: Project, out_dir: Path, config: AppConfig | None = None, **kwargs: Any) -> dict[str, Any]:
    """
    Reference publisher plugin: assembles the local export pack (no upload).
    This is the ONE built-in publisher implementation required for tests.
    """
    from daddykaido.publish.pack import assemble_publish_pack
    dest = assemble_publish_pack(project, config=config, out_dir=out_dir)
    return {"ok": True, "publisher": "export_pack", "out_dir": str(dest), "note": "Local pack only — uploading requires a separate verified publisher plugin per platform policy."}
