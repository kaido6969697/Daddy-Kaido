"""Openverse Images API adapter.

Official Openverse API documentation verified:
- Docs: https://api.openverse.org/v1/#tag/images/operation/images_search
- Endpoint: GET https://api.openverse.org/v1/images/?q=...&page_size=...&aspect_ratio=tall|wide|square
- Response fields: results[] with id, title, foreign_landing_url, url, thumbnail, width, height, creator, creator_url,
  license (e.g. 'cc0', 'pdm', 'by', 'by-sa', 'by-nc'), license_version, license_url, attribution, tags[].
"""

from __future__ import annotations

from typing import Any

from daddykaido.hunt.license import normalize_license
from daddykaido.hunt.models import Candidate, MediaKind, OrientationKind, Rendition
from daddykaido.hunt.sources.base import BUILTIN_SOURCE_SPECS, AssetSource, SourceCapabilities

OPENVERSE_IMAGES_URL = "https://api.openverse.org/v1/images/"


class OpenverseSource(AssetSource):
    """Openverse Creative Commons & Public Domain image search adapter."""

    def capabilities(self) -> SourceCapabilities:
        return next(s for s in BUILTIN_SOURCE_SPECS if s.source_id == "openverse")

    async def search(
        self,
        query: str,
        kind: MediaKind = "image",
        orientation: OrientationKind | None = None,
        min_duration: float = 0.0,
        min_size: tuple[int, int] = (0, 0),
        per_page: int = 15,
    ) -> list[Candidate]:
        if kind != "image":
            return []
        fetcher = self.require_fetcher()
        params: dict[str, Any] = {
            "q": query.strip(),
            "page_size": max(1, min(per_page, 20)),
        }
        # Openverse official aspect_ratio values: 'tall' | 'wide' | 'square' (https://api.openverse.org/v1/#tag/images)
        if orientation == "portrait":
            params["aspect_ratio"] = "tall"
        elif orientation == "landscape":
            params["aspect_ratio"] = "wide"
        elif orientation == "square":
            params["aspect_ratio"] = "square"

        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else None
        payload = await fetcher.get_json("openverse", OPENVERSE_IMAGES_URL, params=params, headers=headers)
        results = payload.get("results") or []

        parsed: list[Candidate] = []
        for item in results:
            if not isinstance(item, dict):
                continue
            cand = self._parse_result(item)
            if cand is not None:
                parsed.append(cand)
        return self.filter_by_policy(parsed)

    def _parse_result(self, item: dict[str, Any]) -> Candidate | None:
        oid = str(item.get("id") or "").strip()
        img_url = str(item.get("url") or "").strip()
        if not oid or not img_url:
            return None

        lic_code = str(item.get("license") or "").strip()
        lic_ver = str(item.get("license_version") or "").strip()
        lic_url = str(item.get("license_url") or "").strip()
        combined_lic = f"{lic_code} {lic_ver}".strip()
        lic = normalize_license(combined_lic, lic_url, source="openverse")

        w = int(item.get("width") or 0)
        h = int(item.get("height") or 0)
        orient: OrientationKind = "portrait" if h > w else ("landscape" if w > h else "square")
        title = str(item.get("title") or f"Openverse image {oid}").strip()
        author = str(item.get("creator") or "").strip()
        author_url = str(item.get("creator_url") or "").strip()
        page_url = str(item.get("foreign_landing_url") or img_url).strip()
        thumb = str(item.get("thumbnail") or img_url).strip()

        tags: list[str] = []
        for t in item.get("tags") or []:
            if isinstance(t, dict) and t.get("name"):
                tags.append(str(t["name"]).strip().lower())
            elif isinstance(t, str) and t.strip():
                tags.append(t.strip().lower())

        filetype = str(item.get("filetype") or "jpg").lower()
        mime = "image/png" if filetype == "png" else "image/jpeg"
        renditions = [Rendition(url=img_url, width=w, height=h, size=int(item.get("filesize") or 0), mime=mime, quality="original")]
        return Candidate(
            source="openverse",
            source_id=oid,
            kind="image",
            page_url=page_url,
            title=title,
            tags=tags[:20],
            description=str(item.get("attribution") or title)[:300],
            author=author,
            author_url=author_url,
            duration=0.0,
            width=w,
            height=h,
            fps=0.0,
            orientation=orient,
            renditions=renditions,
            preview_url=thumb,
            license=lic,
            raw_ref={
                "id": oid,
                "license": lic_code,
                "license_version": lic_ver,
                "license_url": lic_url,
                "creator": author,
                "foreign_landing_url": page_url,
            },
        )
