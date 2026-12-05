"""Integration points for taste/channel into brain/hunt/render."""

from __future__ import annotations

from pathlib import Path

from daddykaido.config import AppConfig, load_config
from daddykaido.taste.channel import ChannelKit, active_channel
from daddykaido.taste.profile import compute_taste_profile, is_frozen


def channel_dna_text(channel: ChannelKit | None, max_chars: int = 800) -> str:
    """Build Channel DNA text for prompt injection (max 800 chars)."""
    if not channel:
        return ""
    parts = [
        f"Channel: {channel.name} ({channel.niche}, lang={channel.language}, audience={channel.audience})",
        f"Style: {channel.style_preset}, captions: {channel.caption_style}, music mood: {channel.music_mood}",
        f"Colors: {', '.join(channel.brand_colors[:3])}",
        f"Title style: {channel.title_style}, hashtags: {', '.join(channel.hashtags[:4])}",
        f"Voice: {channel.audience}",
    ]
    if channel.disclaimers:
        parts.append(f"Disclaimer hint: {channel.disclaimers[:100]}")
    txt = " | ".join(parts)
    return txt[:max_chars]


def hunter_priors(channel: ChannelKit | None, taste_items: list | None = None) -> dict[str, float]:
    """Return source weight adjustments from channel + taste (bounded)."""
    priors: dict[str, float] = {}
    if channel and channel.niche == "history":
        priors["wikimedia"] = 0.12
        priors["nasa"] = 0.08
    if taste_items:
        for it in taste_items:
            if it.key.startswith("rejected_asset:author:"):
                priors[it.key] = -0.10
            if "source:" in it.key and it.weight_adjust:
                # map adjust pct to small prior
                pass
    return priors


def polish_defaults(channel: ChannelKit | None) -> dict[str, str]:
    """Return render polish defaults derived from channel."""
    if not channel:
        return {}
    return {"caption_style": channel.caption_style, "music_mood": channel.music_mood, "style_preset": channel.style_preset}


def should_apply_learning(config: AppConfig | None = None) -> bool:
    cfg = config or load_config()
    return not is_frozen(config=cfg)
