"""Internet Archive Advanced Search & Metadata API adapter (OFF by default; explicit PD / CC0 only).

Official Internet Archive API documentation verified:
- Advanced Search: https://archive.org/advancedsearch.php
- Item Metadata API: https://archive.org/developers/md-read.html (GET https://archive.org/metadata/{identifier})
- Download URL convention: https://archive.org/download/{identifier}/{filename}
"""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

from daddykaido.hunt.license import normalize_license
from daddykaido.hunt.models import Candidate, MediaKind, OrientationKind, Rendition
from daddykaido.hunt.sources.base import BUILTIN_SOURCE_SPECS, AssetSource, SourceCapabilities

IA_SEARCH_URL = "https://archive.org/advancedsearch.php"
IA_METADATA_TMPL = "https://archive.org/metadata/{identifier}"
IA_DOWNLOAD_TMPL = "https://archive.org/download/{identifier}/{filename}"


class InternetArchiveSource(AssetSource):
    """Internet Archive adapter strictly restricted to items with explicit Public Domain or CC0 license fields."""

    def capabilities(self) -> SourceCapabilities:
        return next(s for s in BUILTIN_SOURCE_SPECS if s.source_id == "internet_archive")

    async def search(
        self,
        query: str,
        kind: MediaKind = "video",
        orientation: OrientationKind | None = None,
        min_duration: float = 0.0,
        min_size: tuple[int, int] = (0, 0),
        per_page: int = 10,
    ) -> list[Candidate]:
        if kind not in ("video", "image"):
            return []
        fetcher = self.require_fetcher()
        mediatype = "movies" if kind == "video" else "image"
        lucene_q = (
            f'({query.strip()}) AND mediatype:({mediatype}) AND '
            '(licenseurl:(*publicdomain* OR *zero/1.0*) OR rights:("Public Domain" OR "public domain"))'
        )
        params: dict[str, Any] = {
            "q": lucene_q,
            "fl[]": "identifier,title,description,creator,licenseurl,rights,subject",
            "rows": max(1, min(per_page, 15)),
            "page": 1,
            "output": "json",
        }
        payload = await fetcher.get_json("internet_archive", IA_SEARCH_URL, params=params)
        docs = ((payload.get("response") or {}).get("docs")) or []

        parsed: list[Candidate] = []
        for doc in docs:
            if not isinstance(doc, dict):
                continue
            cand = self._parse_doc(doc, kind=kind)
            if cand is not None:
                parsed.append(cand)
        return self.filter_by_policy(parsed)

    def _parse_doc(self, doc: dict[str, Any], kind: MediaKind) -> Candidate | None:
        ident = str(doc.get("identifier") or "").strip()
        if not ident:
            return None
        lic_url = str(doc.get("licenseurl") or "").strip()
        rights = str(doc.get("rights") or "").strip()
        lic = normalize_license(rights, lic_url, source="internet_archive")
        # Hard Internet Archive safety rule: ONLY explicit Public Domain ('pdm', 'usgov') or 'cc0' items allowed!
        if lic.id not in ("cc0", "pdm", "usgov"):
            return None

        title = str(doc.get("title") or ident).strip()
        raw_desc = doc.get("description")
        desc = " ".join(raw_desc) if isinstance(raw_desc, list) else str(raw_desc or "")
        raw_creator = doc.get("creator")
        author = (", ".join(raw_creator) if isinstance(raw_creator, list) else str(raw_creator or "")).strip() or "Internet Archive"

        subj = doc.get("subject")
        if isinstance(subj, list):
            tags = [str(s).strip().lower() for s in subj if str(s).strip()]
        elif isinstance(subj, str):
            tags = [s.strip().lower() for s in subj.split(";") if s.strip()]
        else:
            tags = []

        thumb_url = f"https://archive.org/services/img/{quote(ident)}"
        return Candidate(
            source="internet_archive",
            source_id=ident,
            kind=kind,
            page_url=f"https://archive.org/details/{quote(ident)}",
            title=title,
            tags=tags[:20],
            description=desc[:350],
            author=author,
            duration=12.0 if kind == "video" else 0.0,
            width=1280,
            height=720,
            fps=30.0 if kind == "video" else 0.0,
            orientation="landscape",
            renditions=[],
            preview_url=thumb_url,
            license=lic,
            raw_ref={"identifier": ident, "licenseurl": lic_url, "rights": rights},
        )

    async def resolve(self, candidate: Candidate) -> Candidate:
        """Query `https://archive.org/metadata/{identifier}` to locate concrete MP4 or JPEG files."""
        fetcher = self.require_fetcher()
        meta_url = IA_METADATA_TMPL.format(identifier=quote(candidate.source_id))
        payload = await fetcher.get_json("internet_archive", meta_url)
        files = payload.get("files") or []

        renditions: list[Rendition] = []
        best_dur = candidate.duration
        for f in files:
            if not isinstance(f, dict) or not f.get("name"):
                continue
            fname = str(f["name"])
            low = fname.lower()
            if candidate.kind == "video" and low.endswith(".mp4"):
                fsize = int(f.get("size") or 0)
                w = int(f.get("width") or 1280)
                h = int(f.get("height") or 720)
                try:
                    best_dur = max(best_dur, float(f.get("length") or 0.0))
                except ValueError:
                    pass
                dl_url = IA_DOWNLOAD_TMPL.format(identifier=quote(candidate.source_id), filename=quote(fname))
                renditions.append(Rendition(url=dl_url, width=w, height=h, fps=30.0, size=fsize, mime="video/mp4", quality="mp4"))
            elif candidate.kind == "image" and low.endswith((".jpg", ".jpeg", ".png")) and "thumb" not in low:
                fsize = int(f.get("size") or 0)
                w = int(f.get("width") or 1600)
                h = int(f.get("height") or 1200)
                dl_url = IA_DOWNLOAD_TMPL.format(identifier=quote(candidate.source_id), filename=quote(fname))
                mime = "image/png" if low.endswith(".png") else "image/jpeg"
                renditions.append(Rendition(url=dl_url, width=w, height=h, size=fsize, mime=mime, quality="image"))

        if renditions:
            return candidate.model_copy(update={"renditions": renditions, "duration": best_dur})
        return candidate
