"""Robust JSON extractor and repairer for messy free-tier LLM outputs."""

from __future__ import annotations

import ast
import json
import re
from typing import Any

from daddykaido.errors import ValidationError

_FENCE_RE = re.compile(r"```(?:json|javascript|js|python)?\s*(.*?)```", re.DOTALL | re.IGNORECASE)
_TRAILING_COMMA_RE = re.compile(r",\s*([}\]])")


def strip_markdown_fences(text: str) -> str:
    """Extract inner block if wrapped in ```json ... ``` fences, handling unclosed trailing fences too."""
    cleaned = text.strip()
    match = _FENCE_RE.search(cleaned)
    if match:
        return match.group(1).strip()
    if cleaned.startswith("```"):
        first_nl = cleaned.find("\n")
        if first_nl != -1:
            body = cleaned[first_nl + 1 :]
            if body.endswith("```"):
                body = body[:-3]
            return body.strip()
    return cleaned


def strip_json_comments(text: str) -> str:
    """Remove // line comments and /* block comments */ outside double/single-quoted strings."""
    out: list[str] = []
    i = 0
    n = len(text)
    in_quote: str | None = None
    escaped = False

    while i < n:
        ch = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        if in_quote is not None:
            out.append(ch)
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == in_quote:
                in_quote = None
            i += 1
            continue

        if ch in ('"', "'"):
            in_quote = ch
            out.append(ch)
            i += 1
        elif ch == "/" and nxt == "/":
            i += 2
            while i < n and text[i] not in ("\n", "\r"):
                i += 1
        elif ch == "/" and nxt == "*":
            i += 2
            while i + 1 < n and not (text[i] == "*" and text[i + 1] == "/"):
                i += 1
            i += 2
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def find_outer_json_span(text: str) -> str:
    """Isolate the outermost '{...}' or '[...]' span, ignoring commentary before or after."""
    start_idx = -1
    for idx, ch in enumerate(text):
        if ch in ("{", "["):
            start_idx = idx
            break
    if start_idx == -1:
        return text.strip()

    stack: list[str] = []
    in_quote: str | None = None
    escaped = False
    last_closed_idx = -1

    for idx in range(start_idx, len(text)):
        ch = text[idx]
        if in_quote is not None:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == in_quote:
                in_quote = None
            continue

        if ch in ('"', "'"):
            in_quote = ch
        elif ch == "{":
            stack.append("}")
        elif ch == "[":
            stack.append("]")
        elif ch in ("}", "]") and stack and ch == stack[-1]:
            stack.pop()
            if not stack:
                last_closed_idx = idx
                break

    if last_closed_idx != -1:
        return text[start_idx : last_closed_idx + 1]
    return text[start_idx:]


def balance_truncated_brackets(text: str) -> str:
    """Close dangling quotes, strip incomplete trailing key/comma fragments, and balance '{'/'['."""
    s = text.rstrip()
    if not s:
        return s

    stack: list[str] = []
    in_quote: str | None = None
    escaped = False

    for ch in s:
        if in_quote is not None:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == in_quote:
                in_quote = None
            continue
        if ch in ('"', "'"):
            in_quote = ch
        elif ch == "{":
            stack.append("}")
        elif ch == "[":
            stack.append("]")
        elif ch in ("}", "]") and stack and ch == stack[-1]:
            stack.pop()

    if in_quote is not None:
        s += in_quote

    if stack:
        # Remove dangling colon or comma right before truncation so closing brackets form valid JSON
        s = re.sub(r'[,:]\s*$', "", s)
        # If truncated after '"key"' inside an object without ': value', drop the orphan key
        if stack[-1] == "}" and re.search(r'(?:[{,]\s*)"[^"]*"\s*$', s):
            s = re.sub(r',?\s*"[^"]*"\s*$', "", s)
        s = _TRAILING_COMMA_RE.sub(r"\1", s)
        s += "".join(reversed(stack))

    return _TRAILING_COMMA_RE.sub(r"\1", s)


def _normalize_python_literals(text: str) -> str:
    """Normalize unquoted Python True/False/None tokens when models emit Python dict syntax."""
    s = re.sub(r"\bTrue\b", "true", text)
    s = re.sub(r"\bFalse\b", "false", s)
    s = re.sub(r"\bNone\b", "null", s)
    return s


def extract_json_payload(raw_text: str) -> Any:
    """Extract and parse JSON from messy LLM output, raising ValidationError if unrecoverable."""
    if not raw_text or not raw_text.strip():
        raise ValidationError("Empty LLM output (no JSON found).", fix_hint="Retry with JSON-only instructions.")

    # Fast path: already clean JSON
    stripped = raw_text.strip()
    try:
        return json.loads(stripped)
    except json.JSONDecodeError:
        pass

    step1 = strip_markdown_fences(stripped)
    step2 = strip_json_comments(step1)
    step3 = find_outer_json_span(step2)
    step4 = _TRAILING_COMMA_RE.sub(r"\1", step3)
    step5 = balance_truncated_brackets(step4)

    for candidate in (step4, step5, _normalize_python_literals(step5)):
        try:
            return json.loads(candidate)
        except json.JSONDecodeError:
            continue

    # Single-quote / Python literal dict fallback via ast.literal_eval
    for py_cand in (step4, step5):
        py_norm = re.sub(r"\btrue\b", "True", py_cand)
        py_norm = re.sub(r"\bfalse\b", "False", py_norm)
        py_norm = re.sub(r"\bnull\b", "None", py_norm)
        try:
            evaluated = ast.literal_eval(py_norm)
            if isinstance(evaluated, (dict, list)):
                return json.loads(json.dumps(evaluated))
        except (ValueError, SyntaxError, TypeError):
            continue

    raise ValidationError(
        f"Could not parse valid JSON from LLM response (first 160 chars: {stripped[:160]!r}).",
        fix_hint="Return a single valid JSON object matching the output schema with double-quoted keys.",
    )
