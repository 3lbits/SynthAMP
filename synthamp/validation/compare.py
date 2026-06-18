from __future__ import annotations

import numpy as np
import pandas as pd
from scipy.stats import ks_2samp

from ..models import DistBin, HourlyPoint, ValidationResult


def _hourly_curve(df: pd.DataFrame) -> np.ndarray:
    if df.empty or "TIME" not in df.columns or "VOLUME" not in df.columns:
        return np.zeros(24)
    aplus = df[df["SERIE"] == "A+"] if "SERIE" in df.columns else df
    if aplus.empty:
        return np.zeros(24)
    by_hour = aplus.assign(H=aplus["TIME"].dt.hour).groupby("H")["VOLUME"].mean()
    return by_hour.reindex(range(24), fill_value=0.0).to_numpy()


def _shared_histogram(
    synth: np.ndarray, real: np.ndarray, bins: int = 30
) -> list[DistBin]:
    """Density histogram of both samples over shared bin edges.

    Edges span the combined 1st–99th percentile range so a few extreme outliers
    don't collapse the visible bulk into one bar. Densities (not counts) make the
    two curves comparable even when sample sizes differ.
    """
    if len(synth) < 2 or len(real) < 2:
        return []
    combined = np.concatenate([synth, real])
    lo = float(np.percentile(combined, 1))
    hi = float(np.percentile(combined, 99))
    if not np.isfinite(lo) or not np.isfinite(hi) or hi <= lo:
        lo, hi = float(combined.min()), float(combined.max())
    if hi <= lo:
        return []
    edges = np.linspace(lo, hi, bins + 1)
    s_hist, _ = np.histogram(synth, bins=edges, density=True)
    r_hist, _ = np.histogram(real, bins=edges, density=True)
    centers = (edges[:-1] + edges[1:]) / 2.0
    return [
        DistBin(bin=round(float(c), 4), synth=float(s), real=float(r))
        for c, s, r in zip(centers, s_hist, r_hist)
    ]


def validate(
    *,
    synth_energy: pd.DataFrame,
    real_energy: pd.DataFrame,
    synth_voltage: pd.DataFrame | None = None,
    real_voltage: pd.DataFrame | None = None,
) -> ValidationResult:
    notes: list[str] = []

    synth_a = synth_energy[synth_energy["SERIE"] == "A+"]["VOLUME"].dropna().to_numpy() if not synth_energy.empty else np.array([])
    real_a = real_energy[real_energy["SERIE"] == "A+"]["VOLUME"].dropna().to_numpy() if not real_energy.empty else np.array([])

    if len(synth_a) < 20 or len(real_a) < 20:
        notes.append("Lite data for KS-test på energi; resultat er usikkert")
        e_stat, e_p = 1.0, 0.0
    else:
        ks = ks_2samp(synth_a, real_a)
        e_stat, e_p = float(ks.statistic), float(ks.pvalue)

    v_stat: float | None = None
    v_p: float | None = None
    voltage_dist: list[DistBin] = []
    if synth_voltage is not None and real_voltage is not None and not synth_voltage.empty and not real_voltage.empty:
        s_v = synth_voltage[["L1_AVG", "L2_AVG", "L3_AVG"]].to_numpy().ravel()
        r_v = real_voltage[["L1_AVG", "L2_AVG", "L3_AVG"]].to_numpy().ravel()
        s_v = s_v[np.isfinite(s_v) & (s_v > 10.0)]
        r_v = r_v[np.isfinite(r_v) & (r_v > 10.0)]
        if len(s_v) >= 20 and len(r_v) >= 20:
            ks_v = ks_2samp(s_v, r_v)
            v_stat, v_p = float(ks_v.statistic), float(ks_v.pvalue)
            voltage_dist = _shared_histogram(s_v, r_v)
        else:
            notes.append("Lite spenningsdata til sammenligning")

    synth_curve = _hourly_curve(synth_energy)
    real_curve = _hourly_curve(real_energy)
    if synth_curve.sum() > 0 and real_curve.sum() > 0:
        corr = float(np.corrcoef(synth_curve, real_curve)[0, 1])
    else:
        corr = 0.0
        notes.append("Kunne ikke beregne døgnprofil-korrelasjon")

    hourly_profile = [
        HourlyPoint(hour=h, synth=float(synth_curve[h]), real=float(real_curve[h]))
        for h in range(24)
    ]
    energy_dist = _shared_histogram(synth_a, real_a)

    if e_stat < 0.1:
        notes.append("Distribusjon av energiforbruk samsvarer godt (KS < 0.1)")
    elif e_stat < 0.2:
        notes.append("OK samsvar i energidistribusjon (KS 0.1-0.2)")
    else:
        notes.append("Synthetic-data avviker fra referanse i fordeling — vurder annen profil eller trening")

    return ValidationResult(
        energy_ks_stat=e_stat,
        energy_ks_pvalue=e_p,
        voltage_ks_stat=v_stat,
        voltage_ks_pvalue=v_p,
        hourly_profile_correlation=corr,
        notes=notes,
        hourly_profile=hourly_profile,
        energy_distribution=energy_dist,
        voltage_distribution=voltage_dist,
    )
