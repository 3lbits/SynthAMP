from __future__ import annotations

import json
import os
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Literal, Optional


JobStatus = Literal["pending", "running", "done", "failed", "cancelled"]


@dataclass
class Job:
    id: str
    status: JobStatus
    created_at: float
    updated_at: float
    params: dict
    progress: dict = field(default_factory=dict)
    error: Optional[str] = None
    cancel_requested: bool = False

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Job":
        return cls(**d)


class JobStore:
    """Disk-backed job state. Each job has its own folder under `data_dir`.

    Layout per job:
        <id>/
            manifest.json  — params + status (rewritten on transitions)
            progress.json  — incremental updates (rewritten frequently)
            *.parquet      — output shards
    """

    def __init__(self, data_dir: Path):
        self.data_dir = data_dir
        self.data_dir.mkdir(parents=True, exist_ok=True)

    def job_dir(self, job_id: str) -> Path:
        return self.data_dir / job_id

    def create(self, params: dict) -> Job:
        job_id = uuid.uuid4().hex[:12]
        now = time.time()
        job = Job(id=job_id, status="pending", created_at=now, updated_at=now, params=params)
        self.job_dir(job_id).mkdir(parents=True, exist_ok=True)
        self._write_manifest(job)
        self._write_progress(job)
        return job

    def list(self) -> list[Job]:
        out: list[Job] = []
        if not self.data_dir.exists():
            return out
        for d in sorted(self.data_dir.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
            if not d.is_dir():
                continue
            try:
                out.append(self.load(d.name))
            except Exception:
                continue
        return out

    def load(self, job_id: str) -> Job:
        manifest = self._read_json(self.job_dir(job_id) / "manifest.json")
        progress = self._read_json(self.job_dir(job_id) / "progress.json", default={})
        manifest["progress"] = progress.get("progress", manifest.get("progress", {}))
        manifest["status"] = progress.get("status", manifest.get("status"))
        manifest["updated_at"] = progress.get("updated_at", manifest.get("updated_at"))
        manifest["cancel_requested"] = progress.get("cancel_requested", False)
        manifest["error"] = progress.get("error", manifest.get("error"))
        return Job.from_dict(manifest)

    def update_progress(self, job_id: str, *, status: Optional[JobStatus] = None, progress: Optional[dict] = None, error: Optional[str] = None) -> None:
        path = self.job_dir(job_id) / "progress.json"
        current = self._read_json(path, default={})
        if status is not None:
            current["status"] = status
        if progress is not None:
            current["progress"] = progress
        if error is not None:
            current["error"] = error
        current["updated_at"] = time.time()
        path.write_text(json.dumps(current, indent=2))

    def request_cancel(self, job_id: str) -> None:
        path = self.job_dir(job_id) / "progress.json"
        current = self._read_json(path, default={})
        current["cancel_requested"] = True
        current["updated_at"] = time.time()
        path.write_text(json.dumps(current, indent=2))

    def is_cancel_requested(self, job_id: str) -> bool:
        progress = self._read_json(self.job_dir(job_id) / "progress.json", default={})
        return bool(progress.get("cancel_requested"))

    def delete(self, job_id: str) -> None:
        import shutil
        d = self.job_dir(job_id)
        if d.exists():
            shutil.rmtree(d)

    def list_files(self, job_id: str) -> list[dict]:
        d = self.job_dir(job_id)
        if not d.exists():
            return []
        out = []
        for f in sorted(d.iterdir()):
            if f.suffix in (".parquet", ".csv"):
                out.append({"name": f.name, "size": f.stat().st_size})
        return out

    def file_path(self, job_id: str, name: str) -> Optional[Path]:
        if "/" in name or ".." in name:
            return None
        p = self.job_dir(job_id) / name
        return p if p.is_file() else None

    def _write_manifest(self, job: Job) -> None:
        (self.job_dir(job.id) / "manifest.json").write_text(json.dumps(job.to_dict(), indent=2))

    def _write_progress(self, job: Job) -> None:
        (self.job_dir(job.id) / "progress.json").write_text(json.dumps({
            "status": job.status,
            "progress": job.progress,
            "updated_at": job.updated_at,
            "cancel_requested": False,
        }, indent=2))

    @staticmethod
    def _read_json(path: Path, default=None) -> dict:
        if not path.exists():
            return default if default is not None else {}
        try:
            return json.loads(path.read_text())
        except Exception:
            return default if default is not None else {}


_store: Optional[JobStore] = None


def get_job_store(data_dir: Optional[Path | str] = None) -> JobStore:
    global _store
    if _store is None or data_dir is not None:
        if data_dir is not None:
            path = Path(data_dir)
        else:
            env = os.environ.get("SYNTHAMP_DATA_DIR")
            path = Path(env) / "jobs" if env else Path("/data/jobs")
        _store = JobStore(path)
    return _store
