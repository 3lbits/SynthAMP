from __future__ import annotations

import dataclasses
import os
import time
import traceback
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Optional

import numpy as np
import pandas as pd

from ..generator import (
    apply_station_constraints,
    generate_energy_dataset,
    generate_voltage_dataset,
    mint_mpid_list,
    plan_events,
)
from ..models import GeneratorParams, RegionEntryParam, RegionMixParam
from ..nemo import get_nemo_store
from ..output import to_elhub_format
from ..profiles import get_region_store, get_store
from .store import JobStore, get_job_store


_job_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="synthamp-job")


def _parquet_kwargs() -> dict:
    """Compression config. Default snappy (~2-3x faster write than zstd-5, ~30% larger).
    Override via SYNTHAMP_PARQUET_COMPRESSION=zstd:5 etc."""
    spec = os.environ.get("SYNTHAMP_PARQUET_COMPRESSION", "snappy").strip().lower()
    if spec == "none":
        return {"compression": None}
    if ":" in spec:
        codec, level = spec.split(":", 1)
        try:
            return {"compression": codec, "compression_level": int(level)}
        except ValueError:
            return {"compression": codec}
    return {"compression": spec}


_PARQUET_KW = _parquet_kwargs()


def _worker_count(include_voltage: bool = False) -> int:
    raw = os.environ.get("SYNTHAMP_JOB_WORKERS")
    if raw:
        try:
            return max(1, int(raw))
        except ValueError:
            pass
    cpu = os.cpu_count() or 2
    if include_voltage:
        # Voltage stages allocate (3, L, T) arrays — keep parallelism conservative.
        return max(1, min(2, cpu - 1))
    return max(1, min(8, cpu - 1))


def submit_job(params: dict) -> str:
    store = get_job_store()
    job = store.create(params=params)
    _job_executor.submit(run_job, job.id)
    return job.id


def run_job(job_id: str) -> None:
    store = get_job_store()
    try:
        job = store.load(job_id)
        known = set(GeneratorParams.model_fields.keys())
        core = {k: v for k, v in job.params.items() if k in known}
        extras = {k: v for k, v in job.params.items() if k not in known}
        params = GeneratorParams(**core)
        store.update_progress(job_id, status="running", progress={"phase": "starting"})
        _execute(store, job_id, params, extras)
        store.update_progress(job_id, status="done")
    except Exception as e:
        store.update_progress(
            job_id, status="failed",
            error=f"{type(e).__name__}: {e}\n{traceback.format_exc()}",
        )


def _to_float32(df: pd.DataFrame, cols: list[str]) -> pd.DataFrame:
    for c in cols:
        if c in df.columns:
            df[c] = df[c].astype(np.float32)
    return df


def _resolve_mix(params: GeneratorParams) -> Optional[RegionMixParam]:
    if params.region_mix is not None:
        return params.region_mix
    if params.region:
        saved = get_region_store().get(params.region)
        return RegionMixParam(
            name=saved.name, description=saved.description,
            entries=[RegionEntryParam(profile=e.profile, weight=e.weight) for e in saved.entries],
            prosumer_share=saved.prosumer_share, prosumer_kwh_per_day=saved.prosumer_kwh_per_day,
        )
    return None


def _assign(locs: list[str], mix: RegionMixParam, rng: np.random.Generator) -> dict[tuple[str, bool], list[str]]:
    weights = np.array([e.weight for e in mix.entries], dtype=float)
    if weights.sum() <= 0:
        raise ValueError("region_mix weights must sum to > 0")
    weights = weights / weights.sum()
    chosen = rng.choice([e.profile for e in mix.entries], size=len(locs), p=weights)
    prosumer = rng.random(len(locs)) < mix.prosumer_share
    groups: dict[tuple[str, bool], list[str]] = {}
    for loc, p, has_p in zip(locs, chosen, prosumer):
        groups.setdefault((str(p), bool(has_p)), []).append(loc)
    return groups


def _process_batch(args: dict[str, Any]) -> dict[str, Any]:
    """Worker entry point — module-level for picklability. Generates one batch and writes
    Parquet shards to args['job_dir']. Returns aggregate metadata."""
    batch_idx: int = args["batch_idx"]
    job_dir = Path(args["job_dir"])
    locs: list[str] = args["locs"]
    mpid_to_station: dict[str, str] = args["mpid_to_station"]
    params = GeneratorParams(**args["params_core"])
    extras: dict = args["extras"]
    mix = RegionMixParam(**args["mix"])
    constraints = args.get("constraints")
    station_name_by_id: dict[str, str] = args.get("station_name_by_id", {})
    seed_offset: int = args["seed_offset"]
    is_station_mode: bool = args["is_station_mode"]
    job_id_for_seed: str = args["job_id_for_seed"]

    n_hours = int((params.end - params.start).total_seconds() // 3600)
    rng = np.random.default_rng(seed_offset)

    event_plans = {
        loc: plan_events(
            n_hours=n_hours,
            outages=params.outages,
            outage_duration_minutes_mean=params.outage_duration_minutes_mean,
            overvoltage_events=params.overvoltage_events,
            undervoltage_events=params.undervoltage_events,
            rng=np.random.default_rng(abs(hash((job_id_for_seed, loc))) % (2**32)),
        )
        for loc in locs
    }

    groups = _assign(locs, mix, rng)
    profile_store = get_store()

    edf_parts: list[pd.DataFrame] = []
    vdf_parts: list[pd.DataFrame] = []
    mapping_rows: list[dict] = []

    for (profile_name, is_prosumer), group_locs in groups.items():
        profile = profile_store.get(profile_name)
        if is_prosumer:
            profile = dataclasses.replace(
                profile, has_production=True,
                production_kwh_per_day=mix.prosumer_kwh_per_day,
            )

        e = generate_energy_dataset(
            location_ids=group_locs, profile=profile,
            start=params.start, end=params.end,
            base_kwh_per_day_override=params.base_kwh_per_day,
            production_ratio=0.0,
            noise_sigma_override=params.noise_sigma,
            event_plans={l: event_plans[l] for l in group_locs},
            rng=rng,
        )
        v = pd.DataFrame()
        if extras.get("include_voltage", True):
            v = generate_voltage_dataset(
                location_ids=group_locs, profile=profile,
                start=params.start, end=params.end,
                interval_minutes=extras.get("voltage_interval_minutes", 60),
                energy_df=e,
                event_plans={l: event_plans[l] for l in group_locs},
                voltage_nominal=params.voltage_nominal,
                phase_imbalance_pct=params.phase_imbalance_pct,
                rng=rng,
            )
        if not e.empty:
            edf_parts.append(e)
        if not v.empty:
            vdf_parts.append(v)
        if is_station_mode:
            for loc in group_locs:
                sid = mpid_to_station.get(loc, "")
                mapping_rows.append({
                    "LOCATIONID": loc, "MPID": loc,
                    "STATION_ID": sid,
                    "STATION_NAME": station_name_by_id.get(sid, ""),
                    "PROFILE": profile_name,
                    "IS_PROSUMER": is_prosumer,
                })

    edf = pd.concat(edf_parts, ignore_index=True) if edf_parts else pd.DataFrame()
    vdf = pd.concat(vdf_parts, ignore_index=True) if vdf_parts else pd.DataFrame()

    if constraints and not edf.empty and is_station_mode:
        edf, _ = apply_station_constraints(edf, mpid_to_station, constraints)

    rows_written = 0
    bytes_written = 0
    energy_format = params.energy_format

    if not edf.empty:
        if energy_format == "elhub":
            elhub = to_elhub_format(
                edf,
                mpid_to_station=mpid_to_station if is_station_mode else None,
                quality_noise_seed=batch_idx + 1,
            )
            elhub = _to_float32(elhub, ["forbruk_kwh", "reaktivt_kvarh"])
            p = job_dir / f"forbruk_{batch_idx:04d}.parquet"
            elhub.to_parquet(p, index=False, **_PARQUET_KW)
            bytes_written += p.stat().st_size
            rows_written += len(elhub)
        else:
            edf = _to_float32(edf, ["READING", "VOLUME"])
            p = job_dir / f"energy_{batch_idx:04d}.parquet"
            edf.to_parquet(p, index=False, **_PARQUET_KW)
            bytes_written += p.stat().st_size
            rows_written += len(edf)
    if not vdf.empty:
        vdf = _to_float32(vdf, [c for c in vdf.columns if c not in ("LOCATIONID", "TIME")])
        p = job_dir / f"voltage_{batch_idx:04d}.parquet"
        vdf.to_parquet(p, index=False, **_PARQUET_KW)
        bytes_written += p.stat().st_size
        rows_written += len(vdf)

    return {
        "batch_idx": batch_idx,
        "rows_written": rows_written,
        "bytes_written": bytes_written,
        "mapping_rows": mapping_rows,
    }


def _execute(store: JobStore, job_id: str, params: GeneratorParams, extras: dict) -> None:
    job_dir = store.job_dir(job_id)
    t_start = time.time()

    mix = _resolve_mix(params)
    if mix is None:
        try:
            get_store().get(params.profile)
        except KeyError:
            raise ValueError(f"unknown profile: {params.profile}")
        mix = RegionMixParam(
            entries=[RegionEntryParam(profile=params.profile, weight=1.0)],
            prosumer_share=0.0, prosumer_kwh_per_day=20.0,
        )

    include_voltage = bool(extras.get("include_voltage", True))
    n_hours_est = int((params.end - params.start).total_seconds() // 3600)
    # Cap batch size based on the (3, L, T) voltage memory cost.
    # Per worker target: ~2 GB for voltage arrays (float32, 5 main arrays).
    # bytes per loc = 5 arrays × 3 phases × 8760 × 4 bytes ≈ 0.5 MB / mpid for 1-year window
    # Scale with hours so shorter periods can use larger batches.
    if include_voltage:
        bytes_per_loc = 5 * 3 * max(n_hours_est, 24) * 4
        target_mpid_per_batch = max(200, min(2000, int(2 * 1024 * 1024 * 1024 / bytes_per_loc)))
    else:
        target_mpid_per_batch = 5000

    station_name_by_id: dict[str, str] = {}
    if params.station_ids:
        nemo = get_nemo_store().load()
        if nemo is None:
            raise ValueError("no NEMO model loaded — import one before running a station-based job")
        by_id = nemo.stations_by_id()
        missing = [sid for sid in params.station_ids if sid not in by_id]
        if missing:
            raise ValueError(f"station ids not found in NEMO: {missing[:5]}")
        station_ids_list = list(params.station_ids)
        mpid_per_station = params.mpid_per_station
        stations_per_batch = max(1, min(50, target_mpid_per_batch // max(mpid_per_station, 1)))
        raw_batches = [
            station_ids_list[i:i + stations_per_batch]
            for i in range(0, len(station_ids_list), stations_per_batch)
        ]
        total_mpid = len(station_ids_list) * mpid_per_station
        station_name_by_id = {sid: by_id[sid].name for sid in station_ids_list}
        is_station_mode = True
    else:
        total_mpid = params.locations
        mpid_per_batch = max(1, min(target_mpid_per_batch, total_mpid))
        n_batches = (total_mpid + mpid_per_batch - 1) // mpid_per_batch
        raw_batches = [
            (b * mpid_per_batch, min((b + 1) * mpid_per_batch, total_mpid))
            for b in range(n_batches)
        ]
        is_station_mode = False

    rng = np.random.default_rng(params.seed if params.seed is not None else None)
    seed_for_mpid = params.seed if params.seed is not None else int(rng.integers(0, 2**31))

    n_hours = int((params.end - params.start).total_seconds() // 3600)
    total_batches = len(raw_batches)

    params_core = params.model_dump()
    mix_dict = mix.model_dump()
    constraints_dict = None
    if params.station_constraints:
        constraints_dict = {
            sid: {"min_mw": c.min_mw, "max_mw": c.max_mw, "force_max": c.force_max}
            for sid, c in params.station_constraints.items()
        }

    # Build per-batch args
    batch_args_list: list[dict] = []
    for i, batch in enumerate(raw_batches):
        if is_station_mode:
            mpid_pairs = mint_mpid_list(
                station_ids=batch, mpid_per_station=params.mpid_per_station,
                prefix=params.mpid_prefix, run_seed=seed_for_mpid + i * 1_000_003,
            )
            locs = [m for m, _ in mpid_pairs]
            mpid_to_station = dict(mpid_pairs)
        else:
            start_idx, end_idx = batch
            locs = [f"LOC{j:06d}" for j in range(start_idx + 1, end_idx + 1)]
            mpid_to_station = {}

        batch_args_list.append({
            "batch_idx": i,
            "job_dir": str(job_dir),
            "locs": locs,
            "mpid_to_station": mpid_to_station,
            "params_core": params_core,
            "extras": extras,
            "mix": mix_dict,
            "constraints": constraints_dict,
            "station_name_by_id": {
                sid: station_name_by_id.get(sid, "")
                for sid in set(mpid_to_station.values())
            } if is_station_mode else {},
            "seed_offset": (params.seed or 0) + i * 7919,
            "is_station_mode": is_station_mode,
            "job_id_for_seed": job_id,
        })

    n_workers = _worker_count(include_voltage=include_voltage)
    store.update_progress(job_id, progress={
        "total_batches": total_batches, "completed_batches": 0,
        "total_mpid": total_mpid, "total_hours": n_hours,
        "rows_written": 0, "bytes_written": 0,
        "phase": "generating", "elapsed_s": 0.0,
        "workers": n_workers,
    })

    rows_written = 0
    bytes_written = 0
    completed = 0
    mapping_rows_all: list[dict] = []
    cancelled = False
    pending_batches = list(batch_args_list)

    def _absorb_result(result: dict) -> None:
        nonlocal rows_written, bytes_written, completed
        rows_written += result["rows_written"]
        bytes_written += result["bytes_written"]
        mapping_rows_all.extend(result["mapping_rows"])
        completed += 1
        store.update_progress(job_id, progress={
            "total_batches": total_batches, "completed_batches": completed,
            "total_mpid": total_mpid, "total_hours": n_hours,
            "rows_written": rows_written, "bytes_written": bytes_written,
            "phase": "generating", "elapsed_s": round(time.time() - t_start, 2),
            "workers": n_workers,
        })

    from concurrent.futures.process import BrokenProcessPool
    try:
        with ProcessPoolExecutor(max_workers=n_workers) as pool:
            futures = {pool.submit(_process_batch, ba): ba for ba in pending_batches}
            done_idx: set[int] = set()
            for fut in as_completed(futures):
                if store.is_cancel_requested(job_id):
                    cancelled = True
                    for f in futures:
                        f.cancel()
                    break
                ba = futures[fut]
                try:
                    result = fut.result()
                    _absorb_result(result)
                    done_idx.add(ba["batch_idx"])
                except BrokenProcessPool:
                    # Pool died (likely OOM). Stop and continue serially below.
                    pending_batches = [b for b in batch_args_list if b["batch_idx"] not in done_idx]
                    raise
    except BrokenProcessPool:
        store.update_progress(job_id, progress={
            "total_batches": total_batches, "completed_batches": completed,
            "total_mpid": total_mpid, "total_hours": n_hours,
            "rows_written": rows_written, "bytes_written": bytes_written,
            "phase": f"recovery — workers died, kjører resten serielt ({len(pending_batches)} igjen)",
            "elapsed_s": round(time.time() - t_start, 2),
            "workers": 1,
        })
        for ba in pending_batches:
            if store.is_cancel_requested(job_id):
                cancelled = True
                break
            try:
                result = _process_batch(ba)
                _absorb_result(result)
            except Exception as e:
                # Skip this batch but keep going
                store.update_progress(job_id, progress={
                    "total_batches": total_batches, "completed_batches": completed,
                    "rows_written": rows_written, "bytes_written": bytes_written,
                    "phase": f"recovery — batch {ba['batch_idx']} feilet: {type(e).__name__}",
                    "elapsed_s": round(time.time() - t_start, 2),
                    "workers": 1,
                })

    if cancelled:
        store.update_progress(job_id, status="cancelled", progress={
            "total_batches": total_batches, "completed_batches": completed,
            "rows_written": rows_written, "bytes_written": bytes_written,
            "phase": "cancelled", "elapsed_s": round(time.time() - t_start, 2),
            "workers": n_workers,
        })
        return

    if mapping_rows_all:
        mapping_df = pd.DataFrame(mapping_rows_all)
        mp = job_dir / "mpid_mapping.parquet"
        mapping_df.to_parquet(mp, index=False, **_PARQUET_KW)
        bytes_written += mp.stat().st_size

    store.update_progress(job_id, progress={
        "total_batches": total_batches, "completed_batches": total_batches,
        "total_mpid": total_mpid, "total_hours": n_hours,
        "rows_written": rows_written, "bytes_written": bytes_written,
        "phase": "complete", "elapsed_s": round(time.time() - t_start, 2),
        "workers": n_workers,
    })
