"""Package a plugin as .dkplugin zip with plugin.yaml, code, README, checksums."""

from __future__ import annotations

import hashlib
import zipfile
from pathlib import Path
import yaml


def package_plugin(plugin_dir: Path, out_path: Path) -> Path:
    """Zip plugin_dir into .dkplugin with checksums.sha256."""
    plugin_dir = Path(plugin_dir)
    out_path = Path(out_path)
    if not (plugin_dir / "plugin.yaml").is_file():
        raise ValueError("plugin.yaml missing in plugin_dir")
    # validate manifest minimal
    data = yaml.safe_load((plugin_dir / "plugin.yaml").read_text(encoding="utf-8"))
    if not data.get("name") or not data.get("type"):
        raise ValueError("plugin.yaml must have name and type")
    # collect files
    files = [p for p in plugin_dir.rglob("*") if p.is_file()]
    checks = []
    for f in files:
        h = hashlib.sha256(f.read_bytes()).hexdigest()
        checks.append(f"{h}  {f.relative_to(plugin_dir).as_posix()}")
    checks_text = "\n".join(sorted(checks)) + "\n"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out_path, 'w', compression=zipfile.ZIP_DEFLATED) as z:
        for f in files:
            z.write(f, arcname=f.relative_to(plugin_dir).as_posix())
        z.writestr("checksums.sha256", checks_text)
    return out_path
