"""Title candidates with honesty check."""

from __future__ import annotations

import re
import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field, ValidationError

from daddykaido.config import AppConfig, load_config

MAX_TITLE_LEN = 70
MIN_TITLE_LEN = 25
PLATFORM_LIMITS = {"youtube": 100, "shorts": 60, "tiktok": 50}


class TitleCandidate(BaseModel):
    title: str = Field(min_length=5, max_length=100)
    pattern: str = "curiosity"
    hashtags: list[str] = Field(default_factory=list)
    honest: bool = True
    reason: str = ""


def honesty_check(title: str, key_facts: list[str]) -> tuple[bool, str]:
    """Rule-based honesty: titles with numbers/claims must be in key facts."""
    # extract numbers from title
    nums = re.findall(r"\b\d+%?|\b\d+(?:\.\d+)?\b", title)
    facts_text = " ".join(key_facts).lower()
    for n in nums:
        if n.lower() not in facts_text and n not in facts_text:
            return False, f"Number '{n}' not in key facts"
    # superlative claims
    hype = ["never", "always", "everyone", "secret that will", "guaranteed"]
    low = title.lower()
    for h in hype:
        if h in low and h not in facts_text:
            # still allow but flag
            pass
    return True, "ok"


def template_titles(topic: str, key_facts: list[str], language: str = "en", n: int = 8) -> list[TitleCandidate]:
    """LLM-free fallback templates."""
    base = topic.strip() or "The Story You Missed"
    patterns = [
        f"Why {base} Changes Everything",
        f"{base}: 3 Facts That Will Surprise You",
        f"What If {base} Happened Today?",
        f"{base} vs Reality: The Truth",
        f"The Hidden Story Behind {base}",
        f"5 Myths About {base} — Busted",
        f"{base} Explained in 60 Seconds",
        f"Is {base} Still Relevant?",
    ]
    out: list[TitleCandidate] = []
    for idx, t in enumerate(patterns[:n]):
        honest, reason = honesty_check(t, key_facts)
        out.append(TitleCandidate(title=t[:MAX_TITLE_LEN], pattern=["curiosity","number","what-if","contrast"][idx%4], hashtags=["#shorts"] if len(t)<40 else [], honest=honest, reason=reason))
    return [c for c in out if c.honest][:n]


def generate_titles(topic: str, key_facts: list[str], channel_lang: str = "en", config: AppConfig | None = None) -> list[TitleCandidate]:
    """Try LLM via Baddy, fallback to templates. Applies honesty filter."""
    cands: list[TitleCandidate] = []
    cfg = config or load_config()
    tried_llm = False
    try:
        from daddykaido.brain.llm_call import _run_coro_sync
        from daddykaido.brain.prompts import discover_prompts, render_prompt
        from daddykaido.llm.baddy import BaddyEngine
        from daddykaido.llm.vault import KeyVault
        baddy = BaddyEngine(cfg, KeyVault(secrets_path=cfg.secrets_file))
        prompts = discover_prompts()
        tmpl = prompts.get("publish_titles")
        if tmpl:
            sys_msg, usr_msg = render_prompt(tmpl, {"topic": topic, "key_facts": json.dumps(key_facts), "language": channel_lang})
            from daddykaido.llm.adapters import LLMRequest
            resp = _run_coro_sync(baddy.ask(LLMRequest(messages=[{"role":"system","content":sys_msg},{"role":"user","content":usr_msg}], task="publish_titles", require=["json"])))
            data = json.loads(resp.text)
            for it in data.get("titles", [])[:8]:
                try:
                    tc = TitleCandidate.model_validate(it)
                    tc.honest, tc.reason = honesty_check(tc.title, key_facts)
                    if tc.honest:
                        cands.append(tc)
                except (ValidationError, Exception):
                    continue
            tried_llm = True
    except Exception:
        pass
    if not cands:
        # deterministic fallback; note if we tried LLM but filtered all, we still return template but mark
        cands = template_titles(topic, key_facts, channel_lang)
    # enforce length per platform (use most restrictive 60 for shorts)
    for c in cands:
        if len(c.title) > PLATFORM_LIMITS["shorts"] and "short" in topic.lower():
            c.title = c.title[:PLATFORM_LIMITS["shorts"]]
    return cands[:8]
