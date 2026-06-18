from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from typing import Optional, Union


@dataclass
class Station:
    id: str
    name: str
    type: str = ""  # CIM substationKind: "power", "transformer", ...
    nominal_kv: float = 0.0
    primary_kv: Optional[float] = None
    installed_capacity_mw: float = 0.0
    nuk: Optional[str] = None  # populated from county/municipality
    parent_id: Optional[str] = None  # CIM has flat substations — typically None
    idriftsatt: Optional[str] = None
    lat: Optional[float] = None
    lon: Optional[float] = None

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class MaalepunktMapping:
    mpid: str
    station_id: str
    valid_from: Optional[str] = None
    valid_to: Optional[str] = None
    anleggstype: Optional[str] = None

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class NemoModel:
    stations: list[Station] = field(default_factory=list)
    mappings: list[MaalepunktMapping] = field(default_factory=list)
    source_filename: Optional[str] = None

    def to_dict(self) -> dict:
        return {
            "stations": [s.to_dict() for s in self.stations],
            "mappings": [m.to_dict() for m in self.mappings],
            "source_filename": self.source_filename,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "NemoModel":
        return cls(
            stations=[Station(**s) for s in d.get("stations", [])],
            mappings=[MaalepunktMapping(**m) for m in d.get("mappings", [])],
            source_filename=d.get("source_filename"),
        )

    def stations_by_id(self) -> dict[str, Station]:
        return {s.id: s for s in self.stations}


def parse_nemo(data: Union[str, bytes], source_filename: Optional[str] = None) -> NemoModel:
    """Parse a CIM/IEC 61970 JSON-LD NEMO document.

    Looks for `cim:Substation` entities and resolves coordinates via
    `elb:SubstationPart` → `cim:Location` → `cim:PositionPoint`.
    """
    text = data.decode("utf-8", errors="replace") if isinstance(data, bytes) else data
    doc = json.loads(text)

    graph = doc.get("@graph") if isinstance(doc, dict) and "@graph" in doc else doc
    if not isinstance(graph, list):
        graph = [graph]

    by_id: dict[str, dict] = {
        n["@id"]: n for n in graph if isinstance(n, dict) and "@id" in n
    }

    part_loc_by_sub: dict[str, str] = {}
    for n in graph:
        if not isinstance(n, dict):
            continue
        if not _has_type(n, "elb:SubstationPart"):
            continue
        sub_id = n.get("elb:SubstationPart.Substation")
        loc_id = n.get("cim:PowerSystemResource.Location")
        if sub_id and loc_id and sub_id not in part_loc_by_sub:
            part_loc_by_sub[sub_id] = loc_id

    stations: list[Station] = []
    for n in graph:
        if not isinstance(n, dict) or not _has_type(n, "cim:Substation"):
            continue
        sub_id = n["@id"]
        name = n.get("cim:IdentifiedObject.name") or sub_id

        kind = n.get("elb:Substation.substationKind")
        if isinstance(kind, list):
            kind = kind[0] if kind else ""
        elif not isinstance(kind, str):
            kind = ""

        lat: Optional[float] = None
        lon: Optional[float] = None
        nuk: Optional[str] = None
        loc_id = part_loc_by_sub.get(sub_id)
        if loc_id:
            loc = by_id.get(loc_id, {})
            nuk = loc.get("nek:Location.county") or loc.get("nek:Location.municipality")
            pp_ref = loc.get("cim:Location.PositionPoints")
            pp_ids = pp_ref if isinstance(pp_ref, list) else ([pp_ref] if pp_ref else [])
            if pp_ids:
                pp = by_id.get(pp_ids[0], {})
                lon = _to_float(pp.get("cim:PositionPoint.xPosition"))
                lat = _to_float(pp.get("cim:PositionPoint.yPosition"))

        stations.append(Station(
            id=_short_id(sub_id),
            name=name,
            type=kind,
            nuk=nuk,
            lat=lat,
            lon=lon,
        ))

    return NemoModel(stations=stations, mappings=[], source_filename=source_filename)


def _has_type(n: dict, t: str) -> bool:
    nt = n.get("@type")
    if isinstance(nt, list):
        return t in nt
    return nt == t


def _short_id(uri: str) -> str:
    if "urn:uuid:" in uri:
        return uri.split("urn:uuid:", 1)[1]
    if "#" in uri:
        return uri.rsplit("#", 1)[1]
    if "/" in uri:
        return uri.rsplit("/", 1)[1]
    return uri


def _to_float(v) -> Optional[float]:
    if v is None:
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None
