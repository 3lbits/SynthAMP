"""Norwegian price zone classification (NO1-NO5).

NVE-defined elspot/elprisområder. Coverage based on fylke; lat/lon fallback
for stations without a fylke tag (CIM data outside Norway gets None).
"""
from __future__ import annotations

from typing import Optional


ZONE_LABELS = {
    "NO1": "NO1 — Oslo / Øst-Norge",
    "NO2": "NO2 — Kristiansand / Sør-Norge",
    "NO3": "NO3 — Trondheim / Midt-Norge",
    "NO4": "NO4 — Tromsø / Nord-Norge",
    "NO5": "NO5 — Bergen / Vest-Norge",
}


FYLKE_TO_ZONE: dict[str, str] = {
    # NO1 — Sør-Øst
    "Oslo": "NO1",
    "Akershus": "NO1",
    "Innlandet": "NO1",
    "Hedmark": "NO1",
    "Oppland": "NO1",
    "Buskerud": "NO1",
    "Viken": "NO1",
    "Østfold": "NO1",

    # NO2 — Sør
    "Agder": "NO2",
    "Aust-Agder": "NO2",
    "Vest-Agder": "NO2",
    "Rogaland": "NO2",
    "Vestfold": "NO2",
    "Telemark": "NO2",
    "Vestfold og Telemark": "NO2",

    # NO3 — Midt-Norge
    "Trøndelag": "NO3",
    "Sør-Trøndelag": "NO3",
    "Nord-Trøndelag": "NO3",
    "Møre og Romsdal": "NO3",

    # NO4 — Nord-Norge
    "Nordland": "NO4",
    "Troms": "NO4",
    "Finnmark": "NO4",
    "Troms og Finnmark": "NO4",

    # NO5 — Vest-Norge
    "Vestland": "NO5",
    "Hordaland": "NO5",
    "Sogn og Fjordane": "NO5",
}


def _zone_from_coords(lat: Optional[float], lon: Optional[float]) -> Optional[str]:
    """Rough lat/lon classification when fylke isn't available."""
    if lat is None or lon is None:
        return None
    if not (57.5 <= lat <= 71.5 and -1 <= lon <= 32):
        return None  # outside Norway proper

    if lat >= 66.5:
        return "NO4"
    if lat >= 64.0:
        return "NO3"
    if lat >= 62.5:
        return "NO5" if lon < 8.5 else "NO3"
    if lat >= 60.0:
        return "NO5" if lon < 7.5 else "NO1"
    return "NO2" if lon < 9.0 else "NO1"


def classify_zone(nuk: Optional[str], lat: Optional[float], lon: Optional[float]) -> Optional[str]:
    """Return NO1-NO5 or None. Prefers fylke lookup; falls back to coordinates."""
    if nuk and nuk in FYLKE_TO_ZONE:
        return FYLKE_TO_ZONE[nuk]
    return _zone_from_coords(lat, lon)
