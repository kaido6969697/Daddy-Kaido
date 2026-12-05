"""Skill selector matching tags and video niches ordered by editorial priority."""

from __future__ import annotations

from daddykaido.skills.loader import SkillDocument


def select_skills(
    skills: list[SkillDocument],
    tags: list[str] | None = None,
    niche: str | None = None,
    limit: int | None = None,
) -> list[SkillDocument]:
    """Select and rank relevant skills by requested tags and target niche.

    - If niche is specified, keeps skills where applies_to includes 'all' or niche.
    - If tags are specified, keeps skills sharing at least one tag (or all if tags is empty).
    - Orders by (tag_overlap_count DESC, priority DESC, name ASC).
    """
    wanted_tags = {t.strip().lower() for t in (tags or []) if t.strip()}
    wanted_niche = niche.strip().lower() if niche and niche.strip() else None

    scored: list[tuple[int, int, str, SkillDocument]] = []
    for doc in skills:
        applies_set = {a.strip().lower() for a in doc.applies_to}
        if wanted_niche and "all" not in applies_set and wanted_niche not in applies_set:
            continue

        doc_tags = {t.strip().lower() for t in doc.tags}
        overlap = len(wanted_tags & doc_tags) if wanted_tags else 0
        if wanted_tags and overlap == 0:
            continue

        scored.append((overlap, doc.priority, doc.name, doc))

    scored.sort(key=lambda item: (-item[0], -item[1], item[2]))
    selected = [item[3] for item in scored]
    if limit is not None and limit >= 0:
        return selected[:limit]
    return selected
