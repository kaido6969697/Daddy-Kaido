"""License string normalization across Pexels, Pixabay, Wikimedia Commons, NASA, Openverse, and Internet Archive."""

from __future__ import annotations

import re

from daddykaido.hunt.models import License

_HTML_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")
_VER_RE = re.compile(r"\b(1\.0|2\.0|2\.5|3\.0|4\.0)\b")


def strip_html(raw: str) -> str:
    """Remove HTML tags and collapse whitespace from messy Wikimedia/Archive metadata strings."""
    if not raw:
        return ""
    cleaned = _HTML_TAG_RE.sub(" ", raw).replace("&nbsp;", " ").replace("&amp;", "&")
    return _WS_RE.sub(" ", cleaned).strip()


def _unknown_license(raw_label: str = "") -> License:
    label = raw_label.strip() or "Unknown / Unspecified License"
    return License(
        id="unknown",
        name=label[:120],
        url="",
        commercial_ok=False,
        attribution_required=True,
        share_alike=False,
        no_derivatives=True,
        requires_credit_text=False,
    )


def _all_rights_reserved(url: str = "") -> License:
    return License(
        id="all-rights-reserved",
        name="All Rights Reserved",
        url=url,
        commercial_ok=False,
        attribution_required=True,
        share_alike=False,
        no_derivatives=True,
        requires_credit_text=False,
    )


def normalize_license(
    raw_name: str = "",
    raw_url: str = "",
    source: str = "",
    credit_pexels: bool = True,
    credit_pixabay: bool = False,
) -> License:
    """Normalize any source license string + URL into a canonical `License` object (`unknown` is never allowed)."""
    text = strip_html(raw_name)
    url = raw_url.strip()
    low = f"{text} {url}".lower()
    src = source.strip().lower()

    # Source-native stock licenses when explicitly declared or implied by official Pexels / Pixabay endpoints
    if "pexels" in low or (src == "pexels" and not text):
        return License(
            id="pexels",
            name="Pexels License",
            url=url or "https://www.pexels.com/license/",
            commercial_ok=True,
            attribution_required=False,
            share_alike=False,
            no_derivatives=False,
            requires_credit_text=bool(credit_pexels),
        )

    if "pixabay" in low or (src == "pixabay" and not text):
        return License(
            id="pixabay",
            name="Pixabay Content License",
            url=url or "https://pixabay.com/service/license-summary/",
            commercial_ok=True,
            attribution_required=False,
            share_alike=False,
            no_derivatives=False,
            requires_credit_text=bool(credit_pixabay),
        )

    if not text and not url:
        if src == "nasa":
            return License(
                id="usgov",
                name="Public Domain (US Government / NASA)",
                url="https://www.nasa.gov/nasa-brand-center/images-and-media/",
                commercial_ok=True,
                attribution_required=False,
                share_alike=False,
                no_derivatives=False,
                requires_credit_text=False,
            )
        return _unknown_license()

    # Explicit restrictive / non-free markers checked FIRST so "No Derivatives" or "NonCommercial" never slip through
    if any(tok in low for tok in ("all rights reserved", "copyrighted", "fair use", "non-free", "proprietary")):
        return _all_rights_reserved(url)

    if any(tok in low for tok in ("gfdl", "gnu free documentation")):
        # GFDL requires invariant sections/full license copy — impractical for video; treat as SA+restrictive
        return License(
            id="gfdl",
            name="GNU Free Documentation License (GFDL)",
            url=url or "https://www.gnu.org/licenses/fdl-1.3.html",
            commercial_ok=False,
            attribution_required=True,
            share_alike=True,
            no_derivatives=False,
            requires_credit_text=True,
        )

    # Creative Commons Zero (CC0)
    if (
        re.search(r"\bcc[\s\-_]*(?:0|zero)\b", low)
        or "creativecommons.org/publicdomain/zero" in low
        or low.strip() == "zero"
    ):
        return License(
            id="cc0",
            name="CC0 1.0 Universal (Public Domain Dedication)",
            url=url or "https://creativecommons.org/publicdomain/zero/1.0/",
            commercial_ok=True,
            attribution_required=False,
            share_alike=False,
            no_derivatives=False,
            requires_credit_text=False,
        )

    # US Government / NASA public domain works
    if any(
        tok in low
        for tok in (
            "pd-usgov",
            "us-gov",
            "usgov",
            "u.s. government",
            "united states government",
            "nasa media usage",
            "public domain (nasa)",
        )
    ):
        return License(
            id="usgov",
            name="Public Domain (US Government Work)",
            url=url or "https://www.usa.gov/government-works",
            commercial_ok=True,
            attribution_required=False,
            share_alike=False,
            no_derivatives=False,
            requires_credit_text=False,
        )

    # Public Domain / Public Domain Mark (PDM) / Wikimedia PD-* templates
    if (
        "public domain" in low
        or "publicdomain/mark" in low
        or re.search(r"\bpdm\b", low)
        or re.search(r"\bpd(?:[\-_][a-z0-9]+)?\b", low)
        or "no known copyright" in low
    ):
        return License(
            id="pdm",
            name="Public Domain",
            url=url or "https://creativecommons.org/publicdomain/mark/1.0/",
            commercial_ok=True,
            attribution_required=False,
            share_alike=False,
            no_derivatives=False,
            requires_credit_text=False,
        )

    # Creative Commons family detection (handles "CC BY-SA 4.0", "by-nc-nd", URLs "/licenses/by-sa/3.0/", "Attribution")
    ver_match = _VER_RE.search(low)
    ver = ver_match.group(1) if ver_match else "4.0"

    has_nc = bool(re.search(r"\bnc\b|non[\s\-]?commercial|by-nc", low))
    has_nd = bool(re.search(r"\bnd\b|no[\s\-]?deriv|by-nd|nc-nd", low))
    has_sa = bool(re.search(r"\bsa\b|share[\s\-]?alike|by-sa|nc-sa", low))
    has_by = bool(
        re.search(r"\bcc[\s\-_]*by\b|/licenses/by|\bby\b|attribution", low)
        or (src == "openverse" and low.strip().startswith("by"))
    )

    if has_by or has_nc or has_nd or has_sa:
        parts = ["cc", "by"]
        if has_nc:
            parts.append("nc")
        if has_sa:
            parts.append("sa")
        if has_nd:
            parts.append("nd")
        base_slug = "-".join(parts)
        lic_id = f"{base_slug}-{ver}"
        cc_path = "-".join(parts[1:])
        default_url = f"https://creativecommons.org/licenses/{cc_path}/{ver}/"
        return License(
            id=lic_id,
            name=f"{base_slug.upper()} {ver}",
            url=url or default_url,
            commercial_ok=not has_nc,
            attribution_required=True,
            share_alike=has_sa,
            no_derivatives=has_nd,
            requires_credit_text=True,
        )

    return _unknown_license(text)
