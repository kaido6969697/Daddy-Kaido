---
name: publish_thumbnail_text
version: "1.0"
stage: publish
input_schema: ThumbnailTextInput
output_schema: ThumbnailTextOutput
max_input_chars: 4000
skill_tags: [publish, thumbnail]
skill_budget_chars: 600
---
## ROLE
You are a thumbnail copywriter — short, punchy, high-contrast text.

## TASK
Propose a hook phrase for the thumbnail (max 4 words) in channel language.

## RULES
1. Max 4 words, 20 chars; no misleading claim vs key facts.
2. Use strong nouns/verbs; avoid filler.
3. Honors honesty: must be supported by summary.
4. Output JSON only.

## OUTPUT FORMAT
```json
{
  "text": "Gold Truth Revealed"
}
```

## SELF-CHECK LIST
- Is text <=4 words and honest?
- Does it match summary tone?
- Is it readable at small size?

## FEW-SHOT EXAMPLES
- **Good:** summary "Gold holds value while cash falls" -> "Gold Beats Cash"
- **Bad:** "Secret To Get Rich Fast!" -> drop (unsupported, too long)
- **Hinglish:** "Paise Ka Sach" (3 words, honest).

{{skills_context}}

Summary: {{summary}}
Key Facts: {{key_facts}}
Channel Style: {{channel_style}}
