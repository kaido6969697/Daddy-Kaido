"""Polite concurrent media downloader with HTTP Range resume, SHA-256 verification, ffprobe stream check, 540p proxy & thumbnail."""

from __future__ import annotations

import asyncio
import hashlib
import os
import shutil
from pathlib import Path
from urllib.parse import unquote, urlparse

import httpx
from pydantic import BaseModel

from daddykaido.errors import HuntError, MediaError
from daddykaido.hunt.models import Candidate
from daddykaido.hunt.rank.phash import compute_dhash_file
from daddykaido.media.ffmpeg import run_ffmpeg
from daddykaido.media.probe import MediaProbeResult, probe_media


class DownloadedAssetInfo(BaseModel):
    """Verified local file paths, SHA-256 checksum, ffprobe metrics, and perceptual dHash of a downloaded asset."""

    local_path: str
    proxy_path: str
    thumbnail_path: str
    sha256: str
    size_bytes: int
    width: int
    height: int
    duration: float
    fps: float
    phash: str = ""


def compute_file_sha256(path: Path) -> str:
    """Stream-compute SHA-256 hex digest of a local file."""
    h = hashlib.sha256()
    with path.open("rb") as fp:
        while True:
            chunk = fp.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _infer_extension(url: str, kind: str) -> str:
    parsed = urlparse(url)
    ext = Path(unquote(parsed.path)).suffix.lower()
    if ext in (".mp4", ".mov", ".webm", ".jpg", ".jpeg", ".png", ".webp"):
        return ext
    return ".mp4" if kind == "video" else ".jpg"


def _verify_probed_media(probe: MediaProbeResult, candidate: Candidate) -> None:
    """Validate stream presence and ensure dimensions/duration are within safe tolerance of source metadata."""
    if not probe.has_video or probe.width <= 0 or probe.height <= 0:
        raise MediaError(
            f"Downloaded media '{probe.path}' has no valid visual stream.",
            fix_hint="Discard corrupted download and try backup candidate.",
        )
    if candidate.kind == "video":
        if probe.duration <= 0.05:
            raise MediaError(f"Downloaded video '{probe.path}' has zero/invalid duration ({probe.duration}s).")
        if candidate.duration > 0.5:
            # Allow generous tolerance for rounded integer API durations (e.g. Pexels/Pixabay report integer seconds)
            diff = abs(probe.duration - candidate.duration)
            if diff > max(3.0, candidate.duration * 0.45):
                raise MediaError(
                    f"Downloaded video duration ({probe.duration:.2f}s) deviates excessively from metadata ({candidate.duration:.2f}s)."
                )


def _generate_thumbnail_and_proxy(
    source_file: Path,
    kind: str,
    proxies_dir: Path,
    thumbs_dir: Path,
    stem: str,
) -> tuple[Path, Path]:
    """Generate a single-frame `.jpg` thumbnail and (for video > 540p) a fast 540p editing proxy."""
    thumbs_dir.mkdir(parents=True, exist_ok=True)
    proxies_dir.mkdir(parents=True, exist_ok=True)

    thumb_path = thumbs_dir / f"{stem}_thumb.jpg"
    if not thumb_path.is_file():
        run_ffmpeg(
            [
                "-y", "-i", str(source_file), "-frames:v", "1",
                "-vf", "scale='min(480,iw)':-2", "-q:v", "4", str(thumb_path),
            ]
        )

    if kind != "video":
        return source_file, thumb_path

    proxy_path = proxies_dir / f"{stem}_540p.mp4"
    if not proxy_path.is_file():
        # Scale shortest side / height cleanly to <=540 (even dimension) using ultrafast H.264
        run_ffmpeg(
            [
                "-y", "-i", str(source_file),
                "-vf", "scale='if(gt(iw,ih),-2,min(540,iw))':'if(gt(iw,ih),min(540,ih),-2)',format=yuv420p",
                "-c:v", "libx264", "-preset", "ultrafast", "-crf", "28", "-an", str(proxy_path),
            ]
        )
    return proxy_path, thumb_path


class AssetDownloader:
    """Polite bounded-concurrency downloader supporting HTTP Range resume, checksums, ffprobe validation & proxies."""

    def __init__(
        self,
        assets_dir: Path,
        client: httpx.AsyncClient,
        max_concurrent: int = 3,
        max_size_mb: float = 180.0,
        timeout_seconds: float = 90.0,
        max_retries: int = 2,
    ) -> None:
        self.assets_dir = Path(assets_dir).expanduser().resolve()
        self.originals_dir = self.assets_dir / "originals"
        self.proxies_dir = self.assets_dir / "proxies"
        self.thumbs_dir = self.assets_dir / "thumbnails"
        self.originals_dir.mkdir(parents=True, exist_ok=True)
        self.client = client
        self._sem = asyncio.Semaphore(max(1, max_concurrent))
        self.max_bytes = int(max_size_mb * 1024 * 1024)
        self.timeout_seconds = timeout_seconds
        self.max_retries = max(0, max_retries)
        self.downloads_completed = 0

    async def download_and_verify(
        self,
        candidate: Candidate,
        rendition_url: str,
        expected_sha256: str = "",
    ) -> DownloadedAssetInfo:
        """Download `rendition_url` to local disk (never hotlink!), verify checksum + ffprobe, and build proxy + thumb."""
        if not rendition_url.strip():
            raise HuntError(f"Candidate '{candidate.source}:{candidate.source_id}' has no downloadable rendition URL.")

        safe_id = "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in f"{candidate.source}_{candidate.source_id}")
        ext = _infer_extension(rendition_url, candidate.kind)
        final_path = self.originals_dir / f"{safe_id}{ext}"
        part_path = self.originals_dir / f"{safe_id}{ext}.part"

        async with self._sem:
            if not final_path.is_file():
                await self._transfer_to_final(rendition_url, part_path, final_path)
                self.downloads_completed += 1

            try:
                actual_sha = compute_file_sha256(final_path)
                if expected_sha256 and actual_sha.lower() != expected_sha256.strip().lower():
                    raise HuntError(
                        f"SHA-256 checksum mismatch for '{final_path.name}' (expected {expected_sha256[:12]}..., got {actual_sha[:12]}...)."
                    )
                probed = probe_media(final_path, timeout_seconds=30.0)
                _verify_probed_media(probed, candidate)
            except Exception:
                final_path.unlink(missing_ok=True)
                part_path.unlink(missing_ok=True)
                raise

            proxy_path, thumb_path = _generate_thumbnail_and_proxy(
                final_path, candidate.kind, self.proxies_dir, self.thumbs_dir, safe_id
            )
            phash_val = candidate.phash
            if not phash_val and thumb_path.is_file():
                try:
                    phash_val = compute_dhash_file(thumb_path)
                except Exception:
                    phash_val = ""

            return DownloadedAssetInfo(
                local_path=str(final_path),
                proxy_path=str(proxy_path),
                thumbnail_path=str(thumb_path),
                sha256=actual_sha,
                size_bytes=final_path.stat().st_size,
                width=probed.width,
                height=probed.height,
                duration=probed.duration,
                fps=probed.fps,
                phash=phash_val,
            )

    async def _transfer_to_final(self, url: str, part_path: Path, final_path: Path) -> None:
        parsed = urlparse(url)
        if parsed.scheme == "file":
            src = Path(unquote(parsed.path))
            if not src.is_file():
                raise HuntError(f"Local source file missing: '{src}'.")
            if src.stat().st_size > self.max_bytes:
                raise HuntError(f"File '{src.name}' exceeds size cap ({self.max_bytes} bytes).")
            shutil.copyfile(src, part_path)
            os.replace(part_path, final_path)
            return

        last_exc: Exception | None = None
        for attempt in range(self.max_retries + 1):
            existing_bytes = part_path.stat().st_size if part_path.is_file() else 0
            headers = {"Range": f"bytes={existing_bytes}-"} if existing_bytes > 0 else {}
            try:
                async with self.client.stream("GET", url, headers=headers, timeout=self.timeout_seconds) as resp:
                    if resp.status_code == 416:
                        # Range already satisfied completely
                        os.replace(part_path, final_path)
                        return
                    if resp.status_code not in (200, 206):
                        raise HuntError(f"Download HTTP {resp.status_code} from '{url}'.")

                    # If server ignored Range and sent 200 OK from byte 0, overwrite cleanly instead of appending duplicate prefix!
                    mode = "ab" if (resp.status_code == 206 and existing_bytes > 0) else "wb"
                    total_written = existing_bytes if mode == "ab" else 0
                    with part_path.open(mode) as fp:
                        async for chunk in resp.aiter_bytes(chunk_size=65536):
                            total_written += len(chunk)
                            if total_written > self.max_bytes:
                                fp.close()
                                part_path.unlink(missing_ok=True)
                                raise HuntError(f"Download exceeded max file size limit ({self.max_bytes} bytes).")
                            fp.write(chunk)
                os.replace(part_path, final_path)
                return
            except HuntError:
                raise
            except Exception as exc:
                last_exc = exc
                if attempt < self.max_retries:
                    await asyncio.sleep(0.35 * (2**attempt))
                    continue
                raise HuntError(f"Download failed after {self.max_retries + 1} attempts: {exc}") from exc

        raise HuntError(f"Download failed: {last_exc}")
