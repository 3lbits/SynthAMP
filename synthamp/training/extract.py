from __future__ import annotations

from io import BytesIO, StringIO
from typing import Iterable, Optional, Union

import numpy as np
import pandas as pd

from ..profiles import Profile


CsvSource = Union[str, bytes, BytesIO, StringIO]


# Column aliases — case-insensitive, normalised (lowercase, _-separated)
ENERGY_LOCATION_ALIASES = ["locationid", "location_id", "mpid", "meter_id", "maler_id", "maalepunkt", "id"]
ENERGY_TIME_ALIASES = ["time", "timestamp", "datetime", "tidspunkt", "datotid", "tid", "dato"]

SERIE_VALUE_COLUMNS = {
    "A+": ["forbruk_kwh", "aktivt_kwh", "a_plus_kwh", "aplus_kwh", "import_kwh", "active_import_kwh"],
    "A-": ["produksjon_kwh", "a_minus_kwh", "aminus_kwh", "eksport_kwh", "active_export_kwh"],
    "R+": ["reaktivt_kvarh", "r_plus_kvarh", "rplus_kvarh", "reactive_import_kvarh"],
    "R-": ["r_minus_kvarh", "rminus_kvarh", "reactive_export_kvarh"],
}

VOLTAGE_LOCATION_ALIASES = ENERGY_LOCATION_ALIASES
VOLTAGE_TIME_ALIASES = ENERGY_TIME_ALIASES
VOLTAGE_PHASE_ALIASES = {
    "L1_MIN": ["l1_min", "u1_min", "spenning_l1_min"],
    "L1_AVG": ["l1_avg", "l1_mean", "u1_avg", "spenning_l1_avg"],
    "L1_MAX": ["l1_max", "u1_max", "spenning_l1_max"],
    "L2_MIN": ["l2_min", "u2_min"],
    "L2_AVG": ["l2_avg", "l2_mean", "u2_avg"],
    "L2_MAX": ["l2_max", "u2_max"],
    "L3_MIN": ["l3_min", "u3_min"],
    "L3_AVG": ["l3_avg", "l3_mean", "u3_avg"],
    "L3_MAX": ["l3_max", "u3_max"],
    "SYMMETRY": ["symmetry", "usymmetri", "imbalance_pct"],
}


def _normalize_name(name: str) -> str:
    return name.strip().lower().replace(" ", "_").replace("-", "_")


def _resolve(actual_cols: Iterable[str], aliases: Iterable[str]) -> Optional[str]:
    norm_map = {_normalize_name(c): c for c in actual_cols}
    for alias in aliases:
        if alias in norm_map:
            return norm_map[alias]
    return None


def _peek_first_line(source: CsvSource) -> str:
    """Read just enough bytes/chars to capture the first line, then rewind."""
    if hasattr(source, "read") and hasattr(source, "seek"):
        source.seek(0)
        raw = source.read(4096)
        source.seek(0)
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8", errors="replace")
        return raw.split("\n", 1)[0]
    if isinstance(source, (bytes, bytearray)):
        return source.split(b"\n", 1)[0].decode("utf-8", errors="replace")
    if isinstance(source, str):
        # path-like — open and peek
        with open(source, "r", encoding="utf-8", errors="replace") as f:
            return f.readline()
    return ""


def _detect_separator(first_line: str) -> str:
    counts = {sep: first_line.count(sep) for sep in (";", ",", "\t", "|")}
    return max(counts, key=counts.get) if max(counts.values()) > 0 else ","


def peek_columns(source: CsvSource) -> list[str]:
    """Return normalised column names from the first line of a CSV source."""
    first_line = _peek_first_line(source)
    sep = _detect_separator(first_line)
    return [_normalize_name(c.strip().strip('"')) for c in first_line.split(sep)]


def classify_csv(cols: list[str]) -> str:
    """Return 'energy', 'voltage', or 'unknown' based on column names."""
    norm = [_normalize_name(c) for c in cols]
    if "serie" in norm and "volume" in norm:
        return "energy"
    if any(_resolve(norm, aliases) for aliases in SERIE_VALUE_COLUMNS.values()):
        return "energy"
    phase_indicators = {"l1_avg", "l2_avg", "l3_avg", "l1_min", "l1_max", "u1_avg", "u2_avg", "u3_avg"}
    if any(c in phase_indicators for c in norm):
        return "voltage"
    return "unknown"


def _read_csv_iter(source: CsvSource, chunksize: int) -> Iterable[pd.DataFrame]:
    """Read a CSV in chunks. Detects separator from the header line."""
    first_line = _peek_first_line(source)
    sep = _detect_separator(first_line)
    for chunk in pd.read_csv(source, sep=sep, chunksize=chunksize, low_memory=False):
        yield chunk


def _melt_energy_chunk(chunk: pd.DataFrame) -> pd.DataFrame:
    """Map any supported alias layout into canonical LOCATIONID/TIME/SERIE/VOLUME long format."""
    norm = {c: _normalize_name(c) for c in chunk.columns}
    chunk = chunk.rename(columns=norm)
    cols = list(chunk.columns)

    loc_col = _resolve(cols, ENERGY_LOCATION_ALIASES)
    time_col = _resolve(cols, ENERGY_TIME_ALIASES)
    if loc_col is None or time_col is None:
        raise ValueError(
            f"could not locate location/time columns. "
            f"Got: {cols}. "
            f"Expected one of {ENERGY_LOCATION_ALIASES} and one of {ENERGY_TIME_ALIASES}."
        )

    # Case A: canonical long format (SERIE + VOLUME present)
    if "serie" in cols and "volume" in cols:
        out = chunk.rename(columns={loc_col: "LOCATIONID", time_col: "TIME", "serie": "SERIE", "volume": "VOLUME"})
        if "reading" in cols:
            out = out.rename(columns={"reading": "READING"})
        keep = ["LOCATIONID", "TIME", "SERIE", "VOLUME"] + (["READING"] if "READING" in out.columns else [])
        out = out[keep]
        out["SERIE"] = out["SERIE"].astype(str).str.upper().str.strip()
        out["VOLUME"] = pd.to_numeric(out["VOLUME"], errors="coerce")
        return out.dropna(subset=["VOLUME"])

    # Case B: wide format with per-serie value columns (forbruk_kwh, reaktivt_kvarh, ...)
    parts: list[pd.DataFrame] = []
    for serie, aliases in SERIE_VALUE_COLUMNS.items():
        col = _resolve(cols, aliases)
        if col is None:
            continue
        sub = chunk[[loc_col, time_col, col]].copy()
        sub.columns = ["LOCATIONID", "TIME", "VOLUME"]
        sub["SERIE"] = serie
        sub["VOLUME"] = pd.to_numeric(sub["VOLUME"], errors="coerce")
        sub = sub.dropna(subset=["VOLUME"])
        parts.append(sub[["LOCATIONID", "TIME", "SERIE", "VOLUME"]])

    if not parts:
        accepted = []
        for serie, aliases in SERIE_VALUE_COLUMNS.items():
            accepted.append(f"{serie}: {aliases}")
        raise ValueError(
            "could not find any energy value column. Accepted aliases:\n  "
            + "\n  ".join(accepted)
            + f"\nGot columns: {cols}"
        )
    return pd.concat(parts, ignore_index=True)


_DEFAULT_MAX_TRAINING_ROWS = 2_000_000


def _reservoir_concat(parts: list[pd.DataFrame], max_rows: int, rng_seed: int = 42) -> list[pd.DataFrame]:
    """Keep ~max_rows random rows from accumulated chunks to bound memory."""
    if not parts:
        return parts
    total = sum(len(p) for p in parts)
    if total <= max_rows:
        return parts
    combined = pd.concat(parts, ignore_index=True)
    return [combined.sample(n=max_rows, random_state=rng_seed).reset_index(drop=True)]


def read_energy_csv(
    source: CsvSource,
    chunksize: int = 500_000,
    max_rows: Optional[int] = _DEFAULT_MAX_TRAINING_ROWS,
) -> pd.DataFrame:
    """Read an energy CSV (any supported alias layout) into canonical long format.

    Streams in chunks to keep memory bounded. If the total row count exceeds
    `max_rows`, a uniform random subsample is returned — enough for statistical
    profile extraction without holding the full dataset in memory.
    """
    parts: list[pd.DataFrame] = []
    in_memory = 0
    for chunk in _read_csv_iter(source, chunksize=chunksize):
        melted = _melt_energy_chunk(chunk)
        if not melted.empty:
            melted["TIME"] = pd.to_datetime(melted["TIME"], errors="coerce", utc=False).dt.tz_localize(None)
            melted = melted.dropna(subset=["TIME"])
            parts.append(melted)
            in_memory += len(melted)
        if max_rows and in_memory > max_rows * 3:
            parts = _reservoir_concat(parts, max_rows * 2)
            in_memory = sum(len(p) for p in parts)

    if not parts:
        return pd.DataFrame(columns=["LOCATIONID", "TIME", "SERIE", "VOLUME"])
    df = pd.concat(parts, ignore_index=True)
    if max_rows and len(df) > max_rows:
        df = df.sample(n=max_rows, random_state=42).reset_index(drop=True)
    return df


def read_voltage_csv(
    source: CsvSource,
    chunksize: int = 500_000,
    max_rows: Optional[int] = _DEFAULT_MAX_TRAINING_ROWS,
) -> pd.DataFrame:
    parts: list[pd.DataFrame] = []
    in_memory = 0
    for chunk in _read_csv_iter(source, chunksize=chunksize):
        norm = {c: _normalize_name(c) for c in chunk.columns}
        chunk = chunk.rename(columns=norm)
        cols = list(chunk.columns)
        loc_col = _resolve(cols, VOLTAGE_LOCATION_ALIASES)
        time_col = _resolve(cols, VOLTAGE_TIME_ALIASES)
        if loc_col is None or time_col is None:
            raise ValueError(f"voltage CSV missing location/time column; got {cols}")

        out = pd.DataFrame()
        out["LOCATIONID"] = chunk[loc_col]
        out["TIME"] = pd.to_datetime(chunk[time_col], errors="coerce", utc=False).dt.tz_localize(None)
        for canonical, aliases in VOLTAGE_PHASE_ALIASES.items():
            col = _resolve(cols, aliases)
            if col is not None:
                out[canonical] = pd.to_numeric(chunk[col], errors="coerce")
        if not {"L1_AVG", "L2_AVG", "L3_AVG"}.issubset(out.columns):
            raise ValueError(
                "voltage CSV must contain L1_AVG, L2_AVG, L3_AVG (or aliases). "
                f"Got: {cols}"
            )
        parts.append(out.dropna(subset=["TIME"]))
        in_memory += len(out)
        if max_rows and in_memory > max_rows * 3:
            parts = _reservoir_concat(parts, max_rows * 2)
            in_memory = sum(len(p) for p in parts)
    if not parts:
        return pd.DataFrame(columns=["LOCATIONID", "TIME", "L1_AVG", "L2_AVG", "L3_AVG"])
    df = pd.concat(parts, ignore_index=True)
    if max_rows and len(df) > max_rows:
        df = df.sample(n=max_rows, random_state=42).reset_index(drop=True)
    return df


def _hourly_shape(df_aplus: pd.DataFrame) -> tuple[list[float], list[float], list[float]]:
    df = df_aplus.assign(
        HOUR=df_aplus["TIME"].dt.hour,
        DOW=df_aplus["TIME"].dt.dayofweek,
        MONTH=df_aplus["TIME"].dt.month - 1,
    )
    hourly = df.groupby("HOUR")["VOLUME"].mean().reindex(range(24), fill_value=0.0).to_numpy()
    if hourly.sum() <= 0:
        hourly = np.ones(24) / 24.0
    else:
        hourly = hourly / hourly.sum()

    daily = df.groupby(df["TIME"].dt.date)["VOLUME"].sum()
    daily = daily.reset_index().rename(columns={"TIME": "DATE"})
    daily["DATE"] = pd.to_datetime(daily["DATE"])
    daily["DOW"] = daily["DATE"].dt.dayofweek
    daily["MONTH"] = daily["DATE"].dt.month - 1
    overall = daily["VOLUME"].mean()
    if overall <= 0:
        return hourly.tolist(), [1.0] * 7, [1.0] * 12

    weekday = daily.groupby("DOW")["VOLUME"].mean().reindex(range(7)).fillna(overall) / overall
    monthly = daily.groupby("MONTH")["VOLUME"].mean().reindex(range(12)).fillna(overall) / overall
    return hourly.tolist(), weekday.tolist(), monthly.tolist()


def _noise_params(
    df_aplus: pd.DataFrame, hourly_shape: list[float], weekday: list[float], monthly: list[float], base_kwh_per_day: float
) -> tuple[float, float]:
    """Return (noise_sigma, noise_log_sigma) of the relative deviation actual/expected.

    noise_sigma     = std(rel)        — legacy Gaussian-spread scalar (kept for compat).
    noise_log_sigma = std(log(rel))   — dispersion of the lognormal noise the generator uses;
                                        captures the right-skew of real consumption.
    """
    if df_aplus.empty or base_kwh_per_day <= 0:
        return 0.2, 0.4
    h = df_aplus["TIME"].dt.hour.to_numpy()
    d = df_aplus["TIME"].dt.dayofweek.to_numpy()
    m = (df_aplus["TIME"].dt.month - 1).to_numpy()
    expected = base_kwh_per_day * np.asarray(hourly_shape)[h] * np.asarray(weekday)[d] * np.asarray(monthly)[m]
    expected = np.maximum(expected, 1e-6)
    rel = df_aplus["VOLUME"].to_numpy() / expected
    rel = rel[np.isfinite(rel) & (rel > 0)]
    if len(rel) < 30:
        return 0.2, 0.4
    sigma = float(np.clip(np.std(rel), 0.05, 0.8))
    log_sigma = float(np.clip(np.std(np.log(rel)), 0.05, 1.5))
    return sigma, log_sigma


def train_profile(
    name: str,
    description: str,
    energy_df: pd.DataFrame | None,
    voltage_df: pd.DataFrame | None,
) -> Profile:
    if energy_df is None and voltage_df is None:
        raise ValueError("need at least one of energy_df or voltage_df")

    base_kwh = 30.0
    hourly_shape = [1 / 24] * 24
    weekday = [1.0] * 7
    monthly = [1.0] * 12
    noise_sigma = 0.2
    noise_log_sigma = 0.4
    reactive_ratio = 0.25
    has_production = False
    production_kwh = 0.0

    if energy_df is not None and not energy_df.empty:
        aplus = energy_df[energy_df["SERIE"] == "A+"]
        if not aplus.empty:
            # Daily kWh as (mean hourly VOLUME × 24), NOT a per-day sum. Energy is hourly
            # by contract, so the two are identical on complete data — but the mean form is
            # invariant to the random row subsampling read_energy_csv applies to large files.
            # A per-day sum over a subsample undercounts the day and deflates base_kwh.
            base_kwh = float(aplus["VOLUME"].mean()) * 24.0 if len(aplus) else 30.0
            hourly_shape, weekday, monthly = _hourly_shape(aplus)
            noise_sigma, noise_log_sigma = _noise_params(aplus, hourly_shape, weekday, monthly, base_kwh)

        rplus = energy_df[energy_df["SERIE"] == "R+"]
        if not rplus.empty and not aplus.empty:
            mean_a = aplus["VOLUME"].mean()
            mean_r = rplus["VOLUME"].mean()
            if mean_a > 0:
                reactive_ratio = float(np.clip(mean_r / mean_a, 0.05, 0.8))

        aminus = energy_df[energy_df["SERIE"] == "A-"]
        if not aminus.empty and aminus["VOLUME"].sum() > 0:
            has_production = True
            # Same subsampling-invariant form as base_kwh (mean hourly × 24).
            production_kwh = float(aminus["VOLUME"].mean()) * 24.0

    voltage_nominal = 230.0
    voltage_std = 2.5
    phase_imbalance_pct = 0.8
    voltage_load_drop = 5.0
    outage_rate = 0.005

    if voltage_df is not None and not voltage_df.empty:
        avg_cols = [c for c in ("L1_AVG", "L2_AVG", "L3_AVG") if c in voltage_df.columns]
        if avg_cols:
            vals = voltage_df[avg_cols].to_numpy().ravel()
            vals = vals[np.isfinite(vals)]
            nonzero = vals[vals > 50.0]
            if len(nonzero):
                voltage_nominal = float(np.clip(np.median(nonzero), 200.0, 250.0))
                voltage_std = float(np.clip(np.std(nonzero), 0.5, 15.0))
            if "SYMMETRY" in voltage_df.columns:
                sym = voltage_df["SYMMETRY"].dropna()
                if not sym.empty:
                    phase_imbalance_pct = float(np.clip(sym.mean(), 0.1, 6.0))
            zero_rows = (voltage_df[avg_cols].fillna(0).sum(axis=1) < 10.0).sum()
            n_loc_days = max(
                1,
                voltage_df.groupby([voltage_df["LOCATIONID"], voltage_df["TIME"].dt.date]).ngroups,
            )
            outage_rate = float(np.clip(zero_rows / n_loc_days, 0.0, 0.5))

    return Profile(
        name=name,
        description=description or f"Trent fra opplastet data ({name})",
        source="trained",
        base_kwh_per_day=base_kwh,
        hourly_shape=hourly_shape,
        weekday_factors=weekday,
        monthly_factors=monthly,
        noise_sigma=noise_sigma,
        noise_log_sigma=noise_log_sigma,
        reactive_ratio=reactive_ratio,
        has_production=has_production,
        production_kwh_per_day=production_kwh,
        voltage_nominal=voltage_nominal,
        voltage_std=voltage_std,
        voltage_load_drop=voltage_load_drop,
        phase_imbalance_pct=phase_imbalance_pct,
        outage_rate_per_day=outage_rate,
    )
