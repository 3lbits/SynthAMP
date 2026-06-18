from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Optional

from .parser import NemoModel


_NEMO_FILE = "current.json"


class NemoStore:
    """Persist a single 'current' NEMO model on disk so it survives restarts."""

    def __init__(self, data_dir: Path):
        self.data_dir = data_dir
        self.data_dir.mkdir(parents=True, exist_ok=True)

    @property
    def path(self) -> Path:
        return self.data_dir / _NEMO_FILE

    def has_model(self) -> bool:
        return self.path.exists()

    def load(self) -> Optional[NemoModel]:
        if not self.path.exists():
            return None
        try:
            return NemoModel.from_dict(json.loads(self.path.read_text()))
        except Exception:
            return None

    def save(self, model: NemoModel) -> Path:
        self.path.write_text(json.dumps(model.to_dict(), indent=2))
        return self.path

    def clear(self) -> None:
        self.path.unlink(missing_ok=True)


_store: Optional[NemoStore] = None


def get_nemo_store(data_dir: Optional[Path | str] = None) -> NemoStore:
    global _store
    if _store is None or data_dir is not None:
        if data_dir is not None:
            path = Path(data_dir)
        else:
            env = os.environ.get("SYNTHAMP_DATA_DIR")
            path = Path(env) / "nemo" if env else Path("/data/nemo")
        _store = NemoStore(path)
    return _store
