from __future__ import annotations

from typing import Optional

import numpy as np
import pandas as pd


ELHUB_COLUMNS = ["mpid", "timestamp", "forbruk_kwh", "reaktivt_kvarh", "kvalitet", "kilde", "mrid_stasjon"]


def to_elhub_format(
    edf: pd.DataFrame,
    mpid_to_station: Optional[dict[str, str]] = None,
    *,
    quality_noise_seed: Optional[int] = None,
) -> pd.DataFrame:
    """Convert long-format energy (LOCATIONID, TIME, SERIE, VOLUME) to ElHub AMS wide schema.

    - Pivots A+ → forbruk_kwh, R+ → reaktivt_kvarh
    - kvalitet derived from VOLUME (0 → MANGLER; ~3% random ESTIMERT; ~2% KORRIGERT)
    - kilde always "SYNTETISK"
    - mrid_stasjon from mpid_to_station map (empty string if unknown)
    - timestamp converted to UTC-aware datetime
    """
    if edf.empty:
        return pd.DataFrame(columns=ELHUB_COLUMNS)

    aplus = (
        edf[edf["SERIE"] == "A+"][["LOCATIONID", "TIME", "VOLUME"]]
        .rename(columns={"LOCATIONID": "mpid", "TIME": "timestamp", "VOLUME": "forbruk_kwh"})
    )
    rplus = (
        edf[edf["SERIE"] == "R+"][["LOCATIONID", "TIME", "VOLUME"]]
        .rename(columns={"LOCATIONID": "mpid", "TIME": "timestamp", "VOLUME": "reaktivt_kvarh"})
    )

    out = aplus.merge(rplus, on=["mpid", "timestamp"], how="left")

    forbruk = out["forbruk_kwh"].to_numpy()
    rng = np.random.default_rng(quality_noise_seed if quality_noise_seed is not None else 1)
    n = len(out)
    rand = rng.random(n)

    quality = np.full(n, "OK", dtype=object)
    is_outage = forbruk == 0.0
    quality[is_outage] = "MANGLER"
    quality[~is_outage & (rand < 0.03)] = "ESTIMERT"
    quality[~is_outage & (rand >= 0.03) & (rand < 0.05)] = "KORRIGERT"
    out["kvalitet"] = quality
    out["kilde"] = "SYNTETISK"

    if mpid_to_station:
        out["mrid_stasjon"] = out["mpid"].map(mpid_to_station).fillna("")
    else:
        out["mrid_stasjon"] = ""

    ts = pd.to_datetime(out["timestamp"])
    if ts.dt.tz is None:
        ts = ts.dt.tz_localize("UTC")
    else:
        ts = ts.dt.tz_convert("UTC")
    out["timestamp"] = ts

    return out[ELHUB_COLUMNS]
