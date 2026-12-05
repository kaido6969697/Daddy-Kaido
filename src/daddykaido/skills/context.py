"""Context bundler packing selected editorial skills into an LLM prompt within a character budget."""

from __future__ import annotations

from daddykaido.skills.loader import SkillDocument


def build_skill_context(
    skills: list[SkillDocument],
    char_budget: int = 6000,
    include_header: bool = True,
) -> str:
    """Bundle prioritized SkillDocuments into a single prompt block strictly <= char_budget chars."""
    if char_budget <= 0 or not skills:
        return ""

    header = "=== EDITORIAL SKILLS & RULES ===\n" if include_header else ""
    if len(header) >= char_budget:
        return header[:char_budget]

    sections: list[str] = []
    used = len(header)

    for skill in skills:
        block_header = f"\n## Skill: {skill.name} (priority={skill.priority})\n"
        full_block = f"{block_header}{skill.body.strip()}\n"
        if used + len(full_block) <= char_budget:
            sections.append(full_block)
            used += len(full_block)
            continue

        remaining = char_budget - used
        min_needed = len(block_header) + 40
        if remaining >= min_needed:
            trunc_suffix = "\n...[truncated]"
            body_allowance = remaining - len(block_header) - len(trunc_suffix)
            if body_allowance > 0:
                clipped = skill.body.strip()[:body_allowance].rsplit(" ", 1)[0]
                sections.append(f"{block_header}{clipped}{trunc_suffix}")
                used = char_budget
        break

    if not sections:
        return ""
    result = header + "".join(sections)
    return result[:char_budget]
