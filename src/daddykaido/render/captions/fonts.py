"""Open Font License (OFL) font catalog, Google Fonts GitHub downloader (incl. Devanagari), and local system discovery."""

from __future__ import annotations

import platform
from dataclasses import dataclass
from pathlib import Path

import httpx

from daddykaido.errors import RenderError


@dataclass(frozen=True)
class OFLFontSpec:
    """Curated SIL Open Font License (OFL 1.1) font downloadable directly from `github.com/google/fonts`."""

    id: str
    family: str
    filename: str
    script: str
    url: str
    license: str = "OFL-1.1"


OFL_FONT_CATALOG: dict[str, OFLFontSpec] = {
    "montserrat_bold": OFLFontSpec(
        id="montserrat_bold",
        family="Montserrat",
        filename="Montserrat-Bold.ttf",
        script="latin",
        url="https://raw.githubusercontent.com/google/fonts/main/ofl/montserrat/Montserrat%5Bwght%5D.ttf",
    ),
    "inter_bold": OFLFontSpec(
        id="inter_bold",
        family="Inter",
        filename="Inter-Bold.ttf",
        script="latin",
        url="https://raw.githubusercontent.com/google/fonts/main/ofl/inter/Inter%5Bopsz%2Cwght%5D.ttf",
    ),
    "poppins_bold": OFLFontSpec(
        id="poppins_bold",
        family="Poppins",
        filename="Poppins-Bold.ttf",
        script="latin",
        url="https://raw.githubusercontent.com/google/fonts/main/ofl/poppins/Poppins-Bold.ttf",
    ),
    "bebas_neue": OFLFontSpec(
        id="bebas_neue",
        family="Bebas Neue",
        filename="BebasNeue-Regular.ttf",
        script="latin",
        url="https://raw.githubusercontent.com/google/fonts/main/ofl/bebasneue/BebasNeue-Regular.ttf",
    ),
    "noto_sans_devanagari": OFLFontSpec(
        id="noto_sans_devanagari",
        family="Noto Sans Devanagari",
        filename="NotoSansDevanagari-Bold.ttf",
        script="devanagari",
        url="https://raw.githubusercontent.com/google/fonts/main/ofl/notosansdevanagari/NotoSansDevanagari%5Bwdth%2Cwght%5D.ttf",
    ),
    "poppins_devanagari": OFLFontSpec(
        id="poppins_devanagari",
        family="Poppins",
        filename="Poppins-SemiBold.ttf",
        script="devanagari",
        url="https://raw.githubusercontent.com/google/fonts/main/ofl/poppins/Poppins-SemiBold.ttf",
    ),
}


def system_font_search_dirs() -> list[Path]:
    """Return cross-platform OS font folders (Linux, macOS, Windows, Android Termux)."""
    sys_name = platform.system().lower()
    candidates: list[Path] = []
    if "windows" in sys_name:
        candidates.extend([Path("C:/Windows/Fonts"), Path("~/AppData/Local/Microsoft/Windows/Fonts").expanduser()])
    elif "darwin" in sys_name:
        candidates.extend([Path("/System/Library/Fonts"), Path("/Library/Fonts"), Path("~/Library/Fonts").expanduser()])
    else:
        candidates.extend(
            [
                Path("/usr/share/fonts"),
                Path("/usr/local/share/fonts"),
                Path("~/.local/share/fonts").expanduser(),
                Path("/system/fonts"),  # Android / Termux
                Path("/data/data/com.termux/files/usr/share/fonts"),
            ]
        )
    return [p for p in candidates if p.is_dir()]


def contains_devanagari(text: str) -> bool:
    """Return True if `text` contains any Unicode Devanagari character (`U+0900..U+097F`)."""
    return any("\u0900" <= ch <= "\u097f" for ch in text)


def list_fonts_status(fonts_dir: Path) -> list[dict[str, object]]:
    """Return installation status of all curated OFL fonts plus discovered local `.ttf`/`.otf` files."""
    fdir = fonts_dir.expanduser().resolve()
    rows: list[dict[str, object]] = []
    for spec in OFL_FONT_CATALOG.values():
        dest = fdir / spec.filename
        rows.append(
            {
                "id": spec.id,
                "family": spec.family,
                "script": spec.script,
                "license": spec.license,
                "installed": dest.is_file(),
                "path": str(dest) if dest.is_file() else "",
            }
        )
    return rows


def install_ofl_font(
    font_id: str,
    fonts_dir: Path,
    *,
    client: httpx.Client | None = None,
) -> Path:
    """Download an OFL-1.1 font from `github.com/google/fonts` into `fonts_dir`."""
    key = font_id.strip().lower()
    if key not in OFL_FONT_CATALOG:
        raise RenderError(
            f"Unknown OFL font '{font_id}'. Available: {', '.join(sorted(OFL_FONT_CATALOG))}",
            fix_hint="Run 'daddykaido fonts list' to see curated OFL fonts.",
        )
    spec = OFL_FONT_CATALOG[key]
    fdir = fonts_dir.expanduser().resolve()
    fdir.mkdir(parents=True, exist_ok=True)
    dest = fdir / spec.filename
    if dest.is_file() and dest.stat().st_size > 1024:
        return dest

    own_client = client is None
    http = client or httpx.Client(follow_redirects=True, timeout=30.0)
    try:
        resp = http.get(spec.url)
        resp.raise_for_status()
        data = resp.content
        if len(data) < 1024:
            raise RenderError(f"Downloaded font '{font_id}' payload too small ({len(data)} bytes).")
        tmp = dest.with_suffix(".tmp.ttf")
        tmp.write_bytes(data)
        tmp.replace(dest)
        return dest
    except httpx.HTTPError as exc:
        raise RenderError(
            f"Failed downloading OFL font '{font_id}' from GitHub: {exc}",
            fix_hint="Check internet connectivity to github.com or place a .ttf file in ~/.daddykaido/fonts.",
        ) from exc
    finally:
        if own_client:
            http.close()


def resolve_best_font(
    preferred_family: str,
    fonts_dir: Path,
    *,
    needs_devanagari: bool = False,
) -> tuple[str, Path | None, Path | None]:
    """Resolve `(font_family_name, font_file_path, fonts_dir_for_libass)` offline without failing."""
    fdir = fonts_dir.expanduser().resolve()
    fdir.mkdir(parents=True, exist_ok=True)

    # 1. Check user/installed OFL fonts dir first
    if needs_devanagari:
        for dev_key in ("noto_sans_devanagari", "poppins_devanagari"):
            cand = fdir / OFL_FONT_CATALOG[dev_key].filename
            if cand.is_file():
                return OFL_FONT_CATALOG[dev_key].family, cand, fdir

    pref_clean = (preferred_family or "").lower().replace(" ", "")
    for ttf in sorted(fdir.glob("*.[to]tf")):
        if pref_clean and pref_clean in ttf.stem.lower().replace("-", ""):
            return preferred_family, ttf, fdir

    any_user_font = sorted(fdir.glob("*.[to]tf"))
    if any_user_font and not needs_devanagari:
        return preferred_family or "Montserrat", any_user_font[0], fdir

    # 2. Search system font folders
    for sys_dir in system_font_search_dirs():
        if needs_devanagari:
            for p in sys_dir.rglob("*.[to]tf"):
                low = p.name.lower()
                if any(tok in low for tok in ("devanagari", "gargi", "lohit", "mangal", "kohinoor", "noto")):
                    return "Noto Sans Devanagari", p, p.parent
        for p in sys_dir.rglob("*.[to]tf"):
            if "dejavusans-bold" in p.name.lower():
                return "DejaVu Sans", p, p.parent
        for p in sys_dir.rglob("*.[to]tf"):
            if "arial" in p.name.lower() or "dejavusans" in p.name.lower() or "roboto" in p.name.lower():
                return "DejaVu Sans", p, p.parent

    return preferred_family or "Sans", None, (fdir if fdir.is_dir() else None)
