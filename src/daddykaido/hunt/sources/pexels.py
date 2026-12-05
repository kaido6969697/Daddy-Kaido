"""Pexels source adapter (Videos & Photos).

Official Pexels API documentation verified:
- Photos Search: https://www.pexels.com/api/documentation/#photos-search
  GET https://api.pexels.com/v1/search?query=...&orientation=...&per_page=...
- Videos Search: https://www.pexels.com/api/documentation/#videos-search
  GET https://api.pexels.com/v1/videos/search?query=...&orientation=...&per_page=...
- Auth header: Authorization: <API_KEY>
- Rate limits: 200 requests/hour, 20,000 requests/month; headers X-Ratelimit-Limit / X-Ratelimit-Remaining / X-Ratelimit-Reset.
"""

from __future__ import annotations

import re
from typing import Any

from daddykaido.hunt.license import normalize_license
from daddykaido.hunt.models import Candidate, MediaKind, OrientationKind, Rendition
from daddykaido.hunt.sources.base import BUILTIN_SOURCE_SPECS, AssetSource, SourceCapabilities

PEXELS_VIDEO_URL = "https://api.pexels.com/v1/videos/search"
PEXELS_PHOTO_URL = "https://api.pexels.com/v1/search"


def _infer_orientation(width: int, height: int) -> OrientationKind:
    if height > width:
        return "portrait"
    if width > height:
        return "landscape"
    return "square"


def _extract_slug_tags(page_url: str, alt_text: str = "") -> list[str]:
    tags: list[str] = []
    if alt_text:
        tags.extend(w.lower() for w in re.findall(r"[a-zA-Z]{3,}", alt_text))
    if page_url:
        slug = page_url.rstrip("/").rsplit("/", 1)[-1]
        slug = re.sub(r"-\d+$", "", slug)
        tags.extend(w.lower() for w in slug.split("-") if len(w) >= 3 and not w.isdigit())
    seen: set[str] = set()
    out: list[str] = []
    for t in tags:
        if t not in seen:
            seen.add(t)
            out.append(t)
    return out[:18]


class PexelsSource(AssetSource):
    """Official Pexels video and photo search adapter."""

    def capabilities(self) -> SourceCapabilities:
        return next(s for s in BUILTIN_SOURCE_SPECS if s.source_id == "pexels")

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
        headers = {"Authorization": key}
        params: dict[str, Any] = {
            "query": query.strip(),
            "per_page": max(1, min(per_page, 40)),
        }
        if orientation in ("portrait", "landscape", "square"):
            params["orientation"] = orientation

        lic = normalize_license("Pexels License", "https://www.pexels.com/license/", source="pexels", credit_pexels=self.credit_pexels)
        if kind == "video":
            payload = await fetcher.get_json("pexels", PEXELS_VIDEO_URL, params=params, headers=headers)
            raw_items = payload.get("videos") or []
            parsed = [self._parse_video(v, lic) for v in raw_items if isinstance(v, dict)]
            filtered = [c for c in parsed if c is not None and c.duration + 0.01 >= max(0.0, min_duration * 0.65)]
            return self.filter_by_policy(filtered)

        payload = await fetcher.get_json("pexels", PEXELS_PHOTO_URL, params=params, headers=headers)
        raw_photos = payload.get("photos") or []
        parsed_img = [self._parse_photo(p, lic) for p in raw_photos if isinstance(p, dict)]
        return self.filter_by_policy([c for c in parsed_img if c is not None])

    def _parse_video(self, item: dict[str, Any], lic: Any) -> Candidate | None:
        vid_id = str(item.get("id") or "").strip()
        if not vid_id:
            return None
        w = int(item.get("width") or 0)
        h = int(item.get("height") or 0)
        dur = float(item.get("duration") or 0.0)
        page_url = str(item.get("url") or "")
        user = item.get("user") if isinstance(item.get("user"), dict) else {}
        author = str(user.get("name") or "").strip()
        author_url = str(user.get("url") or "").strip()

        renditions: list[Rendition] = []
        top_fps = 0.0
        for vf in item.get("video_files") or []:
            if not isinstance(vf, dict) or not vf.get("link"):
                continue
            rfps = float(vf.get("fps") or 0.0)
            top_fps = max(top_fps, rfps)
            renditions.append(
                Rendition(
                    url=str(vf["link"]),
                    width=int(vf.get("width") or 0),
                    height=int(vf.get("height") or 0),
                    fps=rfps,
                    size=int(vf.get("size") or 0),
                    mime=str(vf.get("file_type") or "video/mp4"),
                    quality=str(vf.get("quality") or ""),
                )
            )
        if not renditions:
            return None

        pics = item.get("video_pictures") or []
        preview = str(item.get("image") or (pics[0].get("picture") if pics and isinstance(pics[0], dict) else "") or "")
        tags = _extract_slug_tags(page_url)
        title = " ".join(tags[:6]) or f"Pexels video {vid_id}"
        return Candidate(
            source="pexels",
            source_id=vid_id,
            kind="video",
            page_url=page_url,
            title=title,
            tags=tags,
            description=title,
            author=author,
            author_url=author_url,
            duration=dur,
            width=w,
            height=h,
            fps=top_fps or 30.0,
            orientation=_infer_orientation(w, h),
            renditions=renditions,
            preview_url=preview,
            license=lic,
            raw_ref={"id": vid_id, "url": page_url, "author": author},
        )

    def _parse_photo(self, item: dict[str, Any], lic: Any) -> Candidate | None:
        pid = str(item.get("id") or "").strip()
        if not pid:
            return None
        w = int(item.get("width") or 0)
        h = int(item.get("height") or 0)
        page_url = str(item.get("url") or "")
        alt = str(item.get("alt") or "").strip()
        author = str(item.get("photographer") or "").strip()
        author_url = str(item.get("photographer_url") or "").strip()
        src_map = item.get("src") if isinstance(item.get("src"), dict) else {}

        renditions: list[Rendition] = []
        for q_key in ("large2x", "original", "large", "medium"):
            u = src_map.get(q_key)
            if u:
                renditions.append(Rendition(url=str(u), width=w, height=h, mime="image/jpeg", quality=q_key))
        if not renditions:
            return None

        preview = str(src_map.get("medium") or src_map.get("small") or renditions[-1].url)
        tags = _extract_slug_tags(page_url, alt)
        return Candidate(
            source="pexels",
            source_id=pid,
            kind="image",
            page_url=page_url,
            title=alt or " ".join(tags[:6]) or f"Pexels photo {pid}",
            tags=tags,
            description=alt,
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
            raw_ref={"id": pid, "url": page_url, "author": author},
        )
