from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field


Serie = Literal["A+", "A-", "R+", "R-"]


class RegionEntryParam(BaseModel):
    profile: str
    weight: float = Field(ge=0.0)


class RegionMixParam(BaseModel):
    """Inline region mix passed in a generate request.

    Used as alternative to (or together with) the `region` lookup name.
    When both are provided, `region_mix` wins.
    """

    name: Optional[str] = None
    description: Optional[str] = None
    entries: list[RegionEntryParam]
    prosumer_share: float = Field(0.0, ge=0.0, le=1.0)
    prosumer_kwh_per_day: float = Field(20.0, ge=0.0)


class StationConstraint(BaseModel):
    """Per-station MW constraints applied after generation."""
    min_mw: Optional[float] = Field(None, ge=0.0)
    max_mw: Optional[float] = Field(None, ge=0.0)
    force_max: bool = Field(False, description="If true, scale generated data so peaks hug max_mw and mean lands around 85% of max_mw (overrides min_mw)")


class GeneratorParams(BaseModel):
    """Tweakable knobs for a generation run."""

    locations: int = Field(1, ge=1, le=10000, description="Number of distinct LOCATIONIDs")
    start: datetime
    end: datetime
    interval_minutes: int = Field(60, description="60 for energy, 10 or 60 for voltage")
    profile: str = Field("household", description="Built-in or trained profile name (ignored if region/region_mix is set)")
    region: Optional[str] = Field(None, description="Named region from the region store (overrides profile)")
    region_mix: Optional[RegionMixParam] = Field(None, description="Inline custom region mix (overrides region and profile)")

    station_ids: Optional[list[str]] = Field(None, description="If set, generate mpid distributed across these NEMO station IDs (third source mode)")
    mpid_per_station: int = Field(100, ge=1, description="Mpid generated per selected station")
    mpid_prefix: str = Field("707057500", description="Prefix used to mint synthetic 18-digit mpid")
    station_constraints: Optional[dict[str, StationConstraint]] = Field(
        None,
        description="Per-station MW min/max constraints; net load is scaled and clipped to fit",
    )

    energy_format: Literal["long", "elhub"] = Field(
        "long",
        description="Output schema for energy data. 'long' = canonical SERIE-rows. 'elhub' = wide AMS schema with mpid/timestamp(UTC)/forbruk_kwh/reaktivt_kvarh/kvalitet/kilde/mrid_stasjon.",
    )

    seed: Optional[int] = None

    base_kwh_per_day: Optional[float] = Field(
        None, description="Override profile's daily mean (kWh/day per location)"
    )
    production_ratio: float = Field(
        0.0, ge=0.0, le=2.0,
        description="Ratio of production capacity to consumption. 0=pure consumer, 1=net-zero on annual basis, >1=net producer",
    )
    noise_sigma: Optional[float] = Field(None, ge=0.0, le=1.0)

    outages: float = Field(2.0, ge=0.0, description="Expected number of outages per location over the selected period (Poisson mean)")
    outage_duration_minutes_mean: float = Field(30.0, ge=1.0)
    overvoltage_events: float = Field(5.0, ge=0.0, description="Expected number of overvoltage events per location over the selected period")
    undervoltage_events: float = Field(5.0, ge=0.0, description="Expected number of undervoltage events per location over the selected period")
    voltage_nominal: float = Field(230.0, description="Nominal phase voltage")
    phase_imbalance_pct: float = Field(0.8, ge=0.0, le=10.0)


class EnergyRow(BaseModel):
    LOCATIONID: str
    TIME: datetime
    SERIE: Serie
    READING: float
    VOLUME: float


class VoltageRow(BaseModel):
    LOCATIONID: str
    TIME: datetime
    L1_MIN: float
    L1_AVG: float
    L1_MAX: float
    L2_MIN: float
    L2_AVG: float
    L2_MAX: float
    L3_MIN: float
    L3_AVG: float
    L3_MAX: float
    SYMMETRY: float


class ProfileInfo(BaseModel):
    name: str
    source: Literal["builtin", "trained"]
    description: str
    base_kwh_per_day: float
    has_production: bool


class RegionInfo(BaseModel):
    name: str
    source: Literal["builtin", "custom"]
    description: str
    entries: list[RegionEntryParam]
    prosumer_share: float
    prosumer_kwh_per_day: float


class TrainResult(BaseModel):
    name: str
    rows_seen: int
    locations_seen: int
    base_kwh_per_day: float
    voltage_nominal: float
    outage_rate_per_day: float


class HourlyPoint(BaseModel):
    """One hour of the mean A+ day-profile, synthetic vs reference."""

    hour: int
    synth: float
    real: float


class DistBin(BaseModel):
    """One histogram bin (shared edges) with normalized density for both datasets."""

    bin: float
    synth: float
    real: float


class ValidationResult(BaseModel):
    """Distribution similarity between a synthetic and a reference dataset."""

    energy_ks_stat: float
    energy_ks_pvalue: float
    voltage_ks_stat: Optional[float]
    voltage_ks_pvalue: Optional[float]
    hourly_profile_correlation: float
    notes: list[str] = []
    # Charting payloads — overlay synthetic vs reference visually.
    hourly_profile: list[HourlyPoint] = []
    energy_distribution: list[DistBin] = []
    voltage_distribution: list[DistBin] = []
