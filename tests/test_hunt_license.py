"""Tests for Phase 4 license normalizer and policy engine (15+ real-world license strings, strict/relaxed/custom, NC/ND/author blocks)."""

from __future__ import annotations

import pytest

from daddykaido.hunt.license import normalize_license, strip_html
from daddykaido.hunt.models import Candidate, HuntConfig, License
from daddykaido.hunt.policy import LicensePolicy


@pytest.mark.parametrize(
    ("raw_name", "raw_url", "source", "expected_id", "expected_comm", "expected_attr", "expected_sa", "expected_nd"),
    [
        ("CC0 1.0 Universal", "https://creativecommons.org/publicdomain/zero/1.0/", "", "cc0", True, False, False, False),
        ("cc-zero", "", "openverse", "cc0", True, False, False, False),
        ("Public Domain Mark 1.0", "http://creativecommons.org/publicdomain/mark/1.0/", "", "pdm", True, False, False, False),
        ("PD-old-100", "", "wikimedia", "pdm", True, False, False, False),
        ("PD-USGov-NASA", "", "wikimedia", "usgov", True, False, False, False),
        ("", "", "nasa", "usgov", True, False, False, False),
        ("Pexels License", "https://www.pexels.com/license/", "pexels", "pexels", True, False, False, False),
        ("Pixabay Content License", "https://pixabay.com/service/license-summary/", "pixabay", "pixabay", True, False, False, False),
        ("CC BY 4.0", "https://creativecommons.org/licenses/by/4.0/", "wikimedia", "cc-by-4.0", True, True, False, False),
        ("CC-BY 3.0", "https://creativecommons.org/licenses/by/3.0/", "wikimedia", "cc-by-3.0", True, True, False, False),
        ("by 2.0", "https://creativecommons.org/licenses/by/2.0/", "openverse", "cc-by-2.0", True, True, False, False),
        ("CC BY-SA 4.0", "https://creativecommons.org/licenses/by-sa/4.0/", "wikimedia", "cc-by-sa-4.0", True, True, True, False),
        ("by-sa 3.0", "", "openverse", "cc-by-sa-3.0", True, True, True, False),
        ("CC BY-ND 4.0", "https://creativecommons.org/licenses/by-nd/4.0/", "", "cc-by-nd-4.0", True, True, False, True),
        ("CC BY-NC 4.0", "https://creativecommons.org/licenses/by-nc/4.0/", "", "cc-by-nc-4.0", False, True, False, False),
        ("CC BY-NC-SA 3.0", "", "", "cc-by-nc-sa-3.0", False, True, True, False),
        ("CC BY-NC-ND 4.0", "", "", "cc-by-nc-nd-4.0", False, True, False, True),
        ("GFDL 1.2", "https://www.gnu.org/licenses/fdl-1.3.html", "wikimedia", "gfdl", False, True, True, False),
        ("All Rights Reserved", "", "", "all-rights-reserved", False, True, False, True),
        ("", "", "wikimedia", "unknown", False, True, False, True),
        ("Unrecognized Custom License XYZ", "", "", "unknown", False, True, False, True),
    ],
)
def test_normalize_license_matrix(
    raw_name: str,
    raw_url: str,
    source: str,
    expected_id: str,
    expected_comm: bool,
    expected_attr: bool,
    expected_sa: bool,
    expected_nd: bool,
) -> None:
    lic = normalize_license(raw_name, raw_url, source=source)
    assert lic.id == expected_id
    assert lic.commercial_ok is expected_comm
    assert lic.attribution_required is expected_attr
    assert lic.share_alike is expected_sa
    assert lic.no_derivatives is expected_nd


def _cand(lic: License, author: str = "Test Creator") -> Candidate:
    return Candidate(
        source="wikimedia",
        source_id="1",
        kind="image",
        title="Sample",
        author=author,
        license=lic,
    )


def test_strict_policy_blocks_sharealike_nc_nd_and_unknown() -> None:
    strict = LicensePolicy(preset="strict")
    assert strict.decide(_cand(normalize_license("CC0 1.0"))).allowed is True
    assert strict.decide(_cand(normalize_license("CC BY 4.0"))).allowed is True
    assert strict.decide(_cand(normalize_license("Pexels License", source="pexels"), author="")).allowed is True

    sa_dec = strict.decide(_cand(normalize_license("CC BY-SA 4.0")))
    assert sa_dec.allowed is False
    assert "strict" in sa_dec.reason or "not in policy" in sa_dec.reason

    assert strict.decide(_cand(normalize_license("CC BY-NC 4.0"))).allowed is False
    assert strict.decide(_cand(normalize_license("CC BY-ND 4.0"))).allowed is False
    assert strict.decide(_cand(normalize_license(""))).allowed is False


def test_relaxed_policy_allows_cc_by_sa_with_explicit_warning() -> None:
    relaxed = LicensePolicy(preset="relaxed")
    sa_dec = relaxed.decide(_cand(normalize_license("CC BY-SA 4.0")))
    assert sa_dec.allowed is True
    assert any("share-alike" in w.lower() for w in sa_dec.warnings)

    # Even relaxed MUST block ND and NC
    assert relaxed.decide(_cand(normalize_license("CC BY-ND 4.0"))).allowed is False
    assert relaxed.decide(_cand(normalize_license("CC BY-NC-SA 4.0"))).allowed is False


def test_custom_policy_cannot_override_nc_or_nd_safety_rails() -> None:
    cfg = HuntConfig(policy_preset="custom", custom_allowed_licenses=["cc0", "cc-by-nd", "cc-by-nc", "unknown"])
    custom = LicensePolicy.from_hunt_config(cfg)
    assert custom.decide(_cand(normalize_license("CC0"))).allowed is True
    assert custom.decide(_cand(normalize_license("CC BY-ND 4.0"))).allowed is False
    assert custom.decide(_cand(normalize_license("CC BY-NC 4.0"))).allowed is False
    assert custom.decide(_cand(normalize_license(""))).allowed is False


def test_attribution_required_without_author_is_rejected() -> None:
    strict = LicensePolicy(preset="strict")
    cc_by = normalize_license("CC BY 4.0")
    missing_author = _cand(cc_by, author="   ")
    dec = strict.decide(missing_author)
    assert dec.allowed is False
    assert "author" in dec.reason.lower()


def test_strip_html_cleans_wikimedia_artist_markup() -> None:
    raw = '<a href="https://commons.wikimedia.org/wiki/User:Jane">Jane &amp; Co.</a> (photographer)'
    assert strip_html(raw) == "Jane & Co. (photographer)"
