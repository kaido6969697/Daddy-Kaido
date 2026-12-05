"""NASA Image and Video Library API adapter.

Official NASA Images API documentation verified:
- Docs: https://images.nasa.gov/docs/images.nasa.gov_api_docs.pdf
- Search: GET https://images-api.nasa.gov/search?q=...&media_type=image|video&page_size=...
- Asset manifest: GET https://images-api.nasa.gov/asset/{nasa_id}
- Media usage guidelines: https://www.nasa.gov/nasa-brand-center/images-and-media/
  (Public domain by default; attach warning when `secondary_creator` or non-NASA credit appears).
"""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

from daddykaido.hunt.license import normalize_license
from daddykaido.hunt.models import Candidate, MediaKind, OrientationKind, Rendition
from daddykaido.hunt.sources.base import BUILTIN_SOURCE_SPECS, AssetSource, SourceCapabilities

NASA_SEARCH_URL = "https://images-api.nasa.gov/search"
NASA_ASSET_URL_TMPL = "https://images-api.nasa.gov/asset/{nasa_id}"


class NasaSource(AssetSource):
    """NASA Image and Video Library adapter with lazy `/asset/{nasa_id}` manifest resolution."""

    def capabilities(self) -> SourceCapabilities:
        return next(s for s in BUILTIN_SOURCE_SPECS if s.source_id == "nasa")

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
        params: dict[str, Any] = {
            "q": query.strip(),
            "media_type": kind,
            "page_size": max(1, min(per_page, 25)),
        }
        payload = await fetcher.get_json("nasa", NASA_SEARCH_URL, params=params)
        items = ((payload.get("collection") or {}).get("items")) or []

        lic = normalize_license("", "", source="nasa")
        parsed: list[Candidate] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            cand = self._parse_item(item, kind=kind, lic=lic)
            if cand is not None:
                parsed.append(cand)
        return self.filter_by_policy(parsed)

    def _parse_item(self, item: dict[str, Any], kind: MediaKind, lic: Any) -> Candidate | None:
        data_list = item.get("data") or []
        if not data_list or not isinstance(data_list[0], dict):
            return None
        meta = data_list[0]
        nasa_id = str(meta.get("nasa_id") or "").strip()
        if not nasa_id:
            return None

        title = str(meta.get("title") or nasa_id).strip()
        desc = str(meta.get("description") or "").strip()
        keywords = [str(k).strip().lower() for k in (meta.get("keywords") or []) if str(k).strip()]
        center = str(meta.get("center") or "NASA").strip()
        photographer = str(meta.get("photographer") or "").strip()
        secondary = str(meta.get("secondary_creator") or "").strip()

        preview_url = ""
        renditions: list[Rendition] = []
        for lnk in item.get("links") or []:
            if not isinstance(lnk, dict) or not lnk.get("href"):
                continue
            rel = str(lnk.get("rel") or "")
            href = str(lnk["href"])
            if rel == "preview" or href.lower().endswith((".jpg", ".jpeg", ".png")):
                preview_url = preview_url or href
                if kind == "image":
                    renditions.append(Rendition(url=href, width=1280, height=720, mime="image/jpeg", quality="preview"))

        raw_ref: dict[str, Any] = {
            "nasa_id": nasa_id,
            "center": center,
            "collection_href": str(item.get("href") or ""),
        }
        # Detect potential third-party / non-NASA copyright holder notice
        credit_blob = f"{secondary} {photographer} {desc}".lower()
        if secondary or any(tok in credit_blob for tok in ("copyright", "©", "courtesy of", "esa/", "jaxa")):
            raw_ref["third_party_credit_warning"] = (
                f"NASA item '{nasa_id}' mentions secondary/third-party credit ({secondary or photographer or 'see description'}); "
                "verify third-party terms if redistributing."
            )

        author = photographer or secondary or center or "NASA"
        return Candidate(
            source="nasa",
            source_id=nasa_id,
            kind=kind,
            page_url=f"https://images.nasa.gov/details/{quote(nasa_id)}",
            title=title,
            tags=keywords[:20],
            description=desc[:400],
            author=author,
            duration=10.0 if kind == "video" else 0.0,
            width=1920,
            height=1080,
            fps=30.0 if kind == "video" else 0.0,
            orientation="landscape",
            renditions=renditions,
            preview_url=preview_url,
            license=lic,
            raw_ref=raw_ref,
        )

    async def resolve(self, candidate: Candidate) -> Candidate:
        """Query `/asset/{nasa_id}` manifest to populate full-resolution MP4 or JPG renditions."""
        fetcher = self.require_fetcher()
        manifest_url = NASA_ASSET_URL_TMPL.format(nasa_id=quote(candidate.source_id))
        payload = await fetcher.get_json("nasa", manifest_url)
        items = ((payload.get("collection") or {}).get("items")) or []

        urls = [str(it["href"]) for it in items if isinstance(it, dict) and it.get("href")]
        new_renditions: list[Rendition] = []
        if candidate.kind == "video":
            preferred_order = ("~orig.mp4", "~large.mp4", "~medium.mp4", ".mp4", ".mov")
            for suffix in preferred_order:
                for u in urls:
                    if u.lower().endswith(suffix) and all(r.url != u for r in new_renditions):
                        q = "orig" if "orig" in suffix else ("large" if "large" in suffix else "medium")
                        w, h = (1920, 1080) if q in ("orig", "large") else (1280, 720)
                        new_renditions.append(Rendition(url=u, width=w, height=h, fps=30.0, mime="video/mp4", quality=q))
        else:
            preferred_img = ("~orig.jpg", "~large.jpg", "~medium.jpg", ".jpg", ".jpeg", ".png")
            for suffix in preferred_img:
                for u in urls:
                    if u.lower().endswith(suffix) and all(r.url != u for r in new_renditions):
                        q = "orig" if "orig" in suffix else "large"
                        new_renditions.append(Rendition(url=u, width=1920, height=1080, mime="image/jpeg", quality=q))

        if new_renditions:
            return candidate.model_copy(update={"renditions": new_renditions})
        return candidate
