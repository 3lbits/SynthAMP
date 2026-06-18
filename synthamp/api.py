from __future__ import annotations

import io
import json
import logging
import os
from datetime import datetime
from pathlib import Path
from typing import Literal, Optional

import numpy as np
import pandas as pd
from fastapi import FastAPI, File, Form, HTTPException, Query, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

import dataclasses

from .generator import (
    apply_station_constraints,
    generate_energy_dataset,
    generate_voltage_dataset,
    mint_mpid_list,
    plan_events,
)
from .models import (
    GeneratorParams,
    ProfileInfo,
    RegionEntryParam,
    RegionInfo,
    RegionMixParam,
    StationConstraint,
    TrainResult,
    ValidationResult,
)
from .profiles import (
    Profile,
    RegionEntry,
    RegionMix,
    get_region_store,
    get_store,
)
from .jobs import get_job_store, submit_job
from .nemo import MaalepunktMapping, NemoModel, Station, ZONE_LABELS, classify_zone, get_nemo_store, parse_nemo
from .output import to_elhub_format
from .training import classify_csv, peek_columns, read_energy_csv, read_voltage_csv, train_profile
from .validation import validate as validate_run


logger = logging.getLogger("synthamp.api")
DATA_DIR = Path(os.environ.get("SYNTHAMP_DATA_DIR", "/data"))
PROFILES_DIR = DATA_DIR / "profiles"
FRONTEND_DIR = Path(os.environ.get("SYNTHAMP_FRONTEND_DIR", "/app/frontend"))

app = FastAPI(
    title="SynthAMP",
    version="0.1.0",
    description=(
        "Generator for syntetisk AMS-data — troverdige energi- og spenningsmålinger "
        "som likner reelle norske AMS-utleveringer. Tenkt som utviklerverktøy for å "
        "fylle dev/test-miljøer uten å eksponere produksjonsdata."
    ),
    docs_url="/docs",
    redoc_url="/redoc",
    openapi_url="/openapi.json",
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
def _startup() -> None:
    PROFILES_DIR.mkdir(parents=True, exist_ok=True)
    regions_dir = DATA_DIR / "regions"
    nemo_dir = DATA_DIR / "nemo"
    jobs_dir = DATA_DIR / "jobs"
    regions_dir.mkdir(parents=True, exist_ok=True)
    nemo_dir.mkdir(parents=True, exist_ok=True)
    jobs_dir.mkdir(parents=True, exist_ok=True)
    get_store(PROFILES_DIR)
    get_region_store(regions_dir)
    get_nemo_store(nemo_dir)
    get_job_store(jobs_dir)


def _profile_to_info(p: Profile) -> ProfileInfo:
    return ProfileInfo(
        name=p.name,
        source=p.source,  # type: ignore[arg-type]
        description=p.description,
        base_kwh_per_day=p.base_kwh_per_day,
        has_production=p.has_production,
    )


@app.get("/api/profiles", response_model=list[ProfileInfo])
def list_profiles() -> list[ProfileInfo]:
    return [_profile_to_info(p) for p in get_store().list()]


@app.get("/api/profiles/{name}")
def get_profile(name: str) -> dict:
    try:
        return get_store().get(name).to_dict()
    except KeyError:
        raise HTTPException(404, f"unknown profile: {name}")


@app.delete("/api/profiles/{name}")
def delete_profile(name: str) -> dict:
    try:
        get_store().delete(name)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"deleted": name}


def _region_to_info(r: RegionMix) -> RegionInfo:
    return RegionInfo(
        name=r.name,
        source=r.source,  # type: ignore[arg-type]
        description=r.description,
        entries=[RegionEntryParam(profile=e.profile, weight=e.weight) for e in r.entries],
        prosumer_share=r.prosumer_share,
        prosumer_kwh_per_day=r.prosumer_kwh_per_day,
    )


@app.get("/api/regions", response_model=list[RegionInfo])
def list_regions() -> list[RegionInfo]:
    return [_region_to_info(r) for r in get_region_store().list()]


@app.get("/api/regions/{name}", response_model=RegionInfo)
def get_region(name: str) -> RegionInfo:
    try:
        return _region_to_info(get_region_store().get(name))
    except KeyError:
        raise HTTPException(404, f"unknown region: {name}")


class SaveRegionRequest(BaseModel):
    name: str = Field(..., min_length=1, pattern=r"^[a-zA-Z0-9_\-]+$")
    description: str = ""
    entries: list[RegionEntryParam]
    prosumer_share: float = Field(0.0, ge=0.0, le=1.0)
    prosumer_kwh_per_day: float = Field(20.0, ge=0.0)


@app.post("/api/regions", response_model=RegionInfo)
def save_region(req: SaveRegionRequest) -> RegionInfo:
    if not req.entries:
        raise HTTPException(400, "entries must not be empty")
    region = RegionMix(
        name=req.name,
        description=req.description or f"Custom region {req.name}",
        source="custom",
        entries=[RegionEntry(profile=e.profile, weight=e.weight) for e in req.entries],
        prosumer_share=req.prosumer_share,
        prosumer_kwh_per_day=req.prosumer_kwh_per_day,
    )
    try:
        get_region_store().save_custom(region)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return _region_to_info(region)


@app.delete("/api/regions/{name}")
def delete_region(name: str) -> dict:
    try:
        get_region_store().delete(name)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"deleted": name}


class NemoStationOut(BaseModel):
    id: str
    name: str
    type: str
    nominal_kv: float
    primary_kv: Optional[float]
    installed_capacity_mw: float
    nuk: Optional[str]
    zone: Optional[str]
    parent_id: Optional[str]
    idriftsatt: Optional[str]
    lat: Optional[float]
    lon: Optional[float]
    mpid_count: int


class NemoStatusOut(BaseModel):
    loaded: bool
    source_filename: Optional[str]
    station_count: int
    mpid_count: int
    nuks: list[str]
    zones: dict[str, int]  # zone → station count
    has_coordinates: bool


def _nemo_status(model: Optional[NemoModel]) -> NemoStatusOut:
    if model is None:
        return NemoStatusOut(loaded=False, source_filename=None, station_count=0, mpid_count=0, nuks=[], zones={}, has_coordinates=False)
    nuks = sorted({s.nuk for s in model.stations if s.nuk})
    zone_counts: dict[str, int] = {}
    for s in model.stations:
        z = classify_zone(s.nuk, s.lat, s.lon) or "Ukjent"
        zone_counts[z] = zone_counts.get(z, 0) + 1
    has_coords = any(s.lat is not None and s.lon is not None for s in model.stations)
    return NemoStatusOut(
        loaded=True,
        source_filename=model.source_filename,
        station_count=len(model.stations),
        mpid_count=len(model.mappings),
        nuks=nuks,
        zones=zone_counts,
        has_coordinates=has_coords,
    )


@app.get("/api/nemo/status", response_model=NemoStatusOut)
def nemo_status() -> NemoStatusOut:
    return _nemo_status(get_nemo_store().load())


@app.post("/api/nemo/import", response_model=NemoStatusOut)
async def nemo_import(file: UploadFile = File(..., description="NEMO Turtle/N-triples/JSON-LD file")) -> NemoStatusOut:
    data = await file.read()
    try:
        model = parse_nemo(data, source_filename=file.filename)
    except Exception as e:
        raise HTTPException(400, f"could not parse NEMO file: {e}")
    if not model.stations:
        raise HTTPException(400, "no stations found in NEMO file (need elb:Stasjon entities)")
    get_nemo_store().save(model)
    return _nemo_status(model)


@app.delete("/api/nemo/import", response_model=NemoStatusOut)
def nemo_clear() -> NemoStatusOut:
    get_nemo_store().clear()
    return _nemo_status(None)


class GenerateRequest(GeneratorParams):
    include_energy: bool = True
    include_voltage: bool = True
    voltage_interval_minutes: int = 60


class JobOut(BaseModel):
    id: str
    status: str
    created_at: float
    updated_at: float
    progress: dict
    error: Optional[str]
    cancel_requested: bool
    params_summary: dict


def _params_summary(params: dict) -> dict:
    """Compact view used in job listings (avoids returning huge nested objects)."""
    return {
        "profile": params.get("profile"),
        "region": params.get("region"),
        "stations": len(params.get("station_ids") or []),
        "mpid_per_station": params.get("mpid_per_station"),
        "locations": params.get("locations"),
        "start": params.get("start"),
        "end": params.get("end"),
        "seed": params.get("seed"),
    }


def _job_to_out(job) -> JobOut:
    return JobOut(
        id=job.id, status=job.status,
        created_at=job.created_at, updated_at=job.updated_at,
        progress=job.progress, error=job.error,
        cancel_requested=job.cancel_requested,
        params_summary=_params_summary(job.params),
    )


@app.post("/api/jobs", response_model=JobOut)
def jobs_create(req: GenerateRequest) -> JobOut:
    if req.end <= req.start:
        raise HTTPException(400, "end must be after start")
    payload = json.loads(req.model_dump_json())
    job_id = submit_job(payload)
    return _job_to_out(get_job_store().load(job_id))


@app.get("/api/jobs", response_model=list[JobOut])
def jobs_list(limit: int = Query(50, ge=1, le=500)) -> list[JobOut]:
    jobs = get_job_store().list()[:limit]
    return [_job_to_out(j) for j in jobs]


@app.get("/api/jobs/{job_id}", response_model=JobOut)
def jobs_get(job_id: str) -> JobOut:
    try:
        return _job_to_out(get_job_store().load(job_id))
    except Exception:
        raise HTTPException(404, f"unknown job: {job_id}")


@app.get("/api/jobs/{job_id}/files")
def jobs_files(job_id: str) -> dict:
    return {"job_id": job_id, "files": get_job_store().list_files(job_id)}


@app.get("/api/jobs/{job_id}/files/{name}")
def jobs_download_file(job_id: str, name: str) -> FileResponse:
    path = get_job_store().file_path(job_id, name)
    if path is None:
        raise HTTPException(404, f"file not found: {name}")
    return FileResponse(str(path), filename=name)


@app.get("/api/jobs/{job_id}/zip")
def jobs_download_zip(job_id: str) -> Response:
    import zipfile
    store = get_job_store()
    files = store.list_files(job_id)
    if not files:
        raise HTTPException(404, "no files produced yet")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for f in files:
            p = store.file_path(job_id, f["name"])
            if p:
                zf.write(p, arcname=f["name"])
    return Response(
        content=buf.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="job_{job_id}.zip"'},
    )


@app.delete("/api/jobs/{job_id}")
def jobs_delete(job_id: str, purge: bool = Query(False, description="If true, also remove files from disk")) -> dict:
    store = get_job_store()
    try:
        job = store.load(job_id)
    except Exception:
        raise HTTPException(404, f"unknown job: {job_id}")
    if job.status == "running":
        store.request_cancel(job_id)
        return {"cancelled": job_id, "purged": False}
    if purge:
        store.delete(job_id)
    return {"cancelled": job_id, "purged": purge}


@app.get("/api/nemo/stations", response_model=list[NemoStationOut])
def nemo_stations(
    nuk: Optional[str] = Query(None, description="Filter by NUK (fylke)"),
    zone: Optional[str] = Query(None, description="Filter by price zone NO1-NO5"),
) -> list[NemoStationOut]:
    model = get_nemo_store().load()
    if model is None:
        return []
    mpid_count_by_station: dict[str, int] = {}
    for m in model.mappings:
        mpid_count_by_station[m.station_id] = mpid_count_by_station.get(m.station_id, 0) + 1
    out: list[NemoStationOut] = []
    for s in model.stations:
        z = classify_zone(s.nuk, s.lat, s.lon)
        if nuk and s.nuk != nuk:
            continue
        if zone and z != zone:
            continue
        out.append(NemoStationOut(
            id=s.id, name=s.name, type=s.type,
            nominal_kv=s.nominal_kv, primary_kv=s.primary_kv,
            installed_capacity_mw=s.installed_capacity_mw,
            nuk=s.nuk, zone=z, parent_id=s.parent_id, idriftsatt=s.idriftsatt,
            lat=s.lat, lon=s.lon,
            mpid_count=mpid_count_by_station.get(s.id, 0),
        ))
    return out


@app.post("/api/profiles/train", response_model=TrainResult)
async def train(
    name: str = Form(..., description="Profile slug (e.g. 'utility_x_household')"),
    description: str = Form(""),
    energy_csv: Optional[UploadFile] = File(None),
    voltage_csv: Optional[UploadFile] = File(None),
) -> TrainResult:
    if energy_csv is None and voltage_csv is None:
        raise HTTPException(400, "upload at least one of energy_csv or voltage_csv")

    # Classify each upload by its columns and route automatically — users
    # sometimes drop the voltage file into the energy slot or vice versa.
    uploads: list[tuple[str, "UploadFile"]] = []
    for label, f in (("energy_csv", energy_csv), ("voltage_csv", voltage_csv)):
        if f is None:
            continue
        cols = peek_columns(f.file)
        kind = classify_csv(cols)
        uploads.append((kind, f))

    energy_file = next((f for k, f in uploads if k == "energy"), None)
    voltage_file = next((f for k, f in uploads if k == "voltage"), None)
    unknown = [f for k, f in uploads if k == "unknown"]
    if unknown:
        raise HTTPException(
            400,
            f"could not classify upload as energy or voltage (columns: {peek_columns(unknown[0].file)})",
        )
    if sum(1 for k, _ in uploads if k == "energy") > 1 or sum(1 for k, _ in uploads if k == "voltage") > 1:
        raise HTTPException(400, "two files of the same type were uploaded; provide at most one energy + one voltage CSV")

    edf = None
    vdf = None
    rows = 0
    locations: set[str] = set()
    if energy_file is not None:
        try:
            energy_file.file.seek(0)
            edf = read_energy_csv(energy_file.file)
        except Exception as e:
            raise HTTPException(400, f"could not parse energy CSV: {e}")
        rows += len(edf)
        locations.update(map(str, edf["LOCATIONID"].unique()))
    if voltage_file is not None:
        try:
            voltage_file.file.seek(0)
            vdf = read_voltage_csv(voltage_file.file)
        except Exception as e:
            raise HTTPException(400, f"could not parse voltage CSV: {e}")
        rows += len(vdf)
        locations.update(map(str, vdf["LOCATIONID"].unique()))

    profile = train_profile(name=name, description=description, energy_df=edf, voltage_df=vdf)
    get_store().save_trained(profile)
    return TrainResult(
        name=profile.name,
        rows_seen=rows,
        locations_seen=len(locations),
        base_kwh_per_day=profile.base_kwh_per_day,
        voltage_nominal=profile.voltage_nominal,
        outage_rate_per_day=profile.outage_rate_per_day,
    )


class GenerateResponse(BaseModel):
    locations: list[str]
    energy_rows: int
    voltage_rows: int
    summary: dict


def _location_ids(n: int) -> list[str]:
    return [f"LOC{i:06d}" for i in range(1, n + 1)]


def _build_event_plans(
    location_ids: list[str],
    n_hours: int,
    params: GeneratorParams,
    rng: np.random.Generator,
) -> dict[str, "object"]:
    return {
        loc: plan_events(
            n_hours=n_hours,
            outages=params.outages,
            outage_duration_minutes_mean=params.outage_duration_minutes_mean,
            overvoltage_events=params.overvoltage_events,
            undervoltage_events=params.undervoltage_events,
            rng=np.random.default_rng(int(rng.integers(0, 2**31))),
        )
        for loc in location_ids
    }


def _resolve_mix(req: "GenerateRequest") -> Optional[RegionMixParam]:
    if req.region_mix is not None:
        return req.region_mix
    if req.region:
        try:
            saved = get_region_store().get(req.region)
        except KeyError:
            raise HTTPException(404, f"unknown region: {req.region}")
        return RegionMixParam(
            name=saved.name,
            description=saved.description,
            entries=[RegionEntryParam(profile=e.profile, weight=e.weight) for e in saved.entries],
            prosumer_share=saved.prosumer_share,
            prosumer_kwh_per_day=saved.prosumer_kwh_per_day,
        )
    return None


def _assign_locations_to_profiles(
    locs: list[str],
    mix: RegionMixParam,
    rng: np.random.Generator,
) -> dict[tuple[str, bool], list[str]]:
    if not mix.entries:
        raise HTTPException(400, "region_mix must contain at least one entry")
    weights = np.array([e.weight for e in mix.entries], dtype=float)
    if weights.sum() <= 0:
        raise HTTPException(400, "region_mix entry weights must sum to > 0")
    weights = weights / weights.sum()
    profile_names = [e.profile for e in mix.entries]
    chosen = rng.choice(profile_names, size=len(locs), p=weights)
    prosumer = rng.random(len(locs)) < mix.prosumer_share
    groups: dict[tuple[str, bool], list[str]] = {}
    for loc, p, has_prod in zip(locs, chosen, prosumer):
        groups.setdefault((str(p), bool(has_prod)), []).append(loc)
    return groups


def _generate_for_profile(
    *,
    locs: list[str],
    profile: Profile,
    req: "GenerateRequest",
    event_plans: dict,
    rng: np.random.Generator,
    production_ratio: float,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    edf = generate_energy_dataset(
        location_ids=locs,
        profile=profile,
        start=req.start,
        end=req.end,
        base_kwh_per_day_override=req.base_kwh_per_day,
        production_ratio=production_ratio,
        noise_sigma_override=req.noise_sigma,
        event_plans={l: event_plans[l] for l in locs},
        rng=rng,
    ) if req.include_energy or req.include_voltage else pd.DataFrame()

    vdf = pd.DataFrame()
    if req.include_voltage:
        vdf = generate_voltage_dataset(
            location_ids=locs,
            profile=profile,
            start=req.start,
            end=req.end,
            interval_minutes=req.voltage_interval_minutes,
            energy_df=edf,
            event_plans={l: event_plans[l] for l in locs},
            voltage_nominal=req.voltage_nominal,
            phase_imbalance_pct=req.phase_imbalance_pct,
            rng=rng,
        )
    return edf, vdf


def _generate_with_mix(
    locs: list[str],
    mix: RegionMixParam,
    req: "GenerateRequest",
    event_plans: dict,
    rng: np.random.Generator,
) -> tuple[pd.DataFrame, pd.DataFrame, dict[str, tuple[str, bool]]]:
    """Common code path for region-mix generation. Returns (edf, vdf, mpid->(profile, is_prosumer))."""
    groups = _assign_locations_to_profiles(locs, mix, rng)
    edf_parts: list[pd.DataFrame] = []
    vdf_parts: list[pd.DataFrame] = []
    assignment: dict[str, tuple[str, bool]] = {}
    for (profile_name, is_prosumer), group_locs in groups.items():
        try:
            profile = get_store().get(profile_name)
        except KeyError:
            raise HTTPException(404, f"unknown profile in region_mix: {profile_name}")
        if is_prosumer:
            profile = dataclasses.replace(
                profile,
                has_production=True,
                production_kwh_per_day=mix.prosumer_kwh_per_day,
            )
        e, v = _generate_for_profile(
            locs=group_locs, profile=profile, req=req, event_plans=event_plans,
            rng=rng, production_ratio=0.0,
        )
        if not e.empty:
            edf_parts.append(e)
        if not v.empty:
            vdf_parts.append(v)
        for loc in group_locs:
            assignment[loc] = (profile_name, is_prosumer)
    edf = pd.concat(edf_parts, ignore_index=True) if edf_parts else pd.DataFrame()
    vdf = pd.concat(vdf_parts, ignore_index=True) if vdf_parts else pd.DataFrame()
    return edf, vdf, assignment


def _generate(
    req: "GenerateRequest",
) -> tuple[pd.DataFrame, pd.DataFrame, list[str], pd.DataFrame]:
    """Returns (energy_df, voltage_df, location_ids, mpid_mapping_df).
    energy_df schema depends on req.energy_format: 'long' = canonical SERIE rows;
    'elhub' = ElHub AMS wide schema.
    mpid_mapping_df is empty in profile/region modes, populated in stations mode.
    """
    if req.end <= req.start:
        raise HTTPException(400, "end must be after start")

    rng = np.random.default_rng(req.seed if req.seed is not None else None)
    mpid_mapping = pd.DataFrame()
    mpid_to_station: dict[str, str] = {}

    if req.station_ids:
        edf, vdf, locs, mpid_mapping = _generate_from_stations(req, rng)
        if not mpid_mapping.empty and "STATION_ID" in mpid_mapping.columns:
            mpid_to_station = dict(zip(mpid_mapping["LOCATIONID"], mpid_mapping["STATION_ID"]))
    else:
        locs = _location_ids(req.locations)
        n_hours = int((req.end - req.start).total_seconds() // 3600)
        event_plans = _build_event_plans(locs, n_hours, req, rng)

        mix = _resolve_mix(req)
        if mix is None:
            try:
                profile = get_store().get(req.profile)
            except KeyError:
                raise HTTPException(404, f"unknown profile: {req.profile}")
            edf, vdf = _generate_for_profile(
                locs=locs, profile=profile, req=req, event_plans=event_plans,
                rng=rng, production_ratio=req.production_ratio,
            )
        else:
            edf, vdf, _ = _generate_with_mix(locs, mix, req, event_plans, rng)

    if not req.include_energy:
        edf = pd.DataFrame()
    elif req.energy_format == "elhub" and not edf.empty:
        edf = to_elhub_format(edf, mpid_to_station=mpid_to_station or None, quality_noise_seed=req.seed)

    return edf, vdf, locs, mpid_mapping


def _generate_from_stations(
    req: "GenerateRequest",
    rng: np.random.Generator,
) -> tuple[pd.DataFrame, pd.DataFrame, list[str], pd.DataFrame]:
    nemo = get_nemo_store().load()
    if nemo is None:
        raise HTTPException(400, "no NEMO model loaded — import one via /api/nemo/import first")
    by_id = nemo.stations_by_id()
    missing = [sid for sid in req.station_ids if sid not in by_id]
    if missing:
        raise HTTPException(400, f"station ids not in NEMO model: {missing[:5]}{'…' if len(missing) > 5 else ''}")

    mix = _resolve_mix(req)
    if mix is None:
        # Single profile across all mpid — wrap as a trivial mix
        try:
            get_store().get(req.profile)
        except KeyError:
            raise HTTPException(404, f"unknown profile: {req.profile}")
        mix = RegionMixParam(
            entries=[RegionEntryParam(profile=req.profile, weight=1.0)],
            prosumer_share=0.0,
            prosumer_kwh_per_day=20.0,
        )

    seed_for_mpid = req.seed if req.seed is not None else int(rng.integers(0, 2**31))
    mpid_pairs = mint_mpid_list(
        station_ids=list(req.station_ids),
        mpid_per_station=req.mpid_per_station,
        prefix=req.mpid_prefix,
        run_seed=seed_for_mpid,
    )
    locs = [m for m, _ in mpid_pairs]
    mpid_to_station = dict(mpid_pairs)

    n_hours = int((req.end - req.start).total_seconds() // 3600)
    event_plans = _build_event_plans(locs, n_hours, req, rng)
    edf, vdf, assignment = _generate_with_mix(locs, mix, req, event_plans, rng)

    constraints = None
    if req.station_constraints:
        constraints = {
            sid: {"min_mw": c.min_mw, "max_mw": c.max_mw, "force_max": c.force_max}
            for sid, c in req.station_constraints.items()
        }
    if constraints and not edf.empty:
        edf, _report = apply_station_constraints(edf, mpid_to_station, constraints)

    mpid_rows = []
    for mpid, sid in mpid_pairs:
        st = by_id[sid]
        prof, is_prosumer = assignment.get(mpid, (req.profile, False))
        mpid_rows.append({
            "LOCATIONID": mpid,
            "MPID": mpid,
            "STATION_ID": sid,
            "STATION_NAME": st.name,
            "NOMINAL_KV": st.nominal_kv,
            "PROFILE": prof,
            "IS_PROSUMER": is_prosumer,
            "SOURCE": "synthetic",
        })
    mapping = pd.DataFrame(mpid_rows)
    return edf, vdf, locs, mapping


def _single_dataset_response(
    df: pd.DataFrame,
    fmt: str,
    filename: str,
) -> Response:
    if fmt == "csv":
        buf = io.StringIO()
        if not df.empty:
            df.to_csv(buf, index=False)
        return Response(
            content=buf.getvalue(),
            media_type="text/csv",
            headers={"Content-Disposition": f'attachment; filename="{filename}.csv"'},
        )
    if fmt == "json":
        if df.empty:
            records: list = []
        else:
            records = df.assign(TIME=df["TIME"].astype(str)).to_dict(orient="records")
        return JSONResponse(records)
    if fmt == "parquet":
        buf = io.BytesIO()
        if not df.empty:
            df.to_parquet(buf, index=False)
        return Response(
            content=buf.getvalue(),
            media_type="application/octet-stream",
            headers={"Content-Disposition": f'attachment; filename="{filename}.parquet"'},
        )
    raise HTTPException(400, f"unknown format: {fmt}")


def _bundle_response(
    edf: pd.DataFrame,
    vdf: pd.DataFrame,
    fmt: str,
    base_name: str,
    mpid_mapping: Optional[pd.DataFrame] = None,
) -> Response:
    if fmt == "json":
        payload = {
            "energy": edf.assign(TIME=edf["TIME"].astype(str)).to_dict(orient="records") if not edf.empty else [],
            "voltage": vdf.assign(TIME=vdf["TIME"].astype(str)).to_dict(orient="records") if not vdf.empty else [],
        }
        if mpid_mapping is not None and not mpid_mapping.empty:
            payload["mpid_mapping"] = mpid_mapping.to_dict(orient="records")
        return JSONResponse(payload)
    if fmt in ("csv", "parquet"):
        import zipfile

        buf = io.BytesIO()
        ext = fmt
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            for name, df in (("energy", edf), ("voltage", vdf), ("mpid_mapping", mpid_mapping)):
                if df is None or df.empty:
                    continue
                inner = io.BytesIO()
                if fmt == "csv":
                    inner.write(df.to_csv(index=False).encode())
                else:
                    df.to_parquet(inner, index=False)
                zf.writestr(f"{name}.{ext}", inner.getvalue())
        return Response(
            content=buf.getvalue(),
            media_type="application/zip",
            headers={"Content-Disposition": f'attachment; filename="{base_name}.zip"'},
        )
    raise HTTPException(400, f"unknown format: {fmt}")


@app.post(
    "/api/generate",
    summary="Generér datasett",
    description=(
        "Genererer syntetisk energi- og spenningsdata. Default returnerer JSON-sammendrag. "
        "Bruk `?format=csv|json|parquet` + `?kind=both|energy|voltage` for å laste ned data. "
        "Med `kind=both` og format=csv/parquet pakkes filene i ZIP (energy.csv + voltage.csv)."
    ),
)
def generate(
    req: GenerateRequest,
    format: Literal["json", "csv", "parquet", "summary"] = Query(
        "summary",
        description="Output-format. 'summary' gir aggregat, andre gir nedlastbart datasett.",
    ),
    kind: Literal["both", "energy", "voltage", "mpid_mapping"] = Query(
        "both",
        description="Hvilket datasett som returneres. 'mpid_mapping' kun tilgjengelig i stasjons-modus.",
    ),
) -> Response:
    edf, vdf, locs, mpid_mapping = _generate(req)
    if format == "summary":
        return JSONResponse(GenerateResponse(
            locations=locs,
            energy_rows=len(edf),
            voltage_rows=len(vdf),
            summary={
                "energy_volume_total": float(edf["VOLUME"].sum()) if "VOLUME" in edf.columns and not edf.empty else 0.0,
                "voltage_mean_l1_avg": float(vdf["L1_AVG"].mean()) if "L1_AVG" in vdf.columns and not vdf.empty else 0.0,
                "outage_hours_seen": int((vdf["L1_AVG"] < 10.0).sum()) if "L1_AVG" in vdf.columns and not vdf.empty else 0,
                "mean_symmetry_pct": float(vdf["SYMMETRY"].mean()) if "SYMMETRY" in vdf.columns and not vdf.empty else 0.0,
                "mpid_mapping_rows": len(mpid_mapping),
            },
        ).model_dump())

    base = f"synthamp_{req.profile}" if not req.station_ids else "synthamp_stations"
    if kind == "energy":
        return _single_dataset_response(edf, format, f"{base}_energy")
    if kind == "voltage":
        return _single_dataset_response(vdf, format, f"{base}_voltage")
    if kind == "mpid_mapping":
        return _single_dataset_response(mpid_mapping, format, f"{base}_mpid_mapping")
    return _bundle_response(edf, vdf, format, base, mpid_mapping=mpid_mapping)


_PREVIEW_TARGET_POINTS = 1500


def _bucket_size(n: int, target: int = _PREVIEW_TARGET_POINTS) -> int:
    return 1 if n <= target else int(np.ceil(n / target))


@app.post("/api/generate/preview")
def preview(req: GenerateRequest) -> dict:
    """Charting payload: bucket-aggregated to ~1500 points spanning the full requested period.

    Aggregations preserve event visibility:
    - L1_MIN: min within bucket (keeps undervoltage / outage dips visible)
    - L1_MAX: max within bucket (keeps overvoltage spikes visible)
    - L_AVG: mean within bucket
    - SYMMETRY: max within bucket
    - VOLUME: sum within bucket
    """
    # Preview always uses long-format for chart aggregation, regardless of user choice.
    preview_req = req.model_copy(update={"energy_format": "long"})
    edf, vdf, locs, _ = _generate(preview_req)
    sample_loc = locs[0] if locs else None

    energy_points: list[dict] = []
    if not edf.empty and sample_loc is not None:
        aplus = edf[(edf["LOCATIONID"] == sample_loc) & (edf["SERIE"] == "A+")].sort_values("TIME").reset_index(drop=True)
        aminus = edf[(edf["LOCATIONID"] == sample_loc) & (edf["SERIE"] == "A-")].sort_values("TIME").reset_index(drop=True)
        if not aplus.empty:
            k = _bucket_size(len(aplus))
            if k == 1:
                aminus_map = dict(zip(aminus["TIME"], aminus["VOLUME"])) if not aminus.empty else {}
                energy_points = [
                    {"time": str(t), "a_plus": float(v), "a_minus": float(aminus_map.get(t, 0.0))}
                    for t, v in zip(aplus["TIME"], aplus["VOLUME"])
                ]
            else:
                buckets = aplus.index // k
                ap = aplus.groupby(buckets).agg(time=("TIME", "first"), volume=("VOLUME", "sum"))
                if not aminus.empty:
                    am = aminus.groupby(aminus.index // k).agg(volume=("VOLUME", "sum"))
                    am = am.reindex(ap.index, fill_value=0.0)
                else:
                    am = pd.DataFrame({"volume": [0.0] * len(ap)}, index=ap.index)
                energy_points = [
                    {"time": str(t), "a_plus": float(v), "a_minus": float(amv)}
                    for t, v, amv in zip(ap["time"], ap["volume"], am["volume"])
                ]

    voltage_points: list[dict] = []
    if not vdf.empty and sample_loc is not None:
        sub = vdf[vdf["LOCATIONID"] == sample_loc].sort_values("TIME").reset_index(drop=True)
        if not sub.empty:
            k = _bucket_size(len(sub))
            if k == 1:
                voltage_points = [
                    {
                        "time": str(r.TIME),
                        "l1_avg": float(r.L1_AVG), "l2_avg": float(r.L2_AVG), "l3_avg": float(r.L3_AVG),
                        "l1_min": float(r.L1_MIN), "l1_max": float(r.L1_MAX),
                        "symmetry": float(r.SYMMETRY),
                    }
                    for r in sub.itertuples(index=False)
                ]
            else:
                buckets = sub.index // k
                agg = sub.groupby(buckets).agg(
                    time=("TIME", "first"),
                    l1_avg=("L1_AVG", "mean"),
                    l2_avg=("L2_AVG", "mean"),
                    l3_avg=("L3_AVG", "mean"),
                    l1_min=("L1_MIN", "min"),
                    l1_max=("L1_MAX", "max"),
                    symmetry=("SYMMETRY", "max"),
                )
                voltage_points = [
                    {
                        "time": str(t),
                        "l1_avg": float(a1), "l2_avg": float(a2), "l3_avg": float(a3),
                        "l1_min": float(mn), "l1_max": float(mx),
                        "symmetry": float(sym),
                    }
                    for t, a1, a2, a3, mn, mx, sym in zip(
                        agg["time"], agg["l1_avg"], agg["l2_avg"], agg["l3_avg"],
                        agg["l1_min"], agg["l1_max"], agg["symmetry"],
                    )
                ]

    return {
        "locations": locs,
        "preview_location": sample_loc,
        "energy_rows": len(edf),
        "voltage_rows": len(vdf),
        "energy_points": energy_points,
        "voltage_points": voltage_points,
        "bucket_minutes": (
            int((vdf["TIME"].iloc[1] - vdf["TIME"].iloc[0]).total_seconds() / 60 * _bucket_size(
                len(vdf[vdf["LOCATIONID"] == sample_loc])
            ))
            if not vdf.empty and sample_loc is not None and len(vdf[vdf["LOCATIONID"] == sample_loc]) > 1
            else None
        ),
    }


@app.post("/api/validate", response_model=ValidationResult)
async def validate_endpoint(
    energy_csv: Optional[UploadFile] = File(None, description="Reference energy CSV"),
    voltage_csv: Optional[UploadFile] = File(None, description="Reference voltage CSV"),
    profile: str = Form("household"),
    locations: int = Form(50),
    start: str = Form(...),
    end: str = Form(...),
    seed: Optional[int] = Form(None),
) -> ValidationResult:
    # Classify each upload by its columns and route automatically — users sometimes drop
    # the voltage file into the energy slot or vice versa. Mirrors the /train endpoint.
    energy_bytes: Optional[bytes] = None
    voltage_bytes: Optional[bytes] = None
    for f in (energy_csv, voltage_csv):
        if f is None:
            continue
        data = await f.read()
        kind = classify_csv(peek_columns(io.BytesIO(data)))
        if kind == "energy":
            energy_bytes = data
        elif kind == "voltage":
            voltage_bytes = data
        else:
            raise HTTPException(
                400,
                f"could not classify upload '{f.filename}' as energy or voltage "
                f"(columns: {peek_columns(io.BytesIO(data))})",
            )

    if energy_bytes is None:
        if voltage_bytes is not None:
            raise HTTPException(
                400,
                "validering trenger en energi-referanse (A+). Filen du lastet opp ser ut som "
                "spenningsdata — last den i spennings-slotten, og legg en energi-CSV i energi-slotten.",
            )
        raise HTTPException(400, "energy_csv is required to validate")

    try:
        real_energy = read_energy_csv(io.BytesIO(energy_bytes))
    except Exception as e:
        raise HTTPException(400, f"could not parse energy CSV: {e}")
    real_voltage = None
    if voltage_bytes is not None:
        try:
            real_voltage = read_voltage_csv(io.BytesIO(voltage_bytes))
        except Exception as e:
            raise HTTPException(400, f"could not parse voltage CSV: {e}")

    req = GenerateRequest(
        locations=locations,
        start=datetime.fromisoformat(start),
        end=datetime.fromisoformat(end),
        profile=profile,
        seed=seed,
    )
    synth_energy, synth_voltage, _, _ = _generate(req)
    return validate_run(
        synth_energy=synth_energy,
        real_energy=real_energy,
        synth_voltage=synth_voltage,
        real_voltage=real_voltage,
    )


@app.get("/api/health")
def health() -> dict:
    return {"status": "ok", "profiles_dir": str(PROFILES_DIR)}


if FRONTEND_DIR.exists() and (FRONTEND_DIR / "index.html").exists():
    app.mount(
        "/assets",
        StaticFiles(directory=str(FRONTEND_DIR / "assets")),
        name="assets",
    )

    @app.get("/")
    def index() -> FileResponse:
        return FileResponse(str(FRONTEND_DIR / "index.html"))

    @app.get("/{path:path}")
    def spa_fallback(path: str) -> FileResponse:
        candidate = FRONTEND_DIR / path
        if candidate.is_file():
            return FileResponse(str(candidate))
        return FileResponse(str(FRONTEND_DIR / "index.html"))
