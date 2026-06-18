from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import numpy as np
import pandas as pd


@dataclass
class MpidAllocation:
    """One synthetic meter point with its station + profile assignment."""
    locationid: str  # 18-digit mpid (also used as LOCATIONID)
    mpid: str
    station_id: str
    station_name: str
    nominal_kv: float
    profile_name: str
    is_prosumer: bool


def mint_mpid_list(
    station_ids: list[str],
    mpid_per_station: int,
    prefix: str,
    run_seed: int,
) -> list[tuple[str, str]]:
    """Return (mpid, station_id) tuples. Counter is seeded so each run gets a unique
    starting offset, reducing collision risk across runs while staying deterministic
    given the same seed."""
    suffix_width = max(1, 18 - len(prefix))
    start = (run_seed % (10 ** (suffix_width - 1))) * 10
    out: list[tuple[str, str]] = []
    counter = start
    for sid in station_ids:
        for _ in range(mpid_per_station):
            counter += 1
            tail = str(counter).zfill(suffix_width)[-suffix_width:]
            out.append((f"{prefix}{tail}", sid))
    return out


FORCE_MAX_TARGET_MEAN_RATIO = 0.85  # mean as fraction of max when force_max is active


def _station_net_kwh(sub: pd.DataFrame) -> pd.Series:
    """Net per-hour kWh (A+ minus A-) summed over all mpid in `sub`."""
    aplus = sub[sub["SERIE"] == "A+"].groupby("TIME")["VOLUME"].sum()
    aminus = sub[sub["SERIE"] == "A-"].groupby("TIME")["VOLUME"].sum()
    return aplus.subtract(aminus, fill_value=0.0).sort_index()


def apply_station_constraints(
    edf: pd.DataFrame,
    mpid_to_station: dict[str, str],
    constraints: dict[str, dict],
) -> tuple[pd.DataFrame, list[dict]]:
    """Scale per-station net load to fit per-station MW constraints.

    Constraints dict per station: {min_mw, max_mw, force_max}.

    Modes:
    - force_max=True (max_mw required): linear remap so peaks hug max_mw and mean
      sits at ~85% of max_mw. Overrides min_mw.
    - Otherwise: scale down if peak > max_mw; uniform A+ baseload added if trough < min_mw.
    """
    if not constraints:
        return edf, []

    edf = edf.copy()
    edf["_STATION"] = edf["LOCATIONID"].map(mpid_to_station)
    report: list[dict] = []

    for station_id, c in constraints.items():
        if isinstance(c, tuple):  # backward compat
            min_mw, max_mw, force_max = c[0], c[1], False
        else:
            min_mw = c.get("min_mw")
            max_mw = c.get("max_mw")
            force_max = bool(c.get("force_max", False))

        station_mask = edf["_STATION"] == station_id
        if not station_mask.any():
            continue

        net_kwh = _station_net_kwh(edf[station_mask])
        before_min_mw = float(net_kwh.min()) / 1000.0 if len(net_kwh) else 0.0
        before_max_mw = float(net_kwh.max()) / 1000.0 if len(net_kwh) else 0.0

        if force_max and max_mw is not None and len(net_kwh) > 0 and net_kwh.max() > 1e-9:
            target_mean_mw = FORCE_MAX_TARGET_MEAN_RATIO * max_mw
            mean_kwh = float(net_kwh.mean())
            peak_kwh = float(net_kwh.max())
            target_peak_kwh = max_mw * 1000.0
            target_mean_kwh = target_mean_mw * 1000.0

            denom = peak_kwh - mean_kwh
            if denom < 1e-9:
                # Flat profile — just scale uniformly to target mean
                ratio_series = pd.Series(
                    np.full(len(net_kwh), target_mean_kwh / max(mean_kwh, 1e-9)),
                    index=net_kwh.index,
                )
            else:
                # Linear remap: x' = target_mean + (x - mean) * (target_peak - target_mean) / (peak - mean)
                remapped = target_mean_kwh + (net_kwh.to_numpy() - mean_kwh) * (target_peak_kwh - target_mean_kwh) / denom
                remapped = np.maximum(remapped, 0.0)
                ratio_arr = remapped / np.maximum(net_kwh.to_numpy(), 1e-9)
                ratio_series = pd.Series(ratio_arr, index=net_kwh.index)

            time_to_ratio = ratio_series.to_dict()
            ae_mask = station_mask & edf["SERIE"].isin(["A+", "A-"])
            edf.loc[ae_mask, "VOLUME"] = (
                edf.loc[ae_mask, "VOLUME"].to_numpy()
                * edf.loc[ae_mask, "TIME"].map(time_to_ratio).to_numpy()
            )
        else:
            if max_mw is not None and before_max_mw > max_mw and before_max_mw > 1e-9:
                scale = max_mw / before_max_mw
                edf.loc[station_mask & edf["SERIE"].isin(["A+", "A-"]), "VOLUME"] *= scale

            if min_mw is not None:
                net_kwh2 = _station_net_kwh(edf[station_mask])
                current_min_mw = float(net_kwh2.min()) / 1000.0 if len(net_kwh2) else 0.0
                if current_min_mw < min_mw:
                    gap_kwh_total = (min_mw - current_min_mw) * 1000.0
                    aplus2 = edf[station_mask & (edf["SERIE"] == "A+")]
                    n_mpid = aplus2["LOCATIONID"].nunique()
                    if n_mpid > 0:
                        per_mpid_per_hour = gap_kwh_total / n_mpid
                        edf.loc[station_mask & (edf["SERIE"] == "A+"), "VOLUME"] += per_mpid_per_hour

        final_net_kwh = _station_net_kwh(edf[station_mask])
        after_min_mw = float(final_net_kwh.min()) / 1000.0 if len(final_net_kwh) else 0.0
        after_max_mw = float(final_net_kwh.max()) / 1000.0 if len(final_net_kwh) else 0.0
        after_mean_mw = float(final_net_kwh.mean()) / 1000.0 if len(final_net_kwh) else 0.0
        satisfied = (
            (max_mw is None or after_max_mw <= max_mw + 1e-6)
            and (force_max or min_mw is None or after_min_mw >= min_mw - 1e-6)
        )
        report.append({
            "station_id": station_id,
            "min_mw": min_mw, "max_mw": max_mw, "force_max": force_max,
            "before_min": round(before_min_mw, 3), "before_max": round(before_max_mw, 3),
            "after_min": round(after_min_mw, 3),
            "after_mean": round(after_mean_mw, 3),
            "after_max": round(after_max_mw, 3),
            "satisfied": satisfied,
        })

    edf = edf.drop(columns="_STATION")
    # Re-derive READING per (LOCATIONID, SERIE)
    edf = edf.sort_values(["LOCATIONID", "SERIE", "TIME"])
    edf["READING"] = edf.groupby(["LOCATIONID", "SERIE"])["VOLUME"].cumsum() + edf["READING"] - edf.groupby(["LOCATIONID", "SERIE"])["VOLUME"].cumsum().groupby(level=0).transform("first").fillna(0)
    # Simpler: recompute cleanly per (LOCATIONID, SERIE)
    edf["READING"] = edf.groupby(["LOCATIONID", "SERIE"])["VOLUME"].cumsum()
    edf["READING"] = edf["READING"].round(3)
    edf["VOLUME"] = edf["VOLUME"].round(4)
    return edf, report
