"""Local Whisper model manager (list, download with disk check + HTTP Range resume, delete)."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Callable

import httpx
from pydantic import BaseModel

from daddykaido.errors import MediaError

MODEL_CATALOG: dict[str, dict[str, object]] = {
    "tiny": {
        "repo": "Systran/faster-whisper-tiny",
        "approx_mb": 78,
        "files": ["config.json", "model.bin", "tokenizer.json", "vocabulary.txt"],
    },
    "base": {
        "repo": "Systran/faster-whisper-base",
        "approx_mb": 148,
        "files": ["config.json", "model.bin", "tokenizer.json", "vocabulary.txt"],
    },
    "small": {
        "repo": "Systran/faster-whisper-small",
        "approx_mb": 488,
        "files": ["config.json", "model.bin", "tokenizer.json", "vocabulary.txt"],
    },
    "medium": {
        "repo": "Systran/faster-whisper-medium",
        "approx_mb": 1530,
        "files": ["config.json", "model.bin", "tokenizer.json", "vocabulary.txt"],
    },
    "large-v3": {
        "repo": "Systran/faster-whisper-large-v3",
        "approx_mb": 3100,
        "files": ["config.json", "model.bin", "preprocessor_config.json", "tokenizer.json", "vocabulary.json"],
    },
}


class LocalModelInfo(BaseModel):
    """Status of a Whisper model inside the local models directory."""

    name: str
    repo: str
    approx_mb: int
    installed: bool
    local_dir: str
    bytes_on_disk: int = 0


class ModelManager:
    """Manages one-time local Whisper model downloads with disk checks, resume support, and offline diagnostics."""

    def __init__(
        self,
        models_dir: Path | str = "~/.daddykaido/models",
        hf_base_url: str = "https://huggingface.co",
    ) -> None:
        self.models_dir = Path(models_dir).expanduser().resolve()
        self.models_dir.mkdir(parents=True, exist_ok=True)
        self.hf_base_url = hf_base_url.rstrip("/")

    def model_dir(self, model_name: str) -> Path:
        if model_name not in MODEL_CATALOG:
            valid = ", ".join(MODEL_CATALOG.keys())
            raise MediaError(
                f"Unknown Whisper model '{model_name}'.",
                fix_hint=f"Choose one of: {valid}",
            )
        return self.models_dir / model_name

    def is_installed(self, model_name: str) -> bool:
        if model_name not in MODEL_CATALOG:
            return False
        folder = self.model_dir(model_name)
        required = list(MODEL_CATALOG[model_name]["files"])  # type: ignore[arg-type]
        return folder.is_dir() and all((folder / fname).is_file() for fname in required)

    def list_models(self) -> list[LocalModelInfo]:
        """Return installation status and disk usage for all supported Whisper models."""
        items: list[LocalModelInfo] = []
        for name, spec in MODEL_CATALOG.items():
            folder = self.models_dir / name
            installed = self.is_installed(name)
            disk_bytes = 0
            if folder.is_dir():
                disk_bytes = sum(p.stat().st_size for p in folder.rglob("*") if p.is_file())
            items.append(
                LocalModelInfo(
                    name=name,
                    repo=str(spec["repo"]),
                    approx_mb=int(spec["approx_mb"]),  # type: ignore[arg-type]
                    installed=installed,
                    local_dir=str(folder),
                    bytes_on_disk=disk_bytes,
                )
            )
        return items

    def _check_disk_space(self, model_name: str) -> None:
        approx_mb = int(MODEL_CATALOG[model_name]["approx_mb"])  # type: ignore[arg-type]
        needed_bytes = int(approx_mb * 1.25 * 1024 * 1024)
        free_bytes = shutil.disk_usage(self.models_dir).free
        if free_bytes < needed_bytes:
            free_mb = free_bytes // (1024 * 1024)
            raise MediaError(
                f"Insufficient disk space to download model '{model_name}': need ~{approx_mb} MB, have {free_mb} MB free.",
                fix_hint="Free disk space or download a smaller model such as 'tiny' or 'base'.",
            )

    def download(
        self,
        model_name: str,
        notice_cb: Callable[[str], None] | None = None,
        http_client: httpx.Client | None = None,
    ) -> Path:
        """Download a CTranslate2/faster-whisper model with clear pre-download notice and HTTP Range resume."""
        target_dir = self.model_dir(model_name)
        if self.is_installed(model_name):
            return target_dir

        self._check_disk_space(model_name)
        spec = MODEL_CATALOG[model_name]
        repo = str(spec["repo"])
        approx_mb = int(spec["approx_mb"])  # type: ignore[arg-type]
        files: list[str] = list(spec["files"])  # type: ignore[arg-type]

        if notice_cb is not None:
            notice_cb(
                f"Downloading Whisper model '{model_name}' (~{approx_mb} MB) into '{target_dir}'. "
                "Once downloaded, transcription works 100% offline."
            )

        target_dir.mkdir(parents=True, exist_ok=True)
        owns_client = http_client is None
        client = http_client or httpx.Client(follow_redirects=True, timeout=60.0)
        try:
            for filename in files:
                final_path = target_dir / filename
                if final_path.is_file() and final_path.stat().st_size > 0:
                    continue
                part_path = target_dir / f"{filename}.part"
                existing_bytes = part_path.stat().st_size if part_path.is_file() else 0
                headers = {"Range": f"bytes={existing_bytes}-"} if existing_bytes > 0 else {}
                url = f"{self.hf_base_url}/{repo}/resolve/main/{filename}"

                try:
                    with client.stream("GET", url, headers=headers) as resp:
                        if resp.status_code >= 400:
                            raise MediaError(
                                f"HTTP {resp.status_code} while downloading '{filename}' for model '{model_name}'.",
                                fix_hint=f"Verify internet access and run 'daddykaido models download {model_name}'.",
                            )
                        mode = "ab" if (existing_bytes > 0 and resp.status_code == 206) else "wb"
                        with part_path.open(mode) as handle:
                            for chunk in resp.iter_bytes(chunk_size=65536):
                                if chunk:
                                    handle.write(chunk)
                    part_path.replace(final_path)
                except httpx.HTTPError as exc:
                    raise MediaError(
                        f"Offline or network error downloading Whisper model '{model_name}': {exc}",
                        fix_hint=(
                            f"Connect to the internet once and run 'daddykaido models download {model_name}', "
                            "or copy an existing model folder into ~/.daddykaido/models/."
                        ),
                    ) from exc
        finally:
            if owns_client:
                client.close()

        return target_dir

    def delete(self, model_name: str) -> bool:
        """Delete a downloaded Whisper model directory; returns True if files were removed."""
        folder = self.model_dir(model_name)
        if not folder.exists():
            return False
        shutil.rmtree(folder)
        return True
