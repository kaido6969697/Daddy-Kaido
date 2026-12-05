"""Pixabay source adapter (Videos & Images).

Official Pixabay API documentation verified:
- Docs: https://pixabay.com/api/docs/
- Images: GET https://pixabay.com/api/?key=...&q=...&image_type=photo&safesearch=true&per_page=...
- Videos: GET https://pixabay.com/api/videos/?key=...&q=...&safesearch=true&per_page=...
- Terms enforced: 100 requests/60s, API responses cached >= 24h, NO hotlinking (files always downloaded locally), safesearch=true.
"""

from __future__ import annotations

from typing import Any

from daddykaido.hunt.license import normalize_license
from daddykaido.hunt.models import Candidate, MediaKind, OrientationKind, Rendition
from daddykaido.hunt.sources.base import BUILTIN_SOURCE_SPECS, AssetSource, SourceCapabilities

PIXABAY_IMAGE_URL = "https://pixabay.com/api/"
PIXABAY_VIDEO_URL = "https://pixabay.com/api/videos/"


def _infer_orientation(width: int, height: int) -> OrientationKind:
    if height > width:
        return "portrait"
    if width > height:
        return "landscape"
    return "square"


class PixabaySource(AssetSource):
    """Official Pixabay video & photo adapter with mandatory safesearch=true and >=24h caching."""

    def capabilities(self) -> SourceCapabilities:
        return next(s for s in BUILTIN_SOURCE_SPECS if s.source_id == "pixabay")

    async def search(
        self,
        query: str,
        kind: MediaKind = "video",
        orientation: OrientationKind | None = None,
        min_duration: float = 0.0,
        min_size: tuple[int, int] = (0, 0),
        per_page: int = 15,
    ) -> list[Candidate]:
        if kind not in ("video", "image"):
            return []
        key = self.require_api_key()
        fetcher = self.require_fetcher()
        # Pixabay docs specify per_page range 3..200
        clamped_per_page = max(3, min(per_page, 50))
        params: dict[str, Any] = {
            "key": key,
            "q": query.strip()[:100],
            "safesearch": "true",
            "per_page": clamped_per_page,
        }
        lic = normalize_license(
            "Pixabay Content License",
            "https://pixabay.com/service/license-summary/",
            source="pixabay",
            credit_pixabay=self.credit_pixabay,
        )

        if kind == "video":
            payload = await fetcher.get_json("pixabay", PIXABAY_VIDEO_URL, params=params)
            hits = payload.get("hits") or []
            parsed = [self._parse_video_hit(h, lic) for h in hits if isinstance(h, dict)]
            filtered = [c for c in parsed if c is not None and c.duration + 0.01 >= max(0.0, min_duration * 0.65)]
            return self.filter_by_policy(filtered)

        params["image_type"] = "photo"
        if orientation == "portrait":
            params["orientation"] = "vertical"
        elif orientation == "landscape":
            params["orientation"] = "horizontal"
        payload = await fetcher.get_json("pixabay", PIXABAY_IMAGE_URL, params=params)
        hits = payload.get("hits") or []
        parsed_imgs = [self._parse_image_hit(h, lic) for h in hits if isinstance(h, dict)]
        return self.filter_by_policy([c for c in parsed_imgs if c is not None])

    def _parse_video_hit(self, hit: dict[str, Any], lic: Any) -> Candidate | None:
        hid = str(hit.get("id") or "").strip()
        if not hid:
            return None
        dur = float(hit.get("duration") or 0.0)
        page_url = str(hit.get("pageURL") or "")
        raw_tags = str(hit.get("tags") or "")
        tags = [t.strip().lower() for t in raw_tags.split(",") if t.strip()]
        author = str(hit.get("user") or "").strip()
        user_id = hit.get("user_id")
        author_url = f"https://pixabay.com/users/{author}-{user_id}/" if author and user_id else ""

        vids = hit.get("videos") if isinstance(hit.get("videos"), dict) else {}
        renditions: list[Rendition] = []
        best_w, best_h = 0, 0
        preview_thumb = ""
        for tier in ("large", "medium", "small", "tiny"):
            entry = vids.get(tier)
            if not isinstance(entry, dict) or not entry.get("url"):
                continue
            rw = int(entry.get("width") or 0)
            rh = int(entry.get("height") or 0)
            if rw * rh > best_w * best_h:
                best_w, best_h = rw, rh
            if not preview_thumb and entry.get("thumbnail"):
                preview_thumb = str(entry["thumbnail"])
            renditions.append(
                Rendition(
                    url=str(entry["url"]),
                    width=rw,
                    height=rh,
                    fps=30.0,
                    size=int(entry.get("size") or 0),
                    mime="video/mp4",
                    quality=tier,
                )
            )
        if not renditions:
            return None

        title = ", ".join(tags[:5]) or f"Pixabay video {hid}"
        return Candidate(
            source="pixabay",
            source_id=hid,
            kind="video",
            page_url=page_url,
            title=title,
            tags=tags,
            description=title,
            author=author,
            author_url=author_url,
            duration=dur,
            width=best_w,
            height=best_h,
            fps=30.0,
            orientation=_infer_orientation(best_w, best_h),
            renditions=renditions,
            preview_url=preview_thumb,
            license=lic,
            raw_ref={"id": hid, "pageURL": page_url, "user": author},
        )

    def _parse_image_hit(self, hit: dict[str, Any], lic: Any) -> Candidate | None:
        hid = str(hit.get("id") or "").strip()
        if not hid:
            return None
        w = int(hit.get("imageWidth") or 0)
        h = int(hit.get("imageHeight") or 0)
        page_url = str(hit.get("pageURL") or "")
        raw_tags = str(hit.get("tags") or "")
        tags = [t.strip().lower() for t in raw_tags.split(",") if t.strip()]
        author = str(hit.get("user") or "").strip()
        user_id = hit.get("user_id")
        author_url = f"https://pixabay.com/users/{author}-{user_id}/" if author and user_id else ""

        renditions: list[Rendition] = []
        for field_name, q_label in (("largeImageURL", "large"), ("webformatURL", "medium")):
            u = hit.get(field_name)
            if u:
                renditions.append(Rendition(url=str(u), width=w, height=h, mime="image/jpeg", quality=q_label))
        if not renditions:
            return None

        preview = str(hit.get("previewURL") or hit.get("webformatURL") or renditions[-1].url)
        title = ", ".join(tags[:5]) or f"Pixabay photo {hid}"
        return Candidate(
            source="pixabay",
            source_id=hid,
            kind="image",
            page_url=page_url,
            title=title,
            tags=tags,
            description=title,
            author=author,
            author_url=author_url,
            duration=0.0,
            width=w,
            height=h,
            fps=0.0,
            orientation=_infer_orientation(w, h),
            renditions=renditions,
            preview_url=preview,
            license=lic,
            raw_ref={"id": hid, "pageURL": page_url, "user": author},
        )
