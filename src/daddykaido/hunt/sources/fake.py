"""Deterministic 60-item offline synthetic source generating tiny FFmpeg lavfi media on demand."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from daddykaido.hunt.license import normalize_license
from daddykaido.hunt.models import Candidate, MediaKind, OrientationKind, Rendition
from daddykaido.hunt.sources.base import BUILTIN_SOURCE_SPECS, AssetSource, SourceCapabilities
from daddykaido.media.ffmpeg import run_ffmpeg

# 60 deterministic visual subjects covering finance, history, science, tech, crime, nature, motivational & general B-roll
FAKE_SUBJECTS: list[tuple[str, list[str], str]] = [
    ("Gold Bullion Vault Macro", ["gold", "bullion", "vault", "wealth", "bars", "money", "finance"], "#D4AF37"),
    ("Melting Ice Cube Spotlight", ["melting", "ice", "cube", "inflation", "cash", "spotlight", "water"], "#38BDF8"),
    ("Hourglass Sand Falling Close", ["hourglass", "sand", "falling", "time", "patience", "macro", "clock"], "#F59E0B"),
    ("Stock Market Candlestick Screen", ["stock", "market", "chart", "candlestick", "trading", "finance", "screen"], "#10B981"),
    ("Stacking Silver Coins Table", ["coins", "silver", "savings", "compound", "interest", "bank", "money"], "#94A3B8"),
    ("Marble Bank Facade Columns", ["bank", "marble", "facade", "institution", "london", "wall", "finance"], "#CBD5E1"),
    ("Counting Paper Currency Notes", ["currency", "cash", "notes", "wallet", "inflation", "payment", "rupee"], "#22C55E"),
    ("Vintage Brass Balance Scale", ["scale", "balance", "justice", "value", "purchasing", "power", "gold"], "#CA8A04"),
    ("Financial District Aerial Dusk", ["aerial", "city", "skyline", "london", "downtown", "buildings", "night"], "#1E293B"),
    ("Calculator Ledger Desk Lamp", ["calculator", "budget", "ledger", "tax", "desk", "accounting", "numbers"], "#475569"),
    ("Ancient Roman Stone Colosseum", ["roman", "empire", "stone", "ancient", "ruins", "history", "architecture"], "#A8A29E"),
    ("Parchment Map Compass Candle", ["map", "parchment", "compass", "historical", "navigation", "scroll", "old"], "#B45309"),
    ("Medieval Castle Fortress Fog", ["castle", "fortress", "war", "siege", "medieval", "king", "stone"], "#57534E"),
    ("Antique Pocket Watch Gears", ["watch", "gears", "antique", "century", "era", "clockwork", "brass"], "#92400E"),
    ("Archival Newspaper Printing Press", ["newspaper", "press", "printing", "archive", "headline", "paper", "ink"], "#78716C"),
    ("Sepia Steam Locomotive Railway", ["train", "steam", "locomotive", "industrial", "railway", "tracks", "smoke"], "#44403C"),
    ("Old Library Leather Bookshelves", ["library", "books", "knowledge", "ancient", "manuscript", "reading", "pages"], "#7C2D12"),
    ("Classical Marble Statue Shadow", ["statue", "marble", "philosophy", "stoic", "sculpture", "museum", "classic"], "#D6D3D1"),
    ("Harbor Sailing Ship Horizon", ["ship", "ocean", "trade", "voyage", "expedition", "harbor", "waves"], "#0369A1"),
    ("Bronze Temple Bell Ritual", ["temple", "bell", "heritage", "monument", "carving", "tradition", "india"], "#B91C1C"),
    ("Deep Space Spiral Galaxy", ["galaxy", "space", "cosmos", "stars", "nebula", "universe", "astronomy"], "#312E81"),
    ("Blue Planet Earth Orbit", ["planet", "earth", "orbit", "satellite", "horizon", "astronaut", "nasa"], "#1D4ED8"),
    ("Microscope Glass Slide Cells", ["microscope", "cells", "biology", "laboratory", "science", "medical", "lens"], "#06B6D4"),
    ("Glowing Neural Network Fiber", ["neural", "brain", "synapse", "network", "optic", "fiber", "signal"], "#8B5CF6"),
    ("Laboratory Pipette Blue Liquid", ["chemistry", "beaker", "pipette", "experiment", "research", "liquid", "lab"], "#0EA5E9"),
    ("DNA Double Helix Visualization", ["dna", "genetics", "helix", "molecule", "evolution", "protein", "code"], "#EC4899"),
    ("Solar Eclipse Corona Ring", ["sun", "solar", "eclipse", "astronomy", "physics", "light", "energy"], "#F97316"),
    ("Radio Telescope Dish Night", ["telescope", "observatory", "signal", "stars", "antenna", "sky", "search"], "#1E3A8A"),
    ("Quantum Laser Prism Beam", ["laser", "quantum", "prism", "optics", "photon", "physics", "spectrum"], "#14B8A6"),
    ("Volcanic Lava Glowing Magma", ["volcano", "lava", "geology", "magma", "fire", "heat", "crust"], "#DC2626"),
    ("Developer Typing Code Terminal", ["code", "programming", "developer", "keyboard", "laptop", "python", "software"], "#0F172A"),
    ("Data Center Server Racks", ["server", "datacenter", "cloud", "hardware", "racks", "led", "network"], "#0284C7"),
    ("Silicon Microchip Wafer Macro", ["microchip", "silicon", "processor", "cpu", "gpu", "circuit", "chip"], "#059669"),
    ("Robotic Arm Factory Assembly", ["robot", "automation", "engineering", "factory", "machine", "arm", "ai"], "#64748B"),
    ("Cybersecurity Padlock Matrix Screen", ["security", "encryption", "hacker", "password", "digital", "cyber", "lock"], "#16A34A"),
    ("Smartphone App Interface Hands", ["smartphone", "mobile", "screen", "scrolling", "startup", "social", "app"], "#4F46E5"),
    ("Printed Circuit Board Soldering", ["electronics", "pcb", "solder", "copper", "motherboard", "sensor", "tech"], "#15803D"),
    ("Fiber Optic Cables Rack", ["ethernet", "bandwidth", "internet", "cables", "router", "switch", "cloud"], "#2563EB"),
    ("Crime Scene Rainy Alleyway", ["alley", "rain", "noir", "detective", "night", "streetlamp", "shadow"], "#18181B"),
    ("Case File Folder Evidence", ["evidence", "folder", "confidential", "document", "investigation", "crime", "clue"], "#7F1D1D"),
    ("Magnifying Glass Fingerprint Card", ["fingerprint", "forensic", "magnifying", "mystery", "suspect", "clue", "glass"], "#3F3F46"),
    ("Courtroom Wooden Gavel Desk", ["gavel", "court", "judge", "law", "verdict", "trial", "legal"], "#713F12"),
    ("Police Flashing Lights Wet Road", ["siren", "police", "emergency", "asphalt", "reflection", "crime", "night"], "#1E40AF"),
    ("Red String Investigation Board", ["board", "pins", "photos", "conspiracy", "unsolved", "timeline", "detective"], "#991B1B"),
    ("Runner Sprinting Sunrise Track", ["runner", "sprint", "athlete", "discipline", "training", "morning", "habit"], "#EA580C"),
    ("Climber Reaching Mountain Summit", ["mountain", "summit", "peak", "climb", "goal", "ambition", "victory"], "#0284C7"),
    ("Blacksmith Hammering Glowing Steel", ["blacksmith", "anvil", "sparks", "forge", "hard", "work", "steel"], "#C2410C"),
    ("Chess King Wooden Board", ["chess", "strategy", "king", "move", "mindset", "decision", "focus"], "#52525B"),
    ("Gym Barbell Chalk Grip", ["barbell", "strength", "workout", "fitness", "effort", "weights", "focus"], "#27272A"),
    ("Journal Fountain Pen Morning", ["journal", "writing", "pen", "planning", "goals", "routine", "notebook"], "#9A3412"),
    ("Misty Pine Forest Canopy", ["forest", "trees", "pine", "mist", "nature", "calm", "wilderness"], "#166534"),
    ("Ocean Waves Crashing Cliffs", ["ocean", "waves", "coast", "water", "cliffs", "tide", "sea"], "#075985"),
    ("Waterfall Mossy Canyon Rocks", ["waterfall", "stream", "river", "moss", "zen", "fresh", "nature"], "#0D9488"),
    ("Golden Wheat Field Wind", ["wheat", "field", "sunset", "harvest", "wind", "agriculture", "rural"], "#D97706"),
    ("Desert Sand Dunes Ridges", ["desert", "dunes", "sand", "arid", "horizon", "sunlight", "wind"], "#B45309"),
    ("Snowy Alpine Peaks Clouds", ["snow", "alps", "glacier", "winter", "cold", "mountain", "clouds"], "#E2E8F0"),
    ("Busy Crosswalk Commuters Timelapse", ["crowd", "commuters", "city", "pedestrians", "street", "urban", "rush"], "#334155"),
    ("Highway Headlights Night Traffic", ["highway", "traffic", "cars", "trails", "transport", "speed", "city"], "#B91C1C"),
    ("Coffee Espresso Pouring Crema", ["coffee", "espresso", "cafe", "morning", "cup", "routine", "warm"], "#451A03"),
    ("Compass Resting Mossy Stone", ["direction", "purpose", "path", "journey", "guide", "north", "explore"], "#365314"),
]

FAKE_CREATORS: tuple[str, ...] = (
    "Studio Kaido", "Aarav Lens", "Mira Frames", "Kiran Cinema", "Nadia Optics", "Vikram Motion", "Elena Visuals", "Rohan Stock"
)


def materialize_fake_media(media_dir: Path, item_idx: int, kind: MediaKind, orientation: OrientationKind, hex_color: str) -> Path:
    """Generate a tiny valid MP4 or PNG on disk via FFmpeg lavfi if not already cached."""
    media_dir.mkdir(parents=True, exist_ok=True)
    ext = "mp4" if kind == "video" else "png"
    out_path = media_dir / f"fake_{item_idx:03d}_{kind}_{orientation}.{ext}"
    if out_path.is_file() and out_path.stat().st_size > 128:
        return out_path

    # Use crisp HD metadata-matching canvas at tiny bitrate/ultrafast preset
    if orientation == "portrait":
        w, h = (720, 1280) if kind == "video" else (1080, 1920)
    elif orientation == "square":
        w, h = (720, 720) if kind == "video" else (1200, 1200)
    else:
        w, h = (1280, 720) if kind == "video" else (1920, 1080)

    c_hex = hex_color.lstrip("#")
    # Build an 8x8 deterministic tile pattern unique to item_idx so every fake item has a unique 64-bit dHash & zero CPU overhead!
    boxes = [f"drawbox=x={((item_idx + k * 3) % 8) * (w // 8)}:y={((item_idx * 2 + k * 5) % 8) * (h // 8)}:w={w // 7}:h={h // 7}:color={'white@0.85' if k % 2 == 0 else 'black@0.75'}:t=fill" for k in range(6)]
    vf = ",".join(boxes)

    if kind == "video":
        dur = 4.5 + (item_idx % 5) * 1.2
        run_ffmpeg(
            [
                "-y", "-f", "lavfi", "-i", f"color=c=0x{c_hex}:s={w}x{h}:r=30:d={dur:.2f}",
                "-vf", vf, "-c:v", "libx264", "-preset", "ultrafast", "-crf", "33", "-pix_fmt", "yuv420p", str(out_path),
            ]
        )
    else:
        run_ffmpeg(
            ["-y", "-f", "lavfi", "-i", f"color=c=0x{c_hex}:s={w}x{h}:d=0.1", "-vf", vf, "-frames:v", "1", str(out_path)]
        )
    return out_path


class FakeAssetSource(AssetSource):
    """60-candidate deterministic offline catalog backed by tiny local FFmpeg lavfi files."""

    def __init__(self, media_dir: Path | str | None = None, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.media_dir = Path(media_dir).expanduser().resolve() if media_dir else (Path.cwd() / ".fake_hunt_media")

    def capabilities(self) -> SourceCapabilities:
        return next(s for s in BUILTIN_SOURCE_SPECS if s.source_id == "fake")

    async def search(
        self,
        query: str,
        kind: MediaKind = "video",
        orientation: OrientationKind | None = None,
        min_duration: float = 0.0,
        min_size: tuple[int, int] = (0, 0),
        per_page: int = 12,
    ) -> list[Candidate]:
        if kind not in ("video", "image"):
            return []
        target_orient: OrientationKind = orientation or "portrait"
        q_tokens = {t.lower() for t in query.replace(",", " ").split() if len(t) >= 2}

        scored_indices: list[tuple[int, int]] = []
        for idx, (title, tags, _) in enumerate(FAKE_SUBJECTS):
            hay = set(tags) | {w.lower() for w in title.split()}
            overlap = len(q_tokens & hay)
            scored_indices.append((overlap, idx))

        # Sort by lexical overlap descending, then deterministic index so any query always returns predictable candidates
        scored_indices.sort(key=lambda pair: (-pair[0], pair[1]))
        chosen = [idx for _, idx in scored_indices[: max(1, min(per_page, 60))]]

        lic_cc0 = normalize_license("CC0 1.0", "https://creativecommons.org/publicdomain/zero/1.0/", source="fake")
        lic_ccby = normalize_license("CC BY 4.0", "https://creativecommons.org/licenses/by/4.0/", source="fake")

        results: list[Candidate] = []
        for idx in chosen:
            title, tags, hex_col = FAKE_SUBJECTS[idx]
            author = FAKE_CREATORS[idx % len(FAKE_CREATORS)]
            lic = lic_cc0 if idx % 3 != 0 else lic_ccby
            dur = round(4.5 + (idx % 5) * 1.2, 2) if kind == "video" else 0.0
            if kind == "video" and dur + 0.01 < min_duration * 0.65:
                dur = max(dur, round(min_duration + 1.0, 2))
            if target_orient == "portrait":
                w, h = (1080, 1920) if kind == "image" else (720, 1280)
            elif target_orient == "square":
                w, h = (1200, 1200) if kind == "image" else (720, 720)
            else:
                w, h = (1920, 1080) if kind == "image" else (1280, 720)

            uri = f"fake://{idx:03d}/{kind}/{target_orient}/{hex_col.lstrip('#')}/{dur:.2f}"
            mime = "video/mp4" if kind == "video" else "image/png"
            results.append(
                Candidate(
                    source="fake",
                    source_id=f"fake_{idx:03d}_{kind}",
                    kind=kind,
                    page_url=f"https://example.org/fake/{idx:03d}",
                    title=title,
                    tags=list(tags),
                    description=f"Synthetic offline {kind} asset depicting {title.lower()} ({', '.join(tags[:4])}).",
                    author=author,
                    author_url=f"https://example.org/creators/{author.lower().replace(' ', '-')}",
                    duration=dur,
                    width=w,
                    height=h,
                    fps=30.0 if kind == "video" else 0.0,
                    orientation=target_orient,
                    renditions=[Rendition(url=uri, width=w, height=h, fps=30.0 if kind == "video" else 0.0, mime=mime, quality="hd")],
                    preview_url=uri,
                    license=lic,
                    raw_ref={"fake_index": idx, "hex_color": hex_col},
                )
            )
        return self.filter_by_policy(results)

    async def resolve(self, candidate: Candidate) -> Candidate:
        """Materialize the tiny lavfi media file onto local disk right before download/probe."""
        idx = int(candidate.raw_ref.get("fake_index", 0))
        hex_col = str(candidate.raw_ref.get("hex_color") or "#334155")
        local_file = materialize_fake_media(self.media_dir, idx, candidate.kind, candidate.orientation, hex_col)
        file_uri = local_file.as_uri()
        updated_rends = [r.model_copy(update={"url": file_uri, "width": local_file.stat().st_size and r.width}) for r in candidate.renditions]
        return candidate.model_copy(update={"renditions": updated_rends, "preview_url": file_uri, "preview_local_path": str(local_file)})
