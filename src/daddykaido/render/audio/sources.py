"""Free, license-verified audio sources (`procedural`, `local_pack`, `openverse_audio`, and opt-in non-commercial `freesound`)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from daddykaido.config import AppConfig
from daddykaido.errors import LicenseError, SourceError
from daddykaido.hunt.license import normalize_license
from daddykaido.hunt.models import License
from daddykaido.hunt.policy import LicensePolicy
from daddykaido.render.audio.procedural import synthesize_mood_bed_wav, synthesize_sfx_wav


@dataclass
class ResolvedAudioAsset:
    """Resolved music or SFX audio file with full license & attribution metadata for `credits.py`."""

    id: str
    path: Path
    kind: str  # "music" | "sfx"
    source_name: str
    source_url: str
    author: str
    license: License
    duration: float = 0.0


def _read_local_sidecar(audio_path: Path) -> dict[str, Any] | None:
    for ext in (".license.json", ".json"):
        sc = audio_path.with_suffix(audio_path.suffix + ext)
        if sc.is_file():
            try:
                data = json.loads(sc.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    return data
            except (OSError, ValueError):
                pass
        sc_alt = audio_path.with_suffix(ext)
        if sc_alt.is_file():
            try:
                data = json.loads(sc_alt.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    return data
            except (OSError, ValueError):
                pass
    return None


def resolve_local_pack_audio(
    query: str,
    kind: str,
    local_dir: Path,
    *,
    allow_own_unlicensed: bool = False,
    policy_preset: str = "strict",
) -> ResolvedAudioAsset | None:
    """Search user `local_audio_dir`, strictly enforcing sidecar license checks (refusing unlabeled unless `allow_own_unlicensed=True`)."""
    root = local_dir.expanduser().resolve()
    if not root.is_dir():
        return None
    q_toks = [t for t in query.lower().replace("_", " ").split() if t]
    candidates: list[Path] = []
    for ext in ("*.wav", "*.mp3", "*.flac", "*.ogg", "*.m4a"):
        candidates.extend(sorted(root.rglob(ext)))
    if not candidates:
        return None

    matched = [
        p for p in candidates if any(tok in p.stem.lower() or tok in str(p.parent).lower() for tok in q_toks)
    ] or candidates

    for audio_p in matched:
        sidecar = _read_local_sidecar(audio_p)
        if sidecar is None:
            if not allow_own_unlicensed:
                raise LicenseError(
                    f"Local audio file '{audio_p.name}' has no '.license.json' sidecar.",
                    fix_hint=(
                        "Add a '<filename>.license.json' sidecar with {\"license\": \"cc0\"|\"own\", \"author\": \"...\"} "
                        "or set render.allow_own_unlicensed_local_audio: true ONLY for original audio you own."
                    ),
                )
            lic = License(id="own", name="User Owned Original Audio", commercial_ok=True, attribution_required=False)
            return ResolvedAudioAsset(
                id=f"aud_local_{audio_p.stem[:12]}",
                path=audio_p,
                kind=kind,
                source_name="local_pack",
                source_url="",
                author="Project Owner",
                license=lic,
            )

        raw_lic = str(sidecar.get("license") or "").strip().lower()
        author = str(sidecar.get("author") or "").strip()
        src_url = str(sidecar.get("source_url") or "").strip()
        if raw_lic == "own":
            lic = License(id="own", name="User Owned Original Audio", commercial_ok=True, attribution_required=False)
        else:
            lic = normalize_license(raw_lic, str(sidecar.get("license_url") or ""))
            dec = LicensePolicy(preset=policy_preset).evaluate_license(lic, author=author)  # type: ignore[arg-type]
            if not dec.allowed:
                raise LicenseError(f"Local audio '{audio_p.name}' rejected by license policy: {dec.reason}")

        return ResolvedAudioAsset(
            id=f"aud_local_{audio_p.stem[:12]}",
            path=audio_p,
            kind=kind,
            source_name="local_pack",
            source_url=src_url,
            author=author or "Local Pack",
            license=lic,
        )
    return None


def search_openverse_audio(
    query: str,
    *,
    client: httpx.Client | None = None,
    policy_preset: str = "strict",
) -> list[dict[str, Any]]:
    """Query Openverse Audio API (`api.openverse.org/v1/audio/`) filtering strictly to CC0 / CC-BY."""
    own = client is None
    http = client or httpx.Client(timeout=15.0, follow_redirects=True)
    try:
        resp = http.get(
            "https://api.openverse.org/v1/audio/",
            params={"q": query, "license_type": "commercial", "license": "cc0,pdm,by"},
        )
        resp.raise_for_status()
        payload = resp.json()
        out: list[dict[str, Any]] = []
        for item in payload.get("results") or []:
            raw_lic = str(item.get("license") or "").lower()
            ver = str(item.get("license_version") or "4.0")
            lic_key = f"cc-{raw_lic}-{ver}" if raw_lic == "by" else raw_lic
            lic = normalize_license(lic_key, str(item.get("license_url") or ""))
            creator = str(item.get("creator") or "").strip()
            dec = LicensePolicy(preset=policy_preset).evaluate_license(lic, author=creator)  # type: ignore[arg-type]
            if dec.allowed and item.get("url"):
                out.append(
                    {
                        "id": str(item.get("id") or ""),
                        "title": str(item.get("title") or ""),
                        "audio_url": str(item["url"]),
                        "source_url": str(item.get("foreign_landing_url") or item["url"]),
                        "author": creator,
                        "license": lic,
                    }
                )
        return out
    finally:
        if own:
            http.close()


def guard_freesound_usage(config: AppConfig, api_key: str | None = None) -> None:
    """Enforce Freesound legal guardrails: DISABLED by default, and BLOCKED when `config.monetized=True`."""
    if not config.render.enable_freesound:
        raise SourceError(
            "Audio source 'freesound' is disabled by default.",
            fix_hint="Use 'procedural', 'local_pack', or 'openverse_audio', or explicitly enable render.enable_freesound for non-commercial projects.",
        )
    if config.monetized:
        raise LicenseError(
            "Audio source 'freesound' is blocked because 'monetized: true' is active (Freesound API ToS restricts commercial API use without separate agreement).",
            fix_hint="Keep 'freesound' off for monetized YouTube/Shorts channels, or set 'monetized: false' for strictly non-commercial personal projects.",
        )
    if not (api_key or "").strip():
        raise SourceError(
            "Freesound API key missing.",
            fix_hint="Store a Freesound API key via 'daddykaido sources add-key freesound' (non-commercial projects only).",
        )


def resolve_procedural_music(mood: str, out_dir: Path, duration: float = 12.0, seed: int = 108) -> ResolvedAudioAsset:
    """Always-available offline CC0/own procedural music bed."""
    safe_m = "".join(c if c.isalnum() else "_" for c in (mood or "documentary").lower())
    wav_p = out_dir / f"proc_music_{safe_m}.wav"
    if not wav_p.is_file():
        synthesize_mood_bed_wav(mood, wav_p, duration=duration, seed=seed)
    lic = License(id="cc0", name="DaddyKaido Procedural Synthesizer (CC0)", commercial_ok=True, attribution_required=False)
    return ResolvedAudioAsset(
        id=f"aud_proc_music_{safe_m}",
        path=wav_p,
        kind="music",
        source_name="procedural",
        source_url="",
        author="DaddyKaido Synth",
        license=lic,
        duration=duration,
    )


def resolve_procedural_sfx(cue: str, out_dir: Path, seed: int = 42) -> ResolvedAudioAsset:
    """Always-available offline CC0/own procedural SFX."""
    safe_c = "".join(c if c.isalnum() else "_" for c in (cue or "whoosh").lower())
    wav_p = out_dir / f"proc_sfx_{safe_c}_{seed}.wav"
    if not wav_p.is_file():
        synthesize_sfx_wav(cue, wav_p, seed=seed)
    lic = License(id="cc0", name="DaddyKaido Procedural Synthesizer (CC0)", commercial_ok=True, attribution_required=False)
    return ResolvedAudioAsset(
        id=f"aud_proc_sfx_{safe_c}",
        path=wav_p,
        kind="sfx",
        source_name="procedural",
        source_url="",
        author="DaddyKaido Synth",
        license=lic,
    )
