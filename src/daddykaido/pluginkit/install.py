"""Install plugin .dkplugin: verify checksums, show permissions, require confirmation."""

from __future__ import annotations

import hashlib
import zipfile
from pathlib import Path
import yaml

from daddykaido.config import AppConfig, load_config


def verify_and_install(plugin_path: Path, config: AppConfig | None = None, confirm: bool = False) -> dict:
    """Verify checksums and install plugin to user_plugins_dir if confirmed."""
    cfg = config or load_config()
    plugin_path = Path(plugin_path)
    if not plugin_path.is_file():
        raise FileNotFoundError(f"Plugin file not found: {plugin_path}")
    with zipfile.ZipFile(plugin_path, 'r') as z:
        names = z.namelist()
        if "plugin.yaml" not in names or "checksums.sha256" not in names:
            raise ValueError("Invalid .dkplugin: missing plugin.yaml or checksums.sha256")
        manifest = yaml.safe_load(z.read("plugin.yaml").decode())
        perms = manifest.get("permissions", {})
        checks = z.read("checksums.sha256").decode().splitlines()
        # verify
        for line in checks:
            if not line.strip():
                continue
            h, fname = line.split(None, 1)
            data = z.read(fname.strip())
            actual = hashlib.sha256(data).hexdigest()
            if actual != h:
                raise ValueError(f"Checksum mismatch for {fname}: expected {h}, got {actual}")
        if not confirm:
            return {"ok": False, "needs_confirm": True, "manifest": manifest, "permissions": perms, "message": "Show permissions and require explicit confirmation -- run with confirm=True"}
        # install: extract to user_plugins_dir/<name>
        dest = Path(cfg.user_plugins_dir).expanduser().resolve() / str(manifest.get("name"))
        dest.mkdir(parents=True, exist_ok=True)
        z.extractall(dest)
        return {"ok": True, "installed_to": str(dest), "manifest": manifest, "permissions": perms}
