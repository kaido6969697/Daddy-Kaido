"""Single resilient LLM stage caller: prompt -> Baddy -> JSON fix -> Pydantic validate -> 2x repair -> fallback prompt -> StageFailure."""

from __future__ import annotations

import asyncio
import hashlib
import json
from pathlib import Path
from typing import Any, Protocol, TypeVar

from pydantic import BaseModel, ValidationError as PydanticValidationError

from daddykaido.brain.budget import CallBudgetTracker
from daddykaido.brain.jsonfix import extract_json_payload
from daddykaido.brain.models import StageFailure
from daddykaido.brain.prompts import PromptTemplate, render_prompt
from daddykaido.errors import DaddyKaidoError
from daddykaido.llm.adapters import LLMRequest, LLMResponse
from daddykaido.logging_setup import SecretRedactor
from daddykaido.skills.loader import SkillDocument
from daddykaido.storage.cache import ContentCache, sha256_bytes

TModel = TypeVar("TModel", bound=BaseModel)


class AskEngineProtocol(Protocol):
    """Protocol implemented by Phase-1 BaddyEngine and test FakeLLM doubles."""

    async def ask(self, request: LLMRequest) -> LLMResponse:
        """Execute an LLMRequest and return an LLMResponse."""


def _run_coro_sync(coro: Any) -> Any:
    """Run an async coroutine safely whether or not an event loop is already active."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    import concurrent.futures

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(lambda: asyncio.run(coro)).result()


def _compute_stage_cache_key(
    template: PromptTemplate,
    system_msg: str,
    user_msg: str,
    input_hash: str,
    schema_name: str,
) -> str:
    payload = {
        "prompt_name": template.name,
        "prompt_version": template.version,
        "schema": schema_name,
        "input_hash": input_hash,
        "rendered_sha256": sha256_bytes(f"{system_msg}\n---\n{user_msg}".encode("utf-8")),
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()


def _save_debug_artifact(
    debug_dir: Path | None,
    redactor: SecretRedactor,
    stage: str,
    label: str,
    messages: list[dict[str, Any]],
    raw_output: str,
    provider: str = "",
    error: str = "",
) -> None:
    if debug_dir is None:
        return
    debug_dir.mkdir(parents=True, exist_ok=True)
    existing = len(list(debug_dir.glob(f"{stage}_*.json")))
    out_file = debug_dir / f"{stage}_{existing + 1:02d}_{label}.json"
    safe_record = redactor.scrub_value(
        {
            "stage": stage,
            "label": label,
            "provider": provider,
            "messages": messages,
            "raw_output": raw_output,
            "error": error,
        }
    )
    out_file.write_text(json.dumps(safe_record, indent=2, ensure_ascii=False), encoding="utf-8")


def _parse_and_validate(raw_text: str, output_model: type[TModel]) -> TModel:
    parsed = extract_json_payload(raw_text)
    return output_model.model_validate(parsed)


class BrainLLMCaller:
    """Unified stage execution wrapper routing all JSON requests through Baddy with caching, repair, and secret scrubbing."""

    def __init__(
        self,
        baddy: AskEngineProtocol | None,
        cache: ContentCache | None = None,
        budget: CallBudgetTracker | None = None,
        debug_dir: Path | None = None,
        redactor: SecretRedactor | None = None,
        skills: list[SkillDocument] | None = None,
        offline: bool = False,
    ) -> None:
        self.baddy = baddy
        self.cache = cache
        self.budget = budget or CallBudgetTracker()
        self.debug_dir = debug_dir
        self.redactor = redactor or SecretRedactor()
        self.skills = skills
        self.offline = offline
        self.used_providers: list[str] = []

    def _invoke_once(
        self,
        stage: str,
        label: str,
        messages: list[dict[str, Any]],
        temperature: float,
        max_tokens: int,
    ) -> LLMResponse:
        if self.offline or self.baddy is None:
            raise DaddyKaidoError("Offline mode active or no Baddy engine configured.")
        if not self.budget.can_spend(1):
            raise DaddyKaidoError(f"LLM call budget exhausted (max_calls={self.budget.max_calls}).")

        req = LLMRequest(
            messages=messages,
            task=f"brain.{stage}",
            require=["json"],
            temperature=temperature,
            max_tokens=max_tokens,
        )
        sent_chars = sum(len(str(m.get("content", ""))) for m in messages)
        try:
            resp: LLMResponse = _run_coro_sync(self.baddy.ask(req))
        except Exception as exc:
            self.budget.record_call(sent_chars, 0)
            _save_debug_artifact(self.debug_dir, self.redactor, stage, f"{label}_transport_err", messages, "", error=str(exc))
            raise

        self.budget.record_call(sent_chars, len(resp.text))
        if resp.provider and resp.provider not in self.used_providers:
            self.used_providers.append(resp.provider)
        return resp

    def call_stage(
        self,
        stage: str,
        template: PromptTemplate,
        variables: dict[str, Any],
        output_model: type[TModel],
        fallback_template: PromptTemplate | None = None,
        input_hash: str = "",
        niche: str = "all",
        temperature: float = 0.25,
        max_tokens: int = 1800,
        max_repairs: int = 2,
    ) -> TModel | StageFailure:
        """Render prompt, check SQLite cache, call Baddy, validate, repair up to 2x, try simpler prompt, or return StageFailure."""
        sys_msg, usr_msg = render_prompt(template, variables, niche=niche, skills=self.skills)
        eff_hash = input_hash or sha256_bytes(json.dumps(variables, sort_keys=True, default=str).encode("utf-8"))
        cache_key = _compute_stage_cache_key(template, sys_msg, usr_msg, eff_hash, output_model.__name__)

        if self.cache is not None:
            cached = self.cache.get_json(cache_key, namespace="brain_llm")
            if cached is not None:
                try:
                    validated_cached = output_model.model_validate(cached)
                    self.budget.record_cache_hit()
                    return validated_cached
                except PydanticValidationError:
                    pass

        if self.offline or self.baddy is None:
            return StageFailure(stage=stage, reason="Offline mode (--offline) or no LLM configured.", attempts=0)
        if not self.budget.can_spend(1):
            return StageFailure(stage=stage, reason=f"Call budget exhausted ({self.budget.max_calls}).", attempts=0)

        attempts = 0
        last_error = ""
        last_raw = ""
        base_messages: list[dict[str, Any]] = [
            {"role": "system", "content": sys_msg},
            {"role": "user", "content": usr_msg},
        ]

        # Primary prompt + up to `max_repairs` exact validation-error repair turns
        current_messages = list(base_messages)
        for turn in range(max_repairs + 1):
            if not self.budget.can_spend(1):
                break
            label = "primary" if turn == 0 else f"repair_{turn}"
            attempts += 1
            try:
                resp = self._invoke_once(stage, label, current_messages, temperature=temperature, max_tokens=max_tokens)
                last_raw = resp.text
            except Exception as exc:
                last_error = str(exc)
                break

            try:
                model_obj = _parse_and_validate(last_raw, output_model)
                _save_debug_artifact(self.debug_dir, self.redactor, stage, f"{label}_ok", current_messages, last_raw, provider=resp.provider)
                if self.cache is not None:
                    self.cache.put_json(cache_key, model_obj.model_dump(mode="json"), namespace="brain_llm")
                return model_obj
            except (DaddyKaidoError, PydanticValidationError) as val_exc:
                last_error = str(val_exc)
                _save_debug_artifact(
                    self.debug_dir, self.redactor, stage, f"{label}_invalid", current_messages, last_raw, provider=resp.provider, error=last_error
                )
                if turn < max_repairs:
                    repair_prompt = (
                        "Your previous output failed JSON/schema validation with this exact error:\n"
                        f"{last_error[:900]}\n\n"
                        f"Fix the JSON so it strictly conforms to {output_model.__name__}. "
                        "Output ONLY the corrected JSON object with double quotes and no markdown commentary."
                    )
                    current_messages = [
                        *base_messages,
                        {"role": "assistant", "content": last_raw[:1600]},
                        {"role": "user", "content": repair_prompt},
                    ]

        # Simpler fallback prompt attempt when primary + repairs failed
        used_fb_prompt = False
        if fallback_template is not None and self.budget.can_spend(1):
            used_fb_prompt = True
            fb_sys, fb_usr = render_prompt(fallback_template, variables, niche=niche, skills=self.skills)
            fb_msgs = [{"role": "system", "content": fb_sys}, {"role": "user", "content": fb_usr}]
            attempts += 1
            try:
                fb_resp = self._invoke_once(stage, "fallback_prompt", fb_msgs, temperature=0.2, max_tokens=max_tokens)
                last_raw = fb_resp.text
                model_obj = _parse_and_validate(last_raw, output_model)
                _save_debug_artifact(self.debug_dir, self.redactor, stage, "fallback_prompt_ok", fb_msgs, last_raw, provider=fb_resp.provider)
                if self.cache is not None:
                    self.cache.put_json(cache_key, model_obj.model_dump(mode="json"), namespace="brain_llm")
                return model_obj
            except Exception as fb_exc:
                last_error = str(fb_exc)
                _save_debug_artifact(self.debug_dir, self.redactor, stage, "fallback_prompt_err", fb_msgs, last_raw, error=last_error)

        return StageFailure(
            stage=stage,
            reason=last_error or "Stage LLM validation failed.",
            attempts=attempts,
            used_fallback_prompt=used_fb_prompt,
            raw_excerpt=self.redactor.scrub_text(last_raw[:300]),
        )
