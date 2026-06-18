from __future__ import annotations

from datetime import datetime
from typing import Iterable

import numpy as np
import pandas as pd

from ..profiles import Profile
from .events import EventPlan


def _voltage_index(start: datetime, end: datetime, interval_minutes: int) -> pd.DatetimeIndex:
    start_floor = start.replace(second=0, microsecond=0)
    end_floor = end.replace(second=0, microsecond=0)
    minute = start_floor.minute - (start_floor.minute % interval_minutes)
    start_floor = start_floor.replace(minute=minute)
    return pd.date_range(start_floor, end_floor, freq=f"{interval_minutes}min", inclusive="left")


def _net_load_matrix(
    energy_df: pd.DataFrame,
    location_ids: np.ndarray,
    hourly_grid: pd.DatetimeIndex,
) -> np.ndarray:
    """Build a (L, hourly_T) net-load matrix using vectorised scatter-add."""
    L = len(location_ids)
    T = len(hourly_grid)
    matrix = np.zeros((L, T), dtype=np.float64)
    if energy_df.empty:
        return matrix

    relevant = energy_df[energy_df["SERIE"].isin(["A+", "A-"])]
    if relevant.empty:
        return matrix

    loc_to_idx = pd.Series(np.arange(L), index=location_ids)
    time_to_idx = pd.Series(np.arange(T), index=hourly_grid)

    loc_idx = loc_to_idx.reindex(relevant["LOCATIONID"]).to_numpy()
    time_idx = time_to_idx.reindex(pd.to_datetime(relevant["TIME"])).to_numpy()
    sign = np.where(relevant["SERIE"].to_numpy() == "A+", 1.0, -1.0)
    signed = sign * relevant["VOLUME"].to_numpy().astype(np.float64)

    valid = ~(np.isnan(loc_idx) | np.isnan(time_idx))
    np.add.at(matrix, (loc_idx[valid].astype(np.intp), time_idx[valid].astype(np.intp)), signed[valid])
    return matrix


def generate_voltage_dataset(
    location_ids: Iterable[str],
    profile: Profile,
    start: datetime,
    end: datetime,
    *,
    interval_minutes: int,
    energy_df: pd.DataFrame,
    event_plans: dict[str, EventPlan],
    voltage_nominal: float,
    phase_imbalance_pct: float,
    rng: np.random.Generator,
) -> pd.DataFrame:
    """Vectorised voltage generator: builds per-phase (L × T) arrays in one pass."""
    loc_arr = np.asarray(list(location_ids))
    L = len(loc_arr)
    if L == 0:
        return _empty_voltage_df()

    idx = _voltage_index(start, end, interval_minutes)
    T = len(idx)
    if T == 0:
        return _empty_voltage_df()

    hourly_grid = pd.date_range(
        start.replace(minute=0, second=0, microsecond=0),
        end.replace(minute=0, second=0, microsecond=0),
        freq="h",
        inclusive="left",
    )
    floored = idx.floor("h")
    voltage_to_hour_idx = hourly_grid.get_indexer(floored)
    voltage_to_hour_idx = np.clip(voltage_to_hour_idx, 0, max(len(hourly_grid) - 1, 0))

    # Load matrix (L, hourly_T) → (L, voltage_T) via index
    load_hourly = _net_load_matrix(energy_df, loc_arr, hourly_grid)
    load_kw_lt = load_hourly[:, voltage_to_hour_idx]  # (L, T)

    # Stack event masks at voltage cadence
    H = len(hourly_grid)
    outage_h = np.zeros((L, H), dtype=bool)
    over_h = np.zeros((L, H), dtype=bool)
    under_h = np.zeros((L, H), dtype=bool)
    for i, loc in enumerate(loc_arr):
        plan = event_plans.get(loc)
        if plan is None:
            continue
        if len(plan.outage) == H:
            outage_h[i] = plan.outage
        if len(plan.overvoltage) == H:
            over_h[i] = plan.overvoltage
        if len(plan.undervoltage) == H:
            under_h[i] = plan.undervoltage

    outage_lt = outage_h[:, voltage_to_hour_idx]
    over_lt = over_h[:, voltage_to_hour_idx]
    under_lt = under_h[:, voltage_to_hour_idx]

    sigma_phase = phase_imbalance_pct * voltage_nominal / 100.0
    intra_jitter = 0.5

    reference_kwh_per_hour = max(
        profile.base_kwh_per_day / 24.0,
        (profile.production_kwh_per_day / 24.0) if profile.has_production else 0.0,
        1e-6,
    )
    # Use float32 from here — halves peak memory for the (3, L, T) per-phase arrays.
    base_lt = (voltage_nominal - profile.voltage_load_drop * load_kw_lt / reference_kwh_per_hour).astype(np.float32)

    shared_drift = (rng.normal(0.0, profile.voltage_std, size=(L, T)) * 0.3).astype(np.float32)
    base_lt = base_lt + shared_drift
    del shared_drift

    phase_noise = rng.normal(0.0, sigma_phase, size=(3, L, T)).astype(np.float32)
    per_phase_avg = base_lt[None, :, :] + phase_noise
    del phase_noise, base_lt

    intra_min_drop = np.abs(rng.normal(intra_jitter, intra_jitter, size=(3, L, T)).astype(np.float32))
    v_min = per_phase_avg - intra_min_drop
    del intra_min_drop

    intra_max_rise = np.abs(rng.normal(intra_jitter, intra_jitter, size=(3, L, T)).astype(np.float32))
    v_max = per_phase_avg + intra_max_rise
    del intra_max_rise

    if over_lt.any():
        spike = rng.uniform(25.0, 40.0, size=(3, L, T)).astype(np.float32)
        mask = over_lt[None, :, :]
        v_max = np.where(mask, np.maximum(v_max, voltage_nominal + 23.0) + spike * 0.4, v_max)
        per_phase_avg = np.where(mask, per_phase_avg + 6.0, per_phase_avg)
        del spike
    if under_lt.any():
        dip = rng.uniform(25.0, 40.0, size=(3, L, T)).astype(np.float32)
        mask = under_lt[None, :, :]
        v_min = np.where(mask, np.minimum(v_min, voltage_nominal - 23.0) - dip * 0.4, v_min)
        per_phase_avg = np.where(mask, per_phase_avg - 6.0, per_phase_avg)
        del dip

    if outage_lt.any():
        mask = outage_lt[None, :, :]
        v_min = np.where(mask, 0.0, v_min)
        per_phase_avg = np.where(mask, 0.0, per_phase_avg)
        v_max = np.where(mask, 0.0, v_max)

    phase_mean = per_phase_avg.mean(axis=0)
    with np.errstate(divide="ignore", invalid="ignore"):
        max_dev = np.max(np.abs(per_phase_avg - phase_mean[None, :, :]), axis=0)
        symmetry = np.where(phase_mean > 1.0, max_dev / phase_mean * 100.0, 0.0).astype(np.float32)

    # Flatten to long-row-per-loc DataFrame
    times_tiled = np.tile(idx.to_numpy(), L)
    locids_repeated = np.repeat(loc_arr, T)

    out = pd.DataFrame({
        "LOCATIONID": locids_repeated,
        "TIME": times_tiled,
        "L1_MIN": np.round(v_min[0], 2).ravel(),
        "L1_AVG": np.round(per_phase_avg[0], 2).ravel(),
        "L1_MAX": np.round(v_max[0], 2).ravel(),
        "L2_MIN": np.round(v_min[1], 2).ravel(),
        "L2_AVG": np.round(per_phase_avg[1], 2).ravel(),
        "L2_MAX": np.round(v_max[1], 2).ravel(),
        "L3_MIN": np.round(v_min[2], 2).ravel(),
        "L3_AVG": np.round(per_phase_avg[2], 2).ravel(),
        "L3_MAX": np.round(v_max[2], 2).ravel(),
        "SYMMETRY": np.round(symmetry, 3).ravel(),
    })
    return out


def _empty_voltage_df() -> pd.DataFrame:
    return pd.DataFrame(columns=[
        "LOCATIONID", "TIME",
        "L1_MIN", "L1_AVG", "L1_MAX",
        "L2_MIN", "L2_AVG", "L2_MAX",
        "L3_MIN", "L3_AVG", "L3_MAX",
        "SYMMETRY",
    ])
