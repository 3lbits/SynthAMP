from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Optional


@dataclass
class RegionEntry:
    profile: str
    weight: float


@dataclass
class RegionMix:
    """A weighted mix of profiles describing a heterogeneous area.

    Each location drawn from this region is assigned a profile by sampling
    the entries proportional to their weight. Additionally `prosumer_share`
    of the locations gets solar production added on top regardless of profile.
    """

    name: str
    description: str
    source: str  # "builtin" or "custom"
    entries: list[RegionEntry] = field(default_factory=list)
    prosumer_share: float = 0.0
    prosumer_kwh_per_day: float = 20.0

    def normalized_weights(self) -> list[float]:
        total = sum(e.weight for e in self.entries)
        if total <= 0:
            return [1.0 / max(len(self.entries), 1)] * len(self.entries)
        return [e.weight / total for e in self.entries]

    def to_dict(self) -> dict:
        d = asdict(self)
        d["entries"] = [asdict(e) for e in self.entries]
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "RegionMix":
        entries = [RegionEntry(**e) for e in d.get("entries", [])]
        return cls(
            name=d["name"],
            description=d["description"],
            source=d["source"],
            entries=entries,
            prosumer_share=d.get("prosumer_share", 0.0),
            prosumer_kwh_per_day=d.get("prosumer_kwh_per_day", 20.0),
        )


class RegionStore:
    def __init__(self, data_dir: Path):
        self.data_dir = data_dir
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self._builtins: dict[str, RegionMix] = {r.name: r for r in _builtin_regions()}

    def list(self) -> list[RegionMix]:
        items = list(self._builtins.values())
        for path in sorted(self.data_dir.glob("*.json")):
            try:
                items.append(self._load(path))
            except Exception:
                continue
        return items

    def get(self, name: str) -> RegionMix:
        if name in self._builtins:
            return self._builtins[name]
        path = self.data_dir / f"{name}.json"
        if path.exists():
            return self._load(path)
        raise KeyError(f"unknown region: {name}")

    def save_custom(self, region: RegionMix) -> Path:
        if region.name in self._builtins:
            raise ValueError(f"name '{region.name}' is reserved for a builtin region")
        if region.source != "custom":
            region.source = "custom"
        path = self.data_dir / f"{region.name}.json"
        path.write_text(json.dumps(region.to_dict(), indent=2))
        return path

    def delete(self, name: str) -> None:
        if name in self._builtins:
            raise ValueError("cannot delete builtin region")
        (self.data_dir / f"{name}.json").unlink(missing_ok=True)

    def _load(self, path: Path) -> RegionMix:
        return RegionMix.from_dict(json.loads(path.read_text()))


def _builtin_regions() -> list[RegionMix]:
    return [
        RegionMix(
            name="urban_norge",
            description="Tett bebodd by — varmepumpe dominerer, lite hytte, noen små næringsbygg",
            source="builtin",
            entries=[
                RegionEntry("household_heatpump", 0.50),
                RegionEntry("household", 0.30),
                RegionEntry("industry_small", 0.15),
                RegionEntry("prosumer_solar", 0.05),
            ],
            prosumer_share=0.08,
            prosumer_kwh_per_day=18.0,
        ),
        RegionMix(
            name="rural_norge",
            description="Spredt bebyggelse — panelovn-hus + endel hytter + småbruk",
            source="builtin",
            entries=[
                RegionEntry("household", 0.45),
                RegionEntry("cabin", 0.25),
                RegionEntry("household_heatpump", 0.15),
                RegionEntry("industry_small", 0.10),
                RegionEntry("prosumer_solar", 0.05),
            ],
            prosumer_share=0.04,
            prosumer_kwh_per_day=22.0,
        ),
        RegionMix(
            name="hyttegrend",
            description="Fritidsboliger dominerer — helg- og høytidsspisser",
            source="builtin",
            entries=[
                RegionEntry("cabin", 0.80),
                RegionEntry("household", 0.15),
                RegionEntry("prosumer_solar", 0.05),
            ],
            prosumer_share=0.10,
            prosumer_kwh_per_day=15.0,
        ),
        RegionMix(
            name="industriomraade",
            description="Industriområde — kontinuerlig produksjon + småindustri, få boliger",
            source="builtin",
            entries=[
                RegionEntry("industry_continuous", 0.30),
                RegionEntry("industry_small", 0.60),
                RegionEntry("household", 0.10),
            ],
            prosumer_share=0.02,
            prosumer_kwh_per_day=80.0,
        ),
        RegionMix(
            name="ny_bydel",
            description="Nyere boligområde — varmepumpe + høy andel solceller, lite industri",
            source="builtin",
            entries=[
                RegionEntry("household_heatpump", 0.65),
                RegionEntry("household", 0.20),
                RegionEntry("prosumer_solar", 0.15),
            ],
            prosumer_share=0.35,
            prosumer_kwh_per_day=25.0,
        ),
        RegionMix(
            name="norge_2024",
            description="Approksimasjon av ElHub Norgesprofilen — typisk fordeling av kundetyper på landsnivå",
            source="builtin",
            entries=[
                RegionEntry("household", 0.50),
                RegionEntry("household_heatpump", 0.20),
                RegionEntry("cabin", 0.15),
                RegionEntry("industry_small", 0.10),
                RegionEntry("prosumer_solar", 0.03),
                RegionEntry("industry_continuous", 0.02),
            ],
            prosumer_share=0.08,
            prosumer_kwh_per_day=18.0,
        ),
    ]


_region_store: Optional[RegionStore] = None


def get_region_store(data_dir: Optional[Path | str] = None) -> RegionStore:
    global _region_store
    if _region_store is None or data_dir is not None:
        if data_dir is not None:
            path = Path(data_dir)
        else:
            env = os.environ.get("SYNTHAMP_DATA_DIR")
            path = Path(env) / "regions" if env else Path("/data/regions")
        _region_store = RegionStore(path)
    return _region_store
