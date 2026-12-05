"""Versioned Markdown prompt loader, safe variable renderer, and budgeted skill injector."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field

from daddykaido.errors import ConfigError, ValidationError
from daddykaido.skills import SkillDocument, build_skill_context, discover_skills, select_skills

_FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n(.*)$", re.DOTALL)
_VAR_PLACEHOLDER_RE = re.compile(r"\{\{\s*([a-zA-Z0-9_]+)\s*\}\}")
REQUIRED_SECTIONS = ("ROLE", "TASK", "RULES", "OUTPUT FORMAT", "SELF-CHECK LIST", "FEW-SHOT EXAMPLES")


def default_builtin_prompts_dir() -> Path:
    """Locate repository/package prompts_builtin directory."""
    here = Path(__file__).resolve()
    for parent in [here.parent.parent.parent.parent, Path.cwd()]:
        cand = parent / "prompts_builtin"
        if cand.is_dir():
            return cand
    return Path.cwd() / "prompts_builtin"


class PromptTemplate(BaseModel):
    """Parsed versioned prompt template with YAML front matter and structured sections."""

    name: str
    version: str = "1.0"
    stage: str
    input_schema: str = "dict"
    output_schema: str = "dict"
    max_input_chars: int = Field(default=8000, gt=100)
    skill_tags: list[str] = Field(default_factory=list)
    skill_budget_chars: int = Field(default=1400, ge=0)
    body: str
    source_path: str = ""


def load_prompt_file(path: Path | str) -> PromptTemplate:
    """Parse a single prompt .md file and validate its YAML front matter and required sections."""
    file_path = Path(path).expanduser().resolve()
    raw = file_path.read_text(encoding="utf-8")
    match = _FRONTMATTER_RE.match(raw)
    if not match:
        raise ConfigError(
            f"Prompt file '{file_path}' is missing YAML front matter ('--- ... ---').",
            fix_hint="Add YAML front matter with name, version, stage, input_schema, output_schema, max_input_chars.",
        )
    meta_raw, body = match.group(1), match.group(2).strip()
    meta = yaml.safe_load(meta_raw) or {}
    if not isinstance(meta, dict):
        raise ConfigError(f"Invalid YAML front matter in '{file_path}'.", fix_hint="Ensure front matter is a YAML mapping.")

    upper_body = body.upper()
    missing = [sec for sec in REQUIRED_SECTIONS if f"## {sec}" not in upper_body and f"### {sec}" not in upper_body]
    if missing:
        raise ValidationError(
            f"Prompt '{file_path.name}' is missing required section(s): {', '.join(missing)}.",
            fix_hint=f"Include markdown headings for all required sections: {', '.join(REQUIRED_SECTIONS)}.",
        )

    return PromptTemplate(
        name=str(meta["name"]),
        version=str(meta.get("version", "1.0")),
        stage=str(meta.get("stage", meta["name"])),
        input_schema=str(meta.get("input_schema", "dict")),
        output_schema=str(meta.get("output_schema", "dict")),
        max_input_chars=int(meta.get("max_input_chars", 8000)),
        skill_tags=[str(t) for t in (meta.get("skill_tags") or [])],
        skill_budget_chars=int(meta.get("skill_budget_chars", 1400)),
        body=body,
        source_path=str(file_path),
    )


def discover_prompts(
    builtin_dir: Path | None = None,
    user_dir: Path | None = None,
) -> dict[str, PromptTemplate]:
    """Discover all built-in and user prompt templates, letting user prompts override by name."""
    b_dir = builtin_dir or default_builtin_prompts_dir()
    found: dict[str, PromptTemplate] = {}
    for folder in [b_dir, user_dir]:
        if folder is None or not Path(folder).expanduser().is_dir():
            continue
        for md_file in sorted(Path(folder).expanduser().glob("*.md")):
            tmpl = load_prompt_file(md_file)
            found[tmpl.name] = tmpl
    return found


def _trim_variable(val: Any, allowance: int) -> str:
    text = val if isinstance(val, str) else str(val)
    if allowance <= 0:
        return ""
    if len(text) <= allowance:
        return text
    suffix = "\n...[trimmed for context budget]"
    keep = max(0, allowance - len(suffix))
    return text[:keep] + suffix


def render_prompt(
    template: PromptTemplate,
    variables: dict[str, Any],
    niche: str = "all",
    skills: list[SkillDocument] | None = None,
    user_skills_dir: Path | None = None,
) -> tuple[str, str]:
    """Render (system_message, user_message) safely without str.format brace collisions, trimming to max_input_chars."""
    all_skills = skills if skills is not None else discover_skills(user_skills_dir=user_skills_dir)
    chosen_skills = (
        select_skills(all_skills, tags=template.skill_tags or None, niche=niche)
        if template.skill_budget_chars > 0
        else []
    )
    skill_block = build_skill_context(chosen_skills, char_budget=template.skill_budget_chars)

    # Budget dynamic input variables so total variable payload respects template.max_input_chars
    prepared_vars: dict[str, str] = {"skills_context": skill_block}
    raw_items = [(k, v if isinstance(v, str) else str(v)) for k, v in variables.items()]
    total_var_chars = sum(len(v) for _, v in raw_items)
    budget = template.max_input_chars

    for key, text_val in raw_items:
        if total_var_chars <= budget or len(text_val) <= 300:
            prepared_vars[key] = text_val
        else:
            share = max(300, int(budget * (len(text_val) / max(1, total_var_chars))))
            prepared_vars[key] = _trim_variable(text_val, share)

    def _replacer(match: re.Match[str]) -> str:
        var_name = match.group(1)
        return prepared_vars.get(var_name, "")

    rendered = _VAR_PLACEHOLDER_RE.sub(_replacer, template.body)
    if "{{skills_context}}" not in template.body and skill_block:
        rendered = f"{rendered}\n\n{skill_block}"

    system_msg = (
        "You are a senior video editor and story architect inside Daddy Kaido. "
        "Follow every constraint strictly and output valid JSON ONLY with no markdown prose or commentary."
    )
    return system_msg, rendered
