from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass
class EventPlan:
    """Hour-resolution boolean masks describing fault windows for one location."""

    outage: np.ndarray  # bool[T]
    overvoltage: np.ndarray  # bool[T]
    undervoltage: np.ndarray  # bool[T]


def plan_events(
    n_hours: int,
    *,
    outages: float,
    outage_duration_minutes_mean: float,
    overvoltage_events: float,
    undervoltage_events: float,
    rng: np.random.Generator,
) -> EventPlan:
    outage = np.zeros(n_hours, dtype=bool)
    n_out = rng.poisson(outages)
    for _ in range(int(n_out)):
        start = rng.integers(0, max(1, n_hours - 1))
        dur_minutes = max(1.0, rng.exponential(outage_duration_minutes_mean))
        dur_hours = max(1, int(np.ceil(dur_minutes / 60.0)))
        outage[start:start + dur_hours] = True

    overvoltage = _spike_mask(n_hours, overvoltage_events, rng)
    undervoltage = _spike_mask(n_hours, undervoltage_events, rng)
    return EventPlan(outage=outage, overvoltage=overvoltage, undervoltage=undervoltage)


def _spike_mask(n_hours: int, expected: float, rng: np.random.Generator) -> np.ndarray:
    mask = np.zeros(n_hours, dtype=bool)
    n = int(rng.poisson(expected))
    if n == 0 or n_hours == 0:
        return mask
    idx = rng.integers(0, n_hours, size=n)
    mask[idx] = True
    return mask
