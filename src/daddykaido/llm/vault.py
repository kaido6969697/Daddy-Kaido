"""Secure API key vault (~/.daddykaido/secrets.yaml) with 0600 permissions, env overrides, and optional keyring."""

from __future__ import annotations

import os
import stat
from pathlib import Path
from typing import Any

import yaml

from daddykaido.errors import LLMError

try:
    import keyring as _keyring_mod  # type: ignore[import-not-found]
except Exception:  # pragma: no cover - optional dependency
    _keyring_mod = None

KEYRING_SERVICE = "daddykaido"


def mask_api_key(key: str) -> str:
    """Mask an API key showing first 4 + last 2 chars (or '***' if too short)."""
    clean = key.strip()
    if not clean:
        return ""
    if len(clean) <= 6:
        return "***"
    return f"{clean[:4]}...{clean[-2:]}"


def _enforce_0600_permissions(path: Path) -> None:
    """Restrict secrets file permissions to owner read/write (0600) best-effort across OSes."""
    try:
        os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)
    except OSError:
        pass


class KeyVault:
    """Multi-key per-provider secret store backed by secrets.yaml, environment variables, and optional keyring."""

    def __init__(
        self,
        secrets_path: Path | str = "~/.daddykaido/secrets.yaml",
        environ: dict[str, str] | None = None,
        use_keyring: bool = False,
    ) -> None:
        self.secrets_path = Path(secrets_path).expanduser()
        self._environ = environ if environ is not None else dict(os.environ)
        self._use_keyring = bool(use_keyring and _keyring_mod is not None)

    def _read_store(self) -> dict[str, Any]:
        if not self.secrets_path.is_file():
            return {"keys": {}, "extra": {}, "services": {}}
        try:
            loaded = yaml.safe_load(self.secrets_path.read_text(encoding="utf-8")) or {}
        except (OSError, yaml.YAMLError) as exc:
            raise LLMError(
                f"Cannot read secrets file '{self.secrets_path}': {exc}",
                fix_hint="Check permissions or syntax of ~/.daddykaido/secrets.yaml.",
            ) from exc
        if not isinstance(loaded, dict):
            return {"keys": {}, "extra": {}, "services": {}}
        loaded.setdefault("keys", {})
        loaded.setdefault("extra", {})
        loaded.setdefault("services", {})
        return loaded

    def _write_store(self, data: dict[str, Any]) -> None:
        try:
            self.secrets_path.parent.mkdir(parents=True, exist_ok=True)
            temp_path = self.secrets_path.with_suffix(".yaml.tmp")
            temp_path.write_text(yaml.safe_dump(data, sort_keys=True), encoding="utf-8")
            _enforce_0600_permissions(temp_path)
            os.replace(temp_path, self.secrets_path)
            _enforce_0600_permissions(self.secrets_path)
        except OSError as exc:
            raise LLMError(
                f"Failed to write secrets file '{self.secrets_path}': {exc}",
                fix_hint="Verify write permissions on ~/.daddykaido.",
            ) from exc

    def add_key(self, provider_id: str, api_key: str, extra: dict[str, str] | None = None) -> str:
        """Append an API key (avoiding duplicates) for provider_id and return its masked preview."""
        clean = api_key.strip()
        if not clean:
            raise LLMError("API key cannot be empty.", fix_hint="Provide a non-empty API key string.")
        store = self._read_store()
        provider_keys: list[str] = list(store["keys"].get(provider_id, []))
        if clean not in provider_keys:
            provider_keys.append(clean)
        store["keys"][provider_id] = provider_keys
        if extra:
            existing_extra = dict(store["extra"].get(provider_id, {}))
            existing_extra.update({k: str(v) for k, v in extra.items() if v is not None})
            store["extra"][provider_id] = existing_extra
        self._write_store(store)

        if self._use_keyring and _keyring_mod is not None:
            try:
                _keyring_mod.set_password(KEYRING_SERVICE, provider_id, "\n".join(provider_keys))
            except Exception:
                pass
        return mask_api_key(clean)

    def remove_key(self, provider_id: str, index: int | None = None) -> int:
        """Remove a specific key index or all stored keys for provider_id. Returns count removed."""
        store = self._read_store()
        existing: list[str] = list(store["keys"].get(provider_id, []))
        if not existing:
            return 0
        if index is None:
            removed = len(existing)
            store["keys"].pop(provider_id, None)
        else:
            if not (0 <= index < len(existing)):
                raise LLMError(
                    f"Key index {index} out of range for '{provider_id}' (has {len(existing)} key(s)).",
                    fix_hint="Pass a valid 0-based key index or omit index to remove all keys for the provider.",
                )
            existing.pop(index)
            removed = 1
            if existing:
                store["keys"][provider_id] = existing
            else:
                store["keys"].pop(provider_id, None)
        self._write_store(store)
        if self._use_keyring and _keyring_mod is not None and index is None:
            try:
                _keyring_mod.delete_password(KEYRING_SERVICE, provider_id)
            except Exception:
                pass
        return removed

    def get_keys(self, provider_id: str, key_env_var: str = "") -> list[str]:
        """Return ordered list of raw API keys for provider_id (environment variable overrides/leads)."""
        keys: list[str] = []
        if key_env_var and self._environ.get(key_env_var):
            for raw_part in self._environ[key_env_var].split(","):
                cleaned = raw_part.strip()
                if cleaned and cleaned not in keys:
                    keys.append(cleaned)

        store = self._read_store()
        for stored_key in store["keys"].get(provider_id, []):
            if isinstance(stored_key, str) and stored_key.strip() and stored_key.strip() not in keys:
                keys.append(stored_key.strip())

        if not keys and self._use_keyring and _keyring_mod is not None:
            try:
                kr_val = _keyring_mod.get_password(KEYRING_SERVICE, provider_id)
                if kr_val:
                    for line in kr_val.splitlines():
                        if line.strip() and line.strip() not in keys:
                            keys.append(line.strip())
            except Exception:
                pass
        return keys

    def get_masked_keys(self, provider_id: str, key_env_var: str = "") -> list[str]:
        """Return masked representations of all active keys for safe UI/CLI display."""
        return [mask_api_key(k) for k in self.get_keys(provider_id, key_env_var=key_env_var)]

    def get_extra(self, provider_id: str) -> dict[str, str]:
        """Return extra provider fields (e.g. Cloudflare account_id) merged with env overrides."""
        store = self._read_store()
        extra = {str(k): str(v) for k, v in (store["extra"].get(provider_id) or {}).items()}
        if provider_id == "cloudflare_workers_ai" and self._environ.get("CLOUDFLARE_ACCOUNT_ID"):
            extra["account_id"] = self._environ["CLOUDFLARE_ACCOUNT_ID"].strip()
        return extra

    def add_service_key(self, service_id: str, api_key: str) -> str:
        """Store an API key for a non-LLM service (e.g. 'pexels', 'pixabay') under 'services' and return masked key."""
        clean = api_key.strip()
        if not clean:
            raise LLMError("Service API key cannot be empty.", fix_hint="Provide a non-empty API key string.")
        svc = service_id.strip().lower()
        store = self._read_store()
        svc_keys: list[str] = list(store["services"].get(svc, []))
        if clean not in svc_keys:
            svc_keys.append(clean)
        store["services"][svc] = svc_keys
        self._write_store(store)
        return mask_api_key(clean)

    def remove_service_key(self, service_id: str) -> int:
        """Remove stored keys for a non-LLM service under 'services'. Returns count removed."""
        svc = service_id.strip().lower()
        store = self._read_store()
        existing: list[str] = list(store["services"].get(svc, []))
        if not existing:
            return 0
        store["services"].pop(svc, None)
        self._write_store(store)
        return len(existing)

    def get_service_keys(self, service_id: str, key_env_var: str = "") -> list[str]:
        """Return ordered raw API keys for a non-LLM service (env override first, then secrets.yaml['services'])."""
        svc = service_id.strip().lower()
        env_name = key_env_var or f"{svc.upper()}_API_KEY"
        keys: list[str] = []
        if env_name and self._environ.get(env_name):
            for part in self._environ[env_name].split(","):
                if part.strip() and part.strip() not in keys:
                    keys.append(part.strip())
        store = self._read_store()
        for raw in store["services"].get(svc, []):
            if isinstance(raw, str) and raw.strip() and raw.strip() not in keys:
                keys.append(raw.strip())
        return keys

    def get_masked_service_keys(self, service_id: str, key_env_var: str = "") -> list[str]:
        """Return masked representations of all active service keys."""
        return [mask_api_key(k) for k in self.get_service_keys(service_id, key_env_var=key_env_var)]

    def all_raw_secrets(self, env_vars: list[str] | None = None) -> list[str]:
        """Collect all known LLM & service secrets so logging_setup.SecretRedactor scrubs them automatically."""
        secrets: list[str] = []
        store = self._read_store()
        for section in ("keys", "services"):
            for key_list in (store.get(section) or {}).values():
                if isinstance(key_list, list):
                    for item in key_list:
                        if isinstance(item, str) and item.strip():
                            secrets.append(item.strip())
        default_svc_envs = ["PEXELS_API_KEY", "PIXABAY_API_KEY", "NASA_API_KEY", "OPENVERSE_API_KEY"]
        for env_name in [*(env_vars or []), *default_svc_envs]:
            if env_name and self._environ.get(env_name):
                secrets.append(self._environ[env_name].strip())
        return secrets
