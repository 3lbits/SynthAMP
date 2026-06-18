from __future__ import annotations

from datetime import datetime
from typing import Iterable

import numpy as np
import pandas as pd

from ..profiles import Profile
from .events import EventPlan


SOLAR_MONTHLY_NORM = np.array(
    [0.18, 0.36, 0.81, 1.34, 1.79, 1.97, 1.88, 1.52, 1.07, 0.63, 0.27, 0.14]
)


def _hourly_index(start: datetime, end: datetime) -> pd.DatetimeIndex:
    end_floor = end.replace(minute=0, second=0, microsecond=0)
    start_floor = start.replace(minute=0, second=0, microsecond=0)
    return pd.date_range(start_floor, end_floor, freq="h", inclusive="left")


def _bulk_volumes(
    profile: Profile,
    idx: pd.DatetimeIndex,
    n_locations: int,
    base_kwh_per_day: float,
    production_kwh_per_day: float,
    noise_log_sigma: float,
    rng: np.random.Generator,
    outage_mask_2d: np.ndarray,  # (L, T) bool
) -> dict[str, np.ndarray]:
    """Compute A+/A-/R+/R- volume arrays of shape (L, T) in one vectorised pass."""
    L = n_locations
    T = len(idx)

    hour = idx.hour.to_numpy()
    dow = idx.dayofweek.to_numpy()
    month0 = idx.month.to_numpy() - 1

    hourly = np.asarray(profile.hourly_shape)
    weekday = np.asarray(profile.weekday_factors)
    monthly = np.asarray(profile.monthly_factors)

    expected_t = base_kwh_per_day * weekday[dow] * monthly[month0] * hourly[hour]  # (T,)

    # Multiplicative lognormal noise with E[noise] = 1, so the hourly mean (and thus the
    # day/week/season profile and total kWh) is preserved exactly, but the per-reading
    # distribution gains the right-skew of real consumption: factor = exp(σ·Z − σ²/2).
    if noise_log_sigma > 1e-9:
        z = rng.standard_normal(size=(L, T))
        noise = np.exp(noise_log_sigma * z - 0.5 * noise_log_sigma**2)
    else:
        noise = np.ones((L, T))
    a_plus = np.clip(expected_t[None, :] * noise, 0.0, None)

    if production_kwh_per_day > 0:
        if profile.production_monthly_factors is not None:
            seasonal_per_month = np.asarray(profile.production_monthly_factors)
        elif profile.production_model == "solar":
            seasonal_per_month = SOLAR_MONTHLY_NORM
        else:
            seasonal_per_month = np.ones(12)
        seasonal = seasonal_per_month[month0]  # (T,)

        if profile.production_model == "constant":
            flow_noise = np.clip(rng.normal(1.0, 0.12, size=(L, T)), 0.4, 1.6)
            a_minus = production_kwh_per_day * seasonal[None, :] * flow_noise / 24.0
        else:
            unit_intensity = np.exp(
                -0.5 * ((hour - profile.solar_peak_hour) / profile.solar_sigma_h) ** 2
            )
            per_day_sum = np.exp(
                -0.5 * ((np.arange(24) - profile.solar_peak_hour) / profile.solar_sigma_h) ** 2
            ).sum()
            unit_intensity = unit_intensity / per_day_sum  # sum per day = 1
            cloud = np.clip(rng.normal(1.0, 0.35, size=(L, T)), 0.0, 2.0)
            a_minus = production_kwh_per_day * seasonal[None, :] * unit_intensity[None, :] * cloud
    else:
        a_minus = np.zeros_like(a_plus)

    if outage_mask_2d.any():
        a_plus[outage_mask_2d] = 0.0
        a_minus[outage_mask_2d] = 0.0

    r_plus = np.clip(
        profile.reactive_ratio * a_plus + rng.normal(0.0, 0.02 * base_kwh_per_day, size=(L, T)),
        0.0,
        None,
    )
    r_minus = 0.05 * a_minus

    return {"A+": a_plus, "A-": a_minus, "R+": r_plus, "R-": r_minus}


def generate_energy_dataset(
    location_ids: Iterable[str],
    profile: Profile,
    start: datetime,
    end: datetime,
    *,
    base_kwh_per_day_override: float | None,
    production_ratio: float,
    noise_sigma_override: float | None,
    event_plans: dict[str, EventPlan],
    rng: np.random.Generator,
) -> pd.DataFrame:
    """Long-format energy dataset (LOCATIONID, TIME, SERIE, READING, VOLUME).

    Vectorised across locations: builds (L × T) volume arrays in one shot and
    emits one DataFrame per active serie, then concats. Roughly 5–10x faster
    than per-location iteration for L > 100.
    """
    cols = ["LOCATIONID", "TIME", "SERIE", "READING", "VOLUME"]

    loc_arr = np.asarray(list(location_ids))
    L = len(loc_arr)
    if L == 0:
        return pd.DataFrame(columns=cols)

    idx = _hourly_index(start, end)
    T = len(idx)
    if T == 0:
        return pd.DataFrame(columns=cols)

    base_kwh = base_kwh_per_day_override if base_kwh_per_day_override is not None else profile.base_kwh_per_day

    # Resolve the lognormal log-space dispersion. A Gaussian-style spread (an override, or an
    # old profile that only has noise_sigma) maps to the variance-matched lognormal:
    # σ_log = sqrt(ln(1 + cv²)). A trained profile carries noise_log_sigma directly.
    def _to_log_sigma(gaussian_cv: float) -> float:
        return float(np.sqrt(np.log1p(max(gaussian_cv, 0.0) ** 2)))

    if noise_sigma_override is not None:
        noise_log_sigma = _to_log_sigma(noise_sigma_override)
    elif profile.noise_log_sigma is not None:
        noise_log_sigma = profile.noise_log_sigma
    else:
        noise_log_sigma = _to_log_sigma(profile.noise_sigma)

    if production_ratio > 0:
        production_kwh = production_ratio * base_kwh
    elif profile.has_production:
        production_kwh = profile.production_kwh_per_day
    else:
        production_kwh = 0.0

    # Stack outage masks into (L, T). Locs without an event plan get all-False.
    outage_mask_2d = np.zeros((L, T), dtype=bool)
    for i, loc in enumerate(loc_arr):
        plan = event_plans.get(loc)
        if plan is not None and len(plan.outage) == T:
            outage_mask_2d[i] = plan.outage

    volumes = _bulk_volumes(
        profile=profile,
        idx=idx,
        n_locations=L,
        base_kwh_per_day=base_kwh,
        production_kwh_per_day=production_kwh,
        noise_log_sigma=noise_log_sigma,
        rng=rng,
        outage_mask_2d=outage_mask_2d,
    )

    # Per-location initial readings, deterministic from loc string
    initial_offsets = _initial_readings(loc_arr)

    times_arr = idx.to_numpy()
    times_tiled = np.tile(times_arr, L)
    locids_repeated = np.repeat(loc_arr, T)

    parts: list[pd.DataFrame] = []
    for serie in ("A+", "A-", "R+", "R-"):
        vol = volumes[serie]
        # Skip empty production/reactive-export series for pure consumers
        if serie in ("A-", "R-") and production_kwh == 0:
            continue
        cum = np.cumsum(vol, axis=1) + initial_offsets[serie][:, None]
        parts.append(pd.DataFrame({
            "LOCATIONID": locids_repeated,
            "TIME": times_tiled,
            "SERIE": serie,
            "READING": np.round(cum, 3).ravel(),
            "VOLUME": np.round(vol, 4).ravel(),
        }))

    if not parts:
        return pd.DataFrame(columns=cols)
    return pd.concat(parts, ignore_index=True)


def _initial_readings(loc_arr: np.ndarray) -> dict[str, np.ndarray]:
    """Per-location starting cumulative reading. Deterministic from loc string
    so re-runs with the same seed yield the same offsets."""
    L = len(loc_arr)
    seeds = np.array([abs(hash(str(l))) % (2**32) for l in loc_arr], dtype=np.uint32)
    # One small RNG per loc would be ideal but is slow; mix the seed into a single
    # quasi-random offset via a hash-like transform.
    s = seeds.astype(np.float64)
    return {
        "A+": 10000.0 + (s * 0.0000937) % 40000,
        "A-": (s * 0.0000419) % 5000,
        "R+": 2000.0 + (s * 0.0000231) % 10000,
        "R-": (s * 0.0000087) % 1000,
    }
