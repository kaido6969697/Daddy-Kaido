"""'Baddy' — Instant multi-provider LLM failover, hedging, vision capability routing, and never-stop engine."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import time
from dataclasses import dataclass
from typing import Any, Callable

from daddykaido.config import AppConfig
from daddykaido.errors import AllProvidersFailed, LLMError, NoVisionProviderError
from daddykaido.llm.adapters import LLMRequest, LLMResponse, ProviderCallFailure
from daddykaido.llm.client import AsyncLLMClient
from daddykaido.llm.health import ClassifiedFailure, ErrorCategory, HealthTracker, validate_response_content
from daddykaido.llm.registry import ProviderRegistry, ProviderSpec
from daddykaido.llm.vault import KeyVault
from daddykaido.plugins.events import EventBus


@dataclass(frozen=True)
class _Candidate:
    spec: ProviderSpec
    api_key: str
    model: str
    extra: dict[str, str]
    calibration_score: float = 0.0

    @property
    def key_fingerprint(self) -> str:
        return hashlib.sha256((self.api_key or "__local__").encode("utf-8")).hexdigest()[:12]


class BaddyEngine:
    """Autonomous multi-provider router ('Yes 🫦 Daddy') with <50ms switchover, vision filtering, and hedging."""

    def __init__(
        self, config: AppConfig, registry: ProviderRegistry, vault: KeyVault,
        client: AsyncLLMClient | None = None, health: HealthTracker | None = None,
        event_bus: EventBus | None = None, logger: logging.Logger | None = None,
        calibration_scores: dict[tuple[str, str], float] | None = None,
    ) -> None:
        self.config, self.registry, self.vault = config, registry, vault
        self.client = client or AsyncLLMClient()
        self.health = health or HealthTracker()
        self.event_bus = event_bus or EventBus()
        self.logger = logger or logging.getLogger("daddykaido.baddy")
        self.last_switch_latency_ms: float | None = None
        self.calibration_scores: dict[tuple[str, str], float] = dict(calibration_scores or {})
        self._discovered_models: dict[str, list[str]] = {}

    def _ordered_specs(self) -> list[ProviderSpec]:
        all_specs = {p.id: p for p in self.registry.list_all()}
        disabled = set(self.config.disabled_providers)
        ordered: list[ProviderSpec] = []
        seen: set[str] = set()
        for pid in list(self.config.baddy.priority_order) + list(all_specs.keys()):
            if pid in all_specs and pid not in disabled and pid not in seen:
                ordered.append(all_specs[pid])
                seen.add(pid)
        if self.config.baddy.mode == "fastest":
            ordered.sort(key=lambda s: self.health.stats_for(s.id).average_latency_ms or 999999.0)
        return ordered

    async def _discover_local_models_if_needed(self, spec: ProviderSpec, api_key: str, extra: dict[str, str]) -> list[str]:
        if spec.id in self._discovered_models:
            return self._discovered_models[spec.id]
        try:
            found = await self.client.discover_models(spec, api_key=api_key, extra_fields=extra)
            self._discovered_models[spec.id] = found
            return found
        except Exception:
            self._discovered_models[spec.id] = []
            return []

    async def _collect_candidates(self, request: LLMRequest) -> tuple[list[_Candidate], list[dict[str, Any]], float | None]:
        """Build ordered list of runnable candidates respecting `require`, `privacy_mode`, `only_local`, and `qa_vision`."""
        now = time.time()
        needs_vision = "vision" in request.require or bool(request.images)
        img_count = len(request.images)
        excluded = set(request.exclude_providers)
        candidates: list[_Candidate] = []
        skipped: list[dict[str, Any]] = []
        earliest_cooldown: float | None = None

        for spec in self._ordered_specs():
            if not spec.base_url.strip() or spec.id in excluded:
                continue
            # PRIVACY RULE: frames leave the device on cloud vision calls -> privacy_mode or only_local enforces local-only!
            if (request.only_local or (needs_vision and self.config.baddy.privacy_mode)) and not spec.local:
                skipped.append({"provider": spec.id, "reason": "Blocked by privacy_mode/local-only vision policy."})
                continue
            if self.config.baddy.privacy_mode and spec.trains_on_data in ("true", "unknown"):
                skipped.append({"provider": spec.id, "reason": f"Skipped by privacy_mode (trains_on_data={spec.trains_on_data})."})
                continue

            keys = self.vault.get_keys(spec.id, key_env_var=spec.key_env_var) or (["local-no-key"] if spec.local else [])
            if not keys:
                continue

            extra = self.vault.get_extra(spec.id)
            models = list(spec.models_hint) if spec.models_hint else ["gpt-4o-mini"]
            if needs_vision and spec.local:
                disc = await self._discover_local_models_if_needed(spec, keys[0], extra)
                for dm in disc:
                    if dm not in models:
                        models.insert(0, dm)
                if not disc and not request.model:
                    skipped.append({"provider": spec.id, "reason": "Local server unreachable or returned 0 vision models."})
                    continue
            if request.model:
                models = [request.model] + [m for m in models if m != request.model]

            filtered_models: list[str] = []
            for mdl in models:
                mcaps = spec.capabilities_for_model(mdl)
                if needs_vision and (not mcaps.vision or (img_count > 0 and mcaps.max_images < img_count)):
                    continue
                filtered_models.append(mdl)
            if not filtered_models:
                if needs_vision:
                    skipped.append({"provider": spec.id, "reason": f"No vision model supporting >= {max(1, img_count)} image(s)."})
                continue

            for key in keys:
                fp = hashlib.sha256(key.encode("utf-8")).hexdigest()[:12]
                st = self.health.stats_for(spec.id)
                if st.auth_disabled_key_fingerprint == fp:
                    skipped.append({"provider": spec.id, "reason": "Auth disabled (401/403)."})
                    continue
                if now < st.cooldown_until:
                    earliest_cooldown = st.cooldown_until if earliest_cooldown is None else min(earliest_cooldown, st.cooldown_until)
                    skipped.append({"provider": spec.id, "reason": f"Cooling down ({st.cooldown_until - now:.2f}s)."})
                    continue
                for mdl in filtered_models:
                    cal = self.calibration_scores.get((spec.id, mdl), self.calibration_scores.get((spec.id, "*"), 0.0))
                    candidates.append(_Candidate(spec=spec, api_key=key, model=mdl, extra=extra, calibration_score=cal))

        if request.task == "qa_vision" and any(c.calibration_score > 0.0 for c in candidates):
            candidates.sort(key=lambda c: -c.calibration_score)

        if len(candidates) > 1:
            healthy = [c for c in candidates if not self.health.should_proactively_skip(c.spec.id)]
            low = [c for c in candidates if self.health.should_proactively_skip(c.spec.id)]
            if healthy and low:
                candidates = healthy + low

        return candidates, skipped, earliest_cooldown

    async def _run_single_off_mode(self, request: LLMRequest) -> LLMResponse:
        needs_vision = "vision" in request.require or bool(request.images)
        spec = self.registry.require(self.config.default_provider)
        if (request.only_local or (needs_vision and self.config.baddy.privacy_mode)) and not spec.local:
            raise NoVisionProviderError("Default provider is cloud-hosted while privacy_mode/local vision is active.")
        keys = self.vault.get_keys(spec.id, key_env_var=spec.key_env_var) or (["local-no-key"] if spec.local else [])
        if not keys:
            raise NoVisionProviderError("No vision provider configured.") if needs_vision else LLMError(
                f"Baddy is OFF and default provider '{spec.id}' has no API key configured."
            )
        chosen_model = request.model or self.config.default_model or (spec.models_hint[0] if spec.models_hint else "gpt-4o-mini")
        if needs_vision and not spec.capabilities_for_model(chosen_model).vision:
            raise NoVisionProviderError(f"Model '{chosen_model}' on '{spec.id}' does not advertise vision capability.")
        try:
            resp = await self.client.complete_once(spec, api_key=keys[0], request=request, model=chosen_model, extra_fields=self.vault.get_extra(spec.id))
            self.health.record_success(spec.id, resp.latency_ms, resp.headers)
            return resp
        except ProviderCallFailure as exc:
            self.health.record_failure(spec.id, exc.failure)
            raise LLMError(exc.failure.message, fix_hint=exc.failure.fix_hint) from exc

    async def _attempt_candidate(
        self, cand: _Candidate, request: LLMRequest, on_token: Callable[[str], None] | None = None
    ) -> LLMResponse:
        t0 = time.perf_counter()
        if not request.stream:
            resp = await self.client.complete_once(cand.spec, api_key=cand.api_key, request=request, model=cand.model, extra_fields=cand.extra)
            self.health.record_success(cand.spec.id, resp.latency_ms, resp.headers)
            return resp

        chunks: list[str] = []
        last_headers: dict[str, str] = {}
        async for delta, hdrs in self.client.stream_once(cand.spec, api_key=cand.api_key, request=request, model=cand.model, extra_fields=cand.extra):
            chunks.append(delta)
            last_headers = hdrs
            if on_token is not None:
                on_token(delta)
        full_text = "".join(chunks)
        issue = validate_response_content(full_text, require_json=("json" in request.require))
        if issue is not None:
            raise ProviderCallFailure(issue, last_headers)
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        self.health.record_success(cand.spec.id, elapsed_ms, last_headers)
        return LLMResponse(text=full_text, provider=cand.spec.id, model=cand.model, latency_ms=elapsed_ms, headers=last_headers)

    def _record_and_emit_failure(self, cand: _Candidate, failure: ClassifiedFailure, errors: list[dict[str, Any]]) -> None:
        cooldown_s = self.health.record_failure(cand.spec.id, failure, key_fingerprint=cand.key_fingerprint)
        errors.append({"provider": cand.spec.id, "model": cand.model, "reason": failure.message, "fix_hint": failure.fix_hint})
        if cooldown_s > 0:
            self.event_bus.emit("baddy.cooldown", {"provider": cand.spec.id, "category": failure.category.value, "cooldown_s": round(cooldown_s, 2)})

    @staticmethod
    def _advance_index(candidates: list[_Candidate], idx: int, category: ErrorCategory) -> int:
        cand = candidates[idx]
        if category != ErrorCategory.MODEL_NOT_FOUND:
            while idx + 1 < len(candidates) and candidates[idx + 1].spec.id == cand.spec.id and candidates[idx + 1].api_key == cand.api_key:
                idx += 1
        return idx + 1

    async def ask(
        self, request: LLMRequest, on_token: Callable[[str], None] | None = None, cancel_event: asyncio.Event | None = None,
    ) -> LLMResponse:
        """Fulfill an LLMRequest with instant failover, vision filtering, parallel hedging, and never_stop recovery."""
        if not self.config.baddy.enabled:
            return await self._run_single_off_mode(request)

        needs_vision = "vision" in request.require or bool(request.images)
        recorded_errors: list[dict[str, Any]] = []
        attempts = 0
        waited_for_cooldown = False
        hedge_s = self.config.baddy.hedge_after_ms / 1000.0

        while True:
            if cancel_event and cancel_event.is_set():
                raise AllProvidersFailed("Request cancelled by user.", provider_errors=recorded_errors)

            candidates, skipped, earliest_cooldown = await self._collect_candidates(request)
            if not candidates:
                if earliest_cooldown is not None and self.config.baddy.never_stop:
                    await asyncio.sleep(max(0.02, earliest_cooldown - time.time()))
                    waited_for_cooldown = True
                    continue
                if needs_vision:
                    raise NoVisionProviderError(
                        "No vision-capable LLM provider is available (or allowed by privacy_mode); degrading gracefully to deterministic QA.",
                        details={"skipped": skipped, "errors": recorded_errors},
                    )
                raise AllProvidersFailed("No healthy LLM providers with configured API keys are available.", provider_errors=recorded_errors + skipped)

            idx = 0
            failure_ts: float | None = None
            while idx < len(candidates):
                cand = candidates[idx]
                if failure_ts is not None:
                    switch_ms = round((time.perf_counter() - failure_ts) * 1000.0, 3)
                    self.last_switch_latency_ms = switch_ms
                    self.event_bus.emit("baddy.switch", {"to_provider": cand.spec.id, "model": cand.model, "switch_latency_ms": switch_ms})

                attempts += 1
                primary_task = asyncio.create_task(self._attempt_candidate(cand, request, on_token=on_token))
                backup_cand = candidates[idx + 1] if (idx + 1 < len(candidates) and not request.stream) else None

                done, _ = await asyncio.wait({primary_task}, timeout=None if backup_cand is None else hedge_s)
                if primary_task in done:
                    try:
                        resp = primary_task.result()
                        resp.attempts = attempts
                        if waited_for_cooldown or attempts > 1:
                            self.event_bus.emit("baddy.recovered", {"provider": resp.provider, "attempts": attempts})
                        return resp
                    except ProviderCallFailure as exc:
                        failure_ts = time.perf_counter()
                        self._record_and_emit_failure(cand, exc.failure, recorded_errors)
                        idx = self._advance_index(candidates, idx, exc.failure.category)
                        continue

                assert backup_cand is not None
                attempts += 1
                self.event_bus.emit("baddy.switch", {"to_provider": backup_cand.spec.id, "model": backup_cand.model, "reason": "hedge", "switch_latency_ms": 0.1})
                hedge_task = asyncio.create_task(self._attempt_candidate(backup_cand, request, on_token=on_token))
                pending_set = {primary_task, hedge_task}
                task_owner = {primary_task: cand, hedge_task: backup_cand}

                while pending_set:
                    finished, pending_set = await asyncio.wait(pending_set, return_when=asyncio.FIRST_COMPLETED)
                    for fin in finished:
                        owner = task_owner[fin]
                        try:
                            winner = fin.result()
                            for straggler in pending_set:
                                straggler.cancel()
                            await asyncio.gather(*pending_set, return_exceptions=True)
                            winner.attempts = attempts
                            self.event_bus.emit("baddy.recovered", {"provider": winner.provider, "attempts": attempts})
                            return winner
                        except ProviderCallFailure as exc:
                            failure_ts = time.perf_counter()
                            self._record_and_emit_failure(owner, exc.failure, recorded_errors)
                idx += 2

            if not self.config.baddy.never_stop or (await self._collect_candidates(request))[2] is None:
                break
            await asyncio.sleep(0.05)
            waited_for_cooldown = True

        if needs_vision:
            raise NoVisionProviderError(f"All {attempts} vision LLM attempt(s) failed.", details={"errors": recorded_errors})
        raise AllProvidersFailed(f"All {attempts} LLM attempt(s) failed across configured providers.", provider_errors=recorded_errors)
