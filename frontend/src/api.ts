export type ProfileInfo = {
  name: string;
  source: "builtin" | "trained";
  description: string;
  base_kwh_per_day: number;
  has_production: boolean;
};

export type RegionEntry = {
  profile: string;
  weight: number;
};

export type RegionMixParam = {
  name?: string;
  description?: string;
  entries: RegionEntry[];
  prosumer_share: number;
  prosumer_kwh_per_day: number;
};

export type RegionInfo = {
  name: string;
  source: "builtin" | "custom";
  description: string;
  entries: RegionEntry[];
  prosumer_share: number;
  prosumer_kwh_per_day: number;
};

export type StationConstraint = { min_mw?: number | null; max_mw?: number | null; force_max?: boolean };

export type GenerateRequest = {
  locations: number;
  start: string;
  end: string;
  interval_minutes?: number;
  profile: string;
  region?: string | null;
  region_mix?: RegionMixParam | null;
  station_ids?: string[] | null;
  mpid_per_station?: number;
  mpid_prefix?: string;
  station_constraints?: Record<string, StationConstraint> | null;
  energy_format?: "long" | "elhub";
  seed?: number | null;
  base_kwh_per_day?: number | null;
  production_ratio?: number;
  noise_sigma?: number | null;
  outages?: number;
  outage_duration_minutes_mean?: number;
  overvoltage_events?: number;
  undervoltage_events?: number;
  voltage_nominal?: number;
  phase_imbalance_pct?: number;
  include_energy?: boolean;
  include_voltage?: boolean;
  voltage_interval_minutes?: number;
};

export type GenerateSummary = {
  locations: string[];
  energy_rows: number;
  voltage_rows: number;
  summary: {
    energy_volume_total: number;
    voltage_mean_l1_avg: number;
    outage_hours_seen: number;
    mean_symmetry_pct: number;
  };
};

export type PreviewResponse = {
  locations: string[];
  preview_location: string | null;
  energy_rows: number;
  voltage_rows: number;
  energy_points: { time: string; a_plus: number; a_minus: number }[];
  voltage_points: {
    time: string;
    l1_avg: number;
    l2_avg: number;
    l3_avg: number;
    l1_min: number;
    l1_max: number;
    symmetry: number;
  }[];
  bucket_minutes: number | null;
};

export type HourlyPoint = { hour: number; synth: number; real: number };
export type DistBin = { bin: number; synth: number; real: number };

export type ValidationResult = {
  energy_ks_stat: number;
  energy_ks_pvalue: number;
  voltage_ks_stat: number | null;
  voltage_ks_pvalue: number | null;
  hourly_profile_correlation: number;
  notes: string[];
  hourly_profile: HourlyPoint[];
  energy_distribution: DistBin[];
  voltage_distribution: DistBin[];
};

async function jsonRequest<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, init);
  if (!res.ok) {
    const text = await res.text();
    throw new Error(`${res.status} ${res.statusText}: ${text}`);
  }
  return res.json();
}

export async function listProfiles(): Promise<ProfileInfo[]> {
  return jsonRequest("/api/profiles");
}

export async function listRegions(): Promise<RegionInfo[]> {
  return jsonRequest("/api/regions");
}

export async function saveRegion(region: {
  name: string;
  description: string;
  entries: RegionEntry[];
  prosumer_share: number;
  prosumer_kwh_per_day: number;
}): Promise<RegionInfo> {
  return jsonRequest("/api/regions", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(region),
  });
}

export async function deleteRegion(name: string): Promise<void> {
  await fetch(`/api/regions/${encodeURIComponent(name)}`, { method: "DELETE" });
}

export type NemoStation = {
  id: string;
  name: string;
  type: string;
  nominal_kv: number;
  primary_kv: number | null;
  installed_capacity_mw: number;
  nuk: string | null;
  zone: string | null;
  parent_id: string | null;
  idriftsatt: string | null;
  lat: number | null;
  lon: number | null;
  mpid_count: number;
};

export type NemoStatus = {
  loaded: boolean;
  source_filename: string | null;
  station_count: number;
  mpid_count: number;
  nuks: string[];
  zones: Record<string, number>;
  has_coordinates: boolean;
};

export async function nemoStatus(): Promise<NemoStatus> {
  return jsonRequest("/api/nemo/status");
}

export async function nemoImport(file: File): Promise<NemoStatus> {
  const fd = new FormData();
  fd.append("file", file);
  return jsonRequest("/api/nemo/import", { method: "POST", body: fd });
}

export async function nemoClear(): Promise<NemoStatus> {
  return jsonRequest("/api/nemo/import", { method: "DELETE" });
}

export async function nemoStations(nuk?: string): Promise<NemoStation[]> {
  const q = nuk ? `?nuk=${encodeURIComponent(nuk)}` : "";
  return jsonRequest(`/api/nemo/stations${q}`);
}

export type Job = {
  id: string;
  status: "pending" | "running" | "done" | "failed" | "cancelled";
  created_at: number;
  updated_at: number;
  progress: {
    total_batches?: number;
    completed_batches?: number;
    total_mpid?: number;
    total_hours?: number;
    rows_written?: number;
    bytes_written?: number;
    phase?: string;
    elapsed_s?: number;
    workers?: number;
  };
  error: string | null;
  cancel_requested: boolean;
  params_summary: {
    profile?: string;
    region?: string;
    stations?: number;
    mpid_per_station?: number;
    locations?: number;
    start?: string;
    end?: string;
    seed?: number;
  };
};

export type JobFile = { name: string; size: number };

export async function createJob(req: GenerateRequest): Promise<Job> {
  return jsonRequest("/api/jobs", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(req),
  });
}

export async function listJobs(): Promise<Job[]> {
  return jsonRequest("/api/jobs");
}

export async function getJob(id: string): Promise<Job> {
  return jsonRequest(`/api/jobs/${id}`);
}

export async function getJobFiles(id: string): Promise<{ files: JobFile[] }> {
  return jsonRequest(`/api/jobs/${id}/files`);
}

export async function cancelJob(id: string, purge: boolean = false): Promise<void> {
  await fetch(`/api/jobs/${id}?purge=${purge}`, { method: "DELETE" });
}

export function jobZipUrl(id: string): string {
  return `/api/jobs/${id}/zip`;
}

export function jobFileUrl(id: string, name: string): string {
  return `/api/jobs/${id}/files/${encodeURIComponent(name)}`;
}

export async function deleteProfile(name: string): Promise<void> {
  await fetch(`/api/profiles/${encodeURIComponent(name)}`, { method: "DELETE" });
}

export async function trainProfile(form: FormData): Promise<unknown> {
  return jsonRequest("/api/profiles/train", { method: "POST", body: form });
}

export async function generateSummary(req: GenerateRequest): Promise<GenerateSummary> {
  return jsonRequest("/api/generate?format=summary", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(req),
  });
}

export async function generatePreview(req: GenerateRequest): Promise<PreviewResponse> {
  return jsonRequest("/api/generate/preview", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(req),
  });
}

export type DownloadKind = "energy" | "voltage" | "both";
export type DownloadFormat = "csv" | "json" | "parquet";

function filenameFromHeader(res: Response, fallback: string): string {
  const cd = res.headers.get("content-disposition") || "";
  const match = cd.match(/filename="([^"]+)"/);
  return match ? match[1] : fallback;
}

export async function downloadKind(
  req: GenerateRequest,
  kind: DownloadKind,
  format: DownloadFormat,
): Promise<void> {
  const url = `/api/generate?format=${format}&kind=${kind}`;
  const res = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(req),
  });
  if (!res.ok) throw new Error(await res.text());
  const blob = await res.blob();
  const ext = format === "json" ? "json" : kind === "both" ? "zip" : format;
  const fallback = `synthamp_${req.profile}_${kind}.${ext}`;
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = filenameFromHeader(res, fallback);
  a.click();
  URL.revokeObjectURL(a.href);
}

export async function validate(form: FormData): Promise<ValidationResult> {
  return jsonRequest("/api/validate", { method: "POST", body: form });
}
