from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

from .generator import generate_energy_dataset, generate_voltage_dataset, plan_events
from .profiles import get_store
from .training import read_energy_csv, read_voltage_csv, train_profile


def _ts(s: str) -> datetime:
    return datetime.fromisoformat(s)


def _cmd_list(args: argparse.Namespace) -> int:
    store = get_store(Path(args.data_dir))
    for p in store.list():
        print(f"{p.name:30s}  ({p.source:7s})  {p.base_kwh_per_day:7.1f} kWh/d   {p.description}")
    return 0


def _cmd_generate(args: argparse.Namespace) -> int:
    store = get_store(Path(args.data_dir))
    profile = store.get(args.profile)
    start, end = _ts(args.start), _ts(args.end)
    rng = np.random.default_rng(args.seed)
    locs = [f"LOC{i:06d}" for i in range(1, args.locations + 1)]
    n_hours = int((end - start).total_seconds() // 3600)
    event_plans = {
        loc: plan_events(
            n_hours=n_hours,
            outages=args.outages,
            outage_duration_minutes_mean=args.outage_duration_min,
            overvoltage_events=args.overvoltage_events,
            undervoltage_events=args.undervoltage_events,
            rng=np.random.default_rng(int(rng.integers(0, 2**31))),
        )
        for loc in locs
    }
    edf = generate_energy_dataset(
        location_ids=locs,
        profile=profile,
        start=start,
        end=end,
        base_kwh_per_day_override=args.base_kwh_per_day,
        production_ratio=args.production_ratio,
        noise_sigma_override=None,
        event_plans=event_plans,
        rng=rng,
    )
    vdf = generate_voltage_dataset(
        location_ids=locs,
        profile=profile,
        start=start,
        end=end,
        interval_minutes=args.voltage_interval,
        energy_df=edf,
        event_plans=event_plans,
        voltage_nominal=profile.voltage_nominal,
        phase_imbalance_pct=profile.phase_imbalance_pct,
        rng=rng,
    )
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    edf.to_csv(out_dir / "energy.csv", index=False)
    vdf.to_csv(out_dir / "voltage.csv", index=False)
    print(f"wrote energy ({len(edf)} rows) and voltage ({len(vdf)} rows) to {out_dir}")
    return 0


def _cmd_train(args: argparse.Namespace) -> int:
    store = get_store(Path(args.data_dir))
    edf = read_energy_csv(args.energy_csv) if args.energy_csv else None
    vdf = read_voltage_csv(args.voltage_csv) if args.voltage_csv else None
    profile = train_profile(name=args.name, description=args.description or "", energy_df=edf, voltage_df=vdf)
    path = store.save_trained(profile)
    print(f"trained profile saved to {path}")
    print(json.dumps(profile.to_dict(), indent=2))
    return 0


def main() -> int:
    p = argparse.ArgumentParser(prog="synthamp", description="Synthetic AMS data generator")
    p.add_argument("--data-dir", default="/data/profiles")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("list", help="list profiles")
    s.set_defaults(fn=_cmd_list)

    s = sub.add_parser("generate")
    s.add_argument("--profile", default="household")
    s.add_argument("--locations", type=int, default=10)
    s.add_argument("--start", required=True)
    s.add_argument("--end", required=True)
    s.add_argument("--seed", type=int)
    s.add_argument("--base-kwh-per-day", type=float)
    s.add_argument("--production-ratio", type=float, default=0.0)
    s.add_argument("--outages", type=float, default=2.0, help="Expected number of outages over the selected period")
    s.add_argument("--outage-duration-min", type=float, default=30.0)
    s.add_argument("--overvoltage-events", type=float, default=5.0, help="Expected overvoltage events over the selected period")
    s.add_argument("--undervoltage-events", type=float, default=5.0, help="Expected undervoltage events over the selected period")
    s.add_argument("--voltage-interval", type=int, default=60)
    s.add_argument("--out-dir", default="./out")
    s.set_defaults(fn=_cmd_generate)

    s = sub.add_parser("train")
    s.add_argument("--name", required=True)
    s.add_argument("--description", default="")
    s.add_argument("--energy-csv")
    s.add_argument("--voltage-csv")
    s.set_defaults(fn=_cmd_train)

    args = p.parse_args()
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
