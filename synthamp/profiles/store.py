from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Optional


@dataclass
class Profile:
    """Statistical profile describing a meter group's consumption + voltage behavior."""

    name: str
    description: str
    source: str  # "builtin" or "trained"

    base_kwh_per_day: float
    hourly_shape: list[float]  # length 24, sums to 1
    weekday_factors: list[float]  # length 7 (Mon..Sun), centered around 1
    monthly_factors: list[float]  # length 12, centered around 1
    noise_sigma: float = 0.15
    # Dispersion of the multiplicative lognormal noise, in log-space: std of log(actual/expected).
    # Real consumption is right-skewed (mostly low, occasional spikes); a lognormal factor
    # reproduces that while preserving the mean. None → derived from noise_sigma at generation
    # time, so builtin/old profiles keep working without retraining.
    noise_log_sigma: Optional[float] = None

    reactive_ratio: float = 0.25  # R+ / A+
    has_production: bool = False
    production_kwh_per_day: float = 0.0
    solar_peak_hour: float = 12.0
    solar_sigma_h: float = 3.0

    voltage_nominal: float = 230.0
    voltage_std: float = 2.5
    voltage_load_drop: float = 6.0  # V per kW of intra-hour load
    phase_imbalance_pct: float = 0.8

    outage_rate_per_day: float = 0.005
    over_voltage_rate_per_day: float = 0.014
    under_voltage_rate_per_day: float = 0.014

    production_model: str = "solar"  # "solar" (diurnal bell curve) or "constant" (flat 24/7)
    production_monthly_factors: Optional[list[float]] = None  # length 12; overrides model default

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Profile":
        return cls(**d)


class ProfileStore:
    """Holds builtin + trained profiles. Trained profiles are persisted as JSON."""

    def __init__(self, data_dir: Path):
        self.data_dir = data_dir
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self._builtins: dict[str, Profile] = {p.name: p for p in _builtin_profiles()}

    def list(self) -> list[Profile]:
        items = list(self._builtins.values())
        for path in sorted(self.data_dir.glob("*.json")):
            try:
                items.append(self._load(path))
            except Exception:
                continue
        return items

    def get(self, name: str) -> Profile:
        if name in self._builtins:
            return self._builtins[name]
        path = self.data_dir / f"{name}.json"
        if path.exists():
            return self._load(path)
        raise KeyError(f"unknown profile: {name}")

    def save_trained(self, profile: Profile) -> Path:
        if profile.source != "trained":
            raise ValueError("only trained profiles are persisted")
        path = self.data_dir / f"{profile.name}.json"
        path.write_text(json.dumps(profile.to_dict(), indent=2))
        return path

    def delete(self, name: str) -> None:
        if name in self._builtins:
            raise ValueError("cannot delete builtin profile")
        (self.data_dir / f"{name}.json").unlink(missing_ok=True)

    def _load(self, path: Path) -> Profile:
        return Profile.from_dict(json.loads(path.read_text()))


_household_hourly = [
    0.018, 0.015, 0.014, 0.014, 0.016, 0.022,
    0.038, 0.060, 0.065, 0.055, 0.045, 0.040,
    0.038, 0.038, 0.040, 0.045, 0.060, 0.078,
    0.085, 0.075, 0.062, 0.050, 0.035, 0.025,
]
_industry_hourly = [
    0.020, 0.020, 0.020, 0.020, 0.020, 0.025,
    0.035, 0.055, 0.065, 0.068, 0.068, 0.065,
    0.060, 0.066, 0.066, 0.062, 0.055, 0.045,
    0.035, 0.028, 0.025, 0.022, 0.020, 0.020,
]
_cabin_hourly = [
    0.020, 0.018, 0.017, 0.017, 0.018, 0.022,
    0.032, 0.045, 0.050, 0.048, 0.045, 0.045,
    0.045, 0.045, 0.045, 0.048, 0.055, 0.062,
    0.065, 0.058, 0.048, 0.038, 0.028, 0.022,
]


def _norm(xs: list[float]) -> list[float]:
    s = sum(xs)
    return [x / s for x in xs]


def _builtin_profiles() -> list[Profile]:
    return [
        Profile(
            name="household",
            description="Norsk husholdning, panelovn-dominert (~16 000 kWh/år)",
            source="builtin",
            base_kwh_per_day=44.0,
            hourly_shape=_norm(_household_hourly),
            weekday_factors=[1.00, 1.00, 1.00, 1.00, 1.05, 1.10, 1.08],
            monthly_factors=[1.60, 1.50, 1.30, 1.00, 0.80, 0.60, 0.55, 0.60, 0.75, 1.00, 1.30, 1.55],
            noise_sigma=0.20,
            reactive_ratio=0.22,
            voltage_load_drop=4.5,
        ),
        Profile(
            name="household_heatpump",
            description="Husholdning med varmepumpe — flatere døgnkurve, lavere vintertopp",
            source="builtin",
            base_kwh_per_day=32.0,
            hourly_shape=_norm(_household_hourly),
            weekday_factors=[1.00, 1.00, 1.00, 1.00, 1.05, 1.10, 1.08],
            monthly_factors=[1.40, 1.32, 1.18, 0.95, 0.85, 0.72, 0.70, 0.72, 0.85, 1.00, 1.20, 1.38],
            noise_sigma=0.18,
            reactive_ratio=0.28,
            voltage_load_drop=4.0,
        ),
        Profile(
            name="cabin",
            description="Fritidsbolig — låg grunnlast, helg- og høytidsspisser",
            source="builtin",
            base_kwh_per_day=12.0,
            hourly_shape=_norm(_cabin_hourly),
            weekday_factors=[0.70, 0.60, 0.60, 0.70, 1.40, 1.80, 1.60],
            monthly_factors=[1.45, 1.40, 1.30, 1.00, 0.80, 0.85, 0.95, 0.85, 0.80, 0.95, 1.20, 1.50],
            noise_sigma=0.35,
            reactive_ratio=0.20,
            voltage_load_drop=3.5,
        ),
        Profile(
            name="industry_small",
            description="Mindre næringskunde, arbeidstid 07-17, låg helg",
            source="builtin",
            base_kwh_per_day=180.0,
            hourly_shape=_norm(_industry_hourly),
            weekday_factors=[1.10, 1.10, 1.10, 1.10, 1.05, 0.55, 0.45],
            monthly_factors=[1.10, 1.10, 1.05, 1.00, 0.95, 0.90, 0.70, 0.85, 1.00, 1.05, 1.10, 1.10],
            noise_sigma=0.12,
            reactive_ratio=0.40,
            voltage_load_drop=6.5,
            voltage_std=3.2,
        ),
        Profile(
            name="industry_continuous",
            description="Kontinuerlig produksjon, lite døgnvariasjon",
            source="builtin",
            base_kwh_per_day=1200.0,
            hourly_shape=[1 / 24] * 24,
            weekday_factors=[1.00] * 7,
            monthly_factors=[1.05, 1.05, 1.02, 1.00, 1.00, 0.95, 0.85, 0.90, 1.00, 1.02, 1.05, 1.05],
            noise_sigma=0.08,
            reactive_ratio=0.50,
            voltage_load_drop=8.0,
            voltage_std=4.0,
            phase_imbalance_pct=1.2,
        ),
        Profile(
            name="prosumer_solar",
            description="Husholdning + solcelle ~7 kWp",
            source="builtin",
            base_kwh_per_day=44.0,
            hourly_shape=_norm(_household_hourly),
            weekday_factors=[1.00, 1.00, 1.00, 1.00, 1.05, 1.10, 1.08],
            monthly_factors=[1.60, 1.50, 1.30, 1.00, 0.80, 0.60, 0.55, 0.60, 0.75, 1.00, 1.30, 1.55],
            noise_sigma=0.20,
            reactive_ratio=0.22,
            has_production=True,
            production_kwh_per_day=20.0,
            voltage_load_drop=4.5,
            over_voltage_rate_per_day=0.04,
        ),
        Profile(
            name="solar_park",
            description="Solpark / kommersiell solcelle (~40 kWp) — ren produksjon, minimal egenlast",
            source="builtin",
            base_kwh_per_day=3.0,
            hourly_shape=[1.0 / 24] * 24,
            weekday_factors=[1.0] * 7,
            monthly_factors=[1.15, 1.10, 1.05, 1.00, 0.95, 0.90, 0.85, 0.90, 0.95, 1.00, 1.10, 1.15],
            noise_sigma=0.10,
            reactive_ratio=0.05,
            has_production=True,
            production_kwh_per_day=120.0,
            voltage_load_drop=2.5,
            voltage_std=2.0,
            phase_imbalance_pct=0.5,
            over_voltage_rate_per_day=0.05,
        ),
        Profile(
            name="hydro_small",
            description="Småkraftverk (~1 MW elveelektrisk) — vårflom-peak, lav vintertørke, kjører 24/7",
            source="builtin",
            base_kwh_per_day=5.0,
            hourly_shape=[1.0 / 24] * 24,
            weekday_factors=[1.0] * 7,
            monthly_factors=[1.05, 1.05, 1.00, 0.95, 0.95, 0.95, 0.95, 0.95, 0.95, 1.00, 1.05, 1.05],
            noise_sigma=0.08,
            reactive_ratio=0.08,
            has_production=True,
            production_kwh_per_day=8000.0,
            production_model="constant",
            production_monthly_factors=[0.50, 0.40, 0.55, 1.30, 1.95, 1.70, 1.10, 0.90, 1.00, 1.20, 0.85, 0.55],
            voltage_load_drop=2.0,
            voltage_std=2.5,
            phase_imbalance_pct=0.6,
            over_voltage_rate_per_day=0.03,
        ),
    ]


_store_singleton: Optional[ProfileStore] = None


def get_store(data_dir: Optional[Path | str] = None) -> ProfileStore:
    import os
    global _store_singleton
    if _store_singleton is None or data_dir is not None:
        if data_dir is not None:
            path = Path(data_dir)
        else:
            env = os.environ.get("SYNTHAMP_DATA_DIR")
            path = Path(env) / "profiles" if env else Path("/data/profiles")
        _store_singleton = ProfileStore(path)
    return _store_singleton
