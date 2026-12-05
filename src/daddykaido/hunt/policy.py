"""User-editable LicensePolicy engine enforcing strict commercial & derivative safety."""

from __future__ import annotations

from pydantic import BaseModel, Field

from daddykaido.hunt.models import Candidate, HuntConfig, License, PolicyPreset

STRICT_ALLOWED_PREFIXES: tuple[str, ...] = ("cc0", "pdm", "usgov", "pexels", "pixabay", "cc-by")
RELAXED_EXTRA_PREFIXES: tuple[str, ...] = ("cc-by-sa",)


class PolicyDecision(BaseModel):
    """Result of evaluating a Candidate or License against the active LicensePolicy."""

    allowed: bool
    reason: str
    warning: str = ""

    @property
    def warnings(self) -> list[str]:
        return [self.warning] if self.warning else []


class LicensePolicy(BaseModel):
    """Configurable license filter; ALWAYS blocks No-Derivatives (ND), Non-Commercial (NC), and Unknown licenses."""

    preset: PolicyPreset = "strict"
    custom_allowed_ids: list[str] = Field(default_factory=list)
    require_author_for_attribution: bool = True

    def __init__(self, preset: PolicyPreset = "strict", **data: object) -> None:
        super().__init__(preset=preset, **data)

    @classmethod
    def from_hunt_config(cls, cfg: HuntConfig, override_preset: PolicyPreset | None = None) -> LicensePolicy:
        """Build a LicensePolicy from HuntConfig with optional CLI preset override."""
        return cls(
            preset=override_preset or cfg.policy_preset,
            custom_allowed_ids=list(cfg.custom_allowed_licenses),
        )

    def _matches_allowed_set(self, lic_id: str) -> bool:
        lid = lic_id.lower().strip()
        if self.preset == "strict":
            return lid in ("cc0", "pdm", "usgov", "pexels", "pixabay") or (
                lid.startswith("cc-by-") and "sa" not in lid and "nc" not in lid and "nd" not in lid
            ) or lid == "cc-by"
        if self.preset == "relaxed":
            return (
                lid in ("cc0", "pdm", "usgov", "pexels", "pixabay", "cc-by", "cc-by-sa")
                or (lid.startswith("cc-by-") and "nc" not in lid and "nd" not in lid)
            )
        # Custom preset: still subject to the hard non-commercial & no-derivatives bans checked before this method!
        allowed_lower = {x.lower().strip() for x in self.custom_allowed_ids}
        if lid in allowed_lower:
            return True
        return any(lid.startswith(prefix + "-") for prefix in allowed_lower)

    def evaluate_license(self, lic: License, author: str = "") -> PolicyDecision:
        """Evaluate a normalized License (and author presence) against policy rules."""
        lid = lic.id.lower().strip()
        if not lid or lid in ("unknown", "all-rights-reserved", "gfdl"):
            return PolicyDecision(
                allowed=False,
                reason=f"Blocked license '{lic.id}' ({lic.name}): unknown, proprietary, or incompatible copyleft.",
            )
        if lic.no_derivatives or "-nd" in lid:
            return PolicyDecision(
                allowed=False,
                reason=f"Blocked No-Derivatives license '{lic.id}': video editing/cropping creates a derivative work.",
            )
        if not lic.commercial_ok or "-nc" in lid:
            return PolicyDecision(
                allowed=False,
                reason=f"Blocked Non-Commercial license '{lic.id}': monetized channels require commercial rights.",
            )
        if lic.share_alike and self.preset == "strict":
            return PolicyDecision(
                allowed=False,
                reason=f"Blocked Share-Alike license '{lic.id}' under 'strict' policy (requires 'relaxed' preset).",
            )
        if not self._matches_allowed_set(lid):
            return PolicyDecision(
                allowed=False,
                reason=f"License '{lic.id}' is not permitted by active '{self.preset}' policy.",
            )
        if lic.attribution_required and self.require_author_for_attribution and not author.strip():
            return PolicyDecision(
                allowed=False,
                reason=f"License '{lic.id}' requires attribution, but candidate has no author metadata.",
            )

        warn = ""
        if lic.share_alike:
            warn = (
                f"Share-Alike warning ({lic.name}): publishing a video containing this asset may require releasing "
                "your composite work under a compatible Share-Alike license."
            )
        return PolicyDecision(allowed=True, reason=f"Allowed under '{self.preset}' policy ({lic.name}).", warning=warn)

    def decide(self, candidate: Candidate) -> PolicyDecision:
        """Return allow/deny decision with reason (and optional Share-Alike / third-party credit warning) for a Candidate."""
        decision = self.evaluate_license(candidate.license, author=candidate.author)
        if not decision.allowed:
            return decision
        extra_warn = str(candidate.raw_ref.get("third_party_credit_warning") or "").strip()
        if extra_warn:
            combined_warn = f"{decision.warning} {extra_warn}".strip()
            return PolicyDecision(allowed=True, reason=decision.reason, warning=combined_warn)
        return decision
