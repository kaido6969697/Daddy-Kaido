"""Wikimedia Commons Action API adapter.

Official MediaWiki / Wikimedia Commons API documentation verified:
- Imageinfo: https://www.mediawiki.org/wiki/API:Imageinfo
- Search generator (File namespace=6): https://www.mediawiki.org/wiki/API:Search
- User-Agent Policy: https://meta.wikimedia.org/wiki/User-Agent_policy (descriptive User-Agent sent by hunt/http.py).
- Endpoint: GET https://commons.wikimedia.org/w/api.php?action=query&generator=search&gsrnamespace=6&gsrsearch=...&prop=imageinfo&iiprop=url|size|mime|extmetadata&format=json
"""

from __future__ import annotations

import re
from typing import Any

from daddykaido.hunt.license import normalize_license, strip_html
from daddykaido.hunt.models import Candidate, MediaKind, OrientationKind, Rendition
from daddykaido.hunt.sources.base import BUILTIN_SOURCE_SPECS, AssetSource, SourceCapabilities

WIKIMEDIA_API_URL = "https://commons.wikimedia.org/w/api.php"


def _ext_val(ext: dict[str, Any], key: str) -> str:
    node = ext.get(key)
    if isinstance(node, dict):
        return strip_html(str(node.get("value") or ""))
    return ""


class WikimediaSource(AssetSource):
    """Wikimedia Commons File-namespace search adapter parsing extmetadata licenses & authors."""

    def capabilities(self) -> SourceCapabilities:
        return next(s for s in BUILTIN_SOURCE_SPECS if s.source_id == "wikimedia")

    async def search(
        self,
        query: str,
        kind: MediaKind = "image",
        orientation: OrientationKind | None = None,
        min_duration: float = 0.0,
        min_size: tuple[int, int] = (0, 0),
        per_page: int = 15,
    ) -> list[Candidate]:
        if kind not in ("image", "video"):
            return []
        fetcher = self.require_fetcher()
        filetype_filter = "filetype:video" if kind == "video" else "filetype:bitmap"
        params: dict[str, Any] = {
            "action": "query",
            "generator": "search",
            "gsrnamespace": 6,
            "gsrsearch": f"{filetype_filter} {query.strip()}",
            "gsrlimit": max(1, min(per_page, 25)),
            "prop": "imageinfo",
            "iiprop": "url|size|mime|extmetadata",
            "iiurlwidth": 640,
            "format": "json",
        }
        payload = await fetcher.get_json("wikimedia", WIKIMEDIA_API_URL, params=params)
        pages = ((payload.get("query") or {}).get("pages")) or {}
        page_iter = pages.values() if isinstance(pages, dict) else pages

        candidates: list[Candidate] = []
        for page in page_iter:
            if not isinstance(page, dict):
                continue
            cand = self._parse_page(page, requested_kind=kind)
            if cand is not None:
                if kind == "video" and cand.duration > 0 and cand.duration + 0.01 < min_duration * 0.65:
                    continue
                candidates.append(cand)
        return self.filter_by_policy(candidates)

    def _parse_page(self, page: dict[str, Any], requested_kind: MediaKind) -> Candidate | None:
        pageid = str(page.get("pageid") or "").strip()
        raw_title = str(page.get("title") or "").replace("File:", "").strip()
        iinfo_list = page.get("imageinfo") or []
        if not pageid or not iinfo_list or not isinstance(iinfo_list[0], dict):
            return None
        info = iinfo_list[0]
        file_url = str(info.get("url") or "").strip()
        if not file_url:
            return None

        mime = str(info.get("mime") or "").lower()
        if requested_kind == "image" and not mime.startswith("image/"):
            return None
        if requested_kind == "video" and not (mime.startswith("video/") or mime.endswith("ogg") or mime.endswith("webm")):
            return None

        w = int(info.get("width") or 0)
        h = int(info.get("height") or 0)
        size = int(info.get("size") or 0)
        dur = float(info.get("duration") or 0.0)
        page_url = str(info.get("descriptionurl") or f"https://commons.wikimedia.org/?curid={pageid}")
        thumb_url = str(info.get("thumburl") or (file_url if requested_kind == "image" else ""))

        ext = info.get("extmetadata") if isinstance(info.get("extmetadata"), dict) else {}
        lic_short = _ext_val(ext, "LicenseShortName") or _ext_val(ext, "UsageTerms")
        lic_url = _ext_val(ext, "LicenseUrl")
        author = _ext_val(ext, "Artist") or _ext_val(ext, "Credit")
        desc = _ext_val(ext, "ImageDescription") or raw_title
        categories = _ext_val(ext, "Categories")

        lic = normalize_license(lic_short, lic_url, source="wikimedia")
        orient: OrientationKind = "portrait" if h > w else ("landscape" if w > h else "square")
        tags = [w_tok.lower() for w_tok in re.findall(r"[a-zA-Z]{3,}", f"{raw_title} {categories}")][:20]

        renditions = [Rendition(url=file_url, width=w, height=h, size=size, mime=mime or "image/jpeg", quality="original")]
        if thumb_url and thumb_url != file_url and requested_kind == "image":
            tw = int(info.get("thumbwidth") or 640)
            th = int(info.get("thumbheight") or 480)
            renditions.append(Rendition(url=thumb_url, width=tw, height=th, mime="image/jpeg", quality="thumb"))

        return Candidate(
            source="wikimedia",
            source_id=pageid,
            kind=requested_kind,
            page_url=page_url,
            title=raw_title or f"Wikimedia {pageid}",
            tags=tags,
            description=desc[:400],
            author=author[:180],
            duration=dur,
            width=w,
            height=h,
            fps=30.0 if requested_kind == "video" else 0.0,
            orientation=orient,
            renditions=renditions,
            preview_url=thumb_url,
            license=lic,
            raw_ref={
                "pageid": pageid,
                "title": raw_title,
                "LicenseShortName": lic_short,
                "LicenseUrl": lic_url,
                "Artist": author[:180],
            },
        )
