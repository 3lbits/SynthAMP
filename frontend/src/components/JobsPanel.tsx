import { useEffect, useState } from "react";
import {
  Job,
  JobFile,
  cancelJob,
  getJobFiles,
  jobFileUrl,
  jobZipUrl,
  listJobs,
} from "../api";

const STATUS_COLOR: Record<Job["status"], string> = {
  pending: "#8390a0",
  running: "#5fd2c7",
  done: "#5fd2c7",
  failed: "#ef6360",
  cancelled: "#f0a155",
};

function formatBytes(n?: number): string {
  if (!n) return "0";
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(0)} KB`;
  if (n < 1024 * 1024 * 1024) return `${(n / 1024 / 1024).toFixed(1)} MB`;
  return `${(n / 1024 / 1024 / 1024).toFixed(2)} GB`;
}

function formatRows(n?: number): string {
  return (n ?? 0).toLocaleString();
}

function formatTime(ts: number): string {
  return new Date(ts * 1000).toLocaleString("nb-NO");
}

function ProgressBar({ done, total }: { done: number; total: number }) {
  const pct = total > 0 ? (done / total) * 100 : 0;
  return (
    <div style={{ background: "var(--panel-2)", height: 6, borderRadius: 3, overflow: "hidden" }}>
      <div style={{ width: `${pct}%`, height: "100%", background: "var(--accent)", transition: "width 0.3s" }} />
    </div>
  );
}

function JobRow({ job, onRefresh }: { job: Job; onRefresh: () => void }) {
  const [expanded, setExpanded] = useState(false);
  const [files, setFiles] = useState<JobFile[] | null>(null);
  const p = job.progress;
  const rate = p.elapsed_s && p.rows_written ? p.rows_written / p.elapsed_s : 0;

  async function loadFiles() {
    setFiles((await getJobFiles(job.id)).files);
  }

  async function onCancel() {
    if (!confirm(`Avbryt jobb ${job.id}?`)) return;
    await cancelJob(job.id, false);
    onRefresh();
  }

  async function onDelete() {
    if (!confirm(`Slette jobb ${job.id} og alle filer?`)) return;
    await cancelJob(job.id, true);
    onRefresh();
  }

  return (
    <div style={{ background: "var(--panel-2)", padding: 12, borderRadius: 4, marginBottom: 8 }}>
      <div style={{ display: "flex", alignItems: "center", gap: 12, flexWrap: "wrap" }}>
        <code style={{ fontSize: 11, color: "var(--muted)" }}>{job.id}</code>
        <span style={{ color: STATUS_COLOR[job.status], fontWeight: 600, fontSize: 12, textTransform: "uppercase" }}>
          {job.status}
        </span>
        <span style={{ fontSize: 12, color: "var(--muted)" }}>{formatTime(job.created_at)}</span>
        <span style={{ fontSize: 12, marginLeft: "auto" }}>
          {job.params_summary.stations
            ? `${job.params_summary.stations} stasjoner × ${job.params_summary.mpid_per_station} mpid`
            : `${job.params_summary.locations ?? 0} lokasjoner`}
        </span>
      </div>

      {job.status === "running" && p.total_batches != null && (
        <div style={{ marginTop: 8 }}>
          <ProgressBar done={p.completed_batches ?? 0} total={p.total_batches} />
          <div style={{ fontSize: 11, color: "var(--muted)", marginTop: 4 }}>
            batch {p.completed_batches ?? 0}/{p.total_batches} · {p.workers ?? 1} workers · {formatRows(p.rows_written)} rader · {formatBytes(p.bytes_written)} · {rate > 0 ? `${(rate / 1000).toFixed(0)}k rad/s` : "..."}
          </div>
        </div>
      )}

      {(job.status === "done" || job.status === "cancelled") && (
        <div style={{ fontSize: 12, color: "var(--muted)", marginTop: 6 }}>
          {formatRows(p.rows_written)} rader · {formatBytes(p.bytes_written)} · {p.elapsed_s?.toFixed(1) ?? 0}s
        </div>
      )}

      {job.status === "failed" && (
        <pre style={{ marginTop: 6, fontSize: 11, color: "var(--warn)", whiteSpace: "pre-wrap", maxHeight: 120, overflow: "auto" }}>
          {job.error}
        </pre>
      )}

      <div style={{ marginTop: 10, display: "flex", gap: 6, flexWrap: "wrap" }}>
        {job.status === "running" && (
          <button className="btn-secondary" onClick={onCancel} style={{ padding: "4px 10px", fontSize: 12 }}>
            Avbryt
          </button>
        )}
        {(job.status === "done" || job.status === "cancelled") && (p.bytes_written ?? 0) > 0 && (
          <a className="btn-primary" href={jobZipUrl(job.id)} style={{ padding: "4px 10px", fontSize: 12, textDecoration: "none" }}>
            Last ned ZIP
          </a>
        )}
        <button
          className="btn-secondary"
          onClick={() => {
            setExpanded(!expanded);
            if (!expanded) loadFiles();
          }}
          style={{ padding: "4px 10px", fontSize: 12 }}
        >
          {expanded ? "Skjul filer" : "Vis filer"}
        </button>
        {job.status !== "running" && (
          <button className="btn-secondary" onClick={onDelete} style={{ padding: "4px 10px", fontSize: 12 }}>
            Slett
          </button>
        )}
      </div>

      {expanded && files && (
        <div style={{ marginTop: 8, fontSize: 12 }}>
          {files.length === 0 ? (
            <span style={{ color: "var(--muted)" }}>Ingen filer ennå.</span>
          ) : (
            <table>
              <tbody>
                {files.map((f) => (
                  <tr key={f.name}>
                    <td style={{ width: "70%" }}>
                      <a href={jobFileUrl(job.id, f.name)}>{f.name}</a>
                    </td>
                    <td style={{ textAlign: "right" }}>{formatBytes(f.size)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      )}
    </div>
  );
}

export default function JobsPanel() {
  const [jobs, setJobs] = useState<Job[]>([]);
  const [error, setError] = useState<string | null>(null);

  async function refresh() {
    try {
      setJobs(await listJobs());
    } catch (e) {
      setError(String(e));
    }
  }

  useEffect(() => {
    refresh();
    const id = setInterval(refresh, 1500);
    return () => clearInterval(id);
  }, []);

  return (
    <div className="panel">
      <h2>Jobber</h2>
      <p style={{ color: "var(--muted)", fontSize: 13 }}>
        Bakgrunnsjobber kjører chunked og flusher Parquet-shards direkte til <code>/data/jobs/&lt;id&gt;/</code>.
        Du kan laste ned alt som ZIP, eller individuelle filer mens jobben fortsatt kjører.
      </p>
      {error && <div className="error">{error}</div>}
      {jobs.length === 0 ? (
        <div style={{ color: "var(--muted)", fontSize: 13 }}>Ingen jobber ennå — start en fra Generér-fanen.</div>
      ) : (
        jobs.map((j) => <JobRow key={j.id} job={j} onRefresh={refresh} />)
      )}
    </div>
  );
}
