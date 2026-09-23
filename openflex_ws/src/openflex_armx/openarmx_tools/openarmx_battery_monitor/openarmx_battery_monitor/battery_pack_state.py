#!/usr/bin/env python3

import math
from dataclasses import dataclass
from typing import Sequence


def _valid_soc(value: float) -> bool:
    return math.isfinite(value) and 0.0 <= value <= 100.0


@dataclass(frozen=True)
class PackSocSummary:
    pack_count: int
    pack_socs: tuple[float, ...]
    combined_soc: float
    source: str


def make_pack_summary(
    pack_socs: Sequence[float],
    source: str,
    capacities: Sequence[float] | None = None,
) -> PackSocSummary:
    socs = tuple(float(value) for value in pack_socs if _valid_soc(float(value)))
    if not socs:
        return PackSocSummary(0, (), math.nan, source)

    combined = sum(socs) / len(socs)
    if capacities is not None and len(capacities) == len(socs):
        weights = tuple(float(value) for value in capacities)
        if all(math.isfinite(value) and value > 0.0 for value in weights):
            combined = sum(soc * weight for soc, weight in zip(socs, weights)) / sum(weights)

    return PackSocSummary(len(socs), socs, combined, source)


def decode_parallel_pack_registers(
    values: Sequence[int],
    fallback_soc: float,
    capacities: Sequence[float] | None = None,
) -> PackSocSummary | None:
    """Decode registers #206, #207 and #208 from the parallel-pack BMS."""
    if len(values) < 3:
        return None

    master_soc, slave_soc, work_mode = values[:3]
    master = float(master_soc) if 0 <= master_soc <= 100 else fallback_soc

    if work_mode == 0 and _valid_soc(master):
        return make_pack_summary((master,), "parallel_registers")
    if work_mode == 1 and _valid_soc(master) and 0 <= slave_soc <= 100:
        return make_pack_summary(
            (master, float(slave_soc)),
            "parallel_registers",
            capacities=capacities,
        )
    return None


def snapshot_is_current(
    *,
    has_snapshot: bool,
    age_sec: float,
    consecutive_failures: int,
    offline_after_failures: int,
    max_age_sec: float,
) -> bool:
    """Return whether a cached snapshot may still be published as online."""
    return (
        has_snapshot
        and consecutive_failures < max(1, int(offline_after_failures))
        and math.isfinite(age_sec)
        and 0.0 <= age_sec <= max(0.0, float(max_age_sec))
    )


class PackSocTracker:
    """Debounce one/two-pack topology changes while retaining the latest SOC values."""

    def __init__(self, confirmations: int = 2) -> None:
        self._confirmations = max(1, int(confirmations))
        self._confirmed_count = 0
        self._candidate_count = 0
        self._candidate_hits = 0
        self._latest_summary: PackSocSummary | None = None

    @property
    def pack_count(self) -> int:
        return self._confirmed_count

    def update(self, proposed: PackSocSummary) -> bool:
        if proposed.pack_count not in (1, 2):
            return False

        if proposed.pack_count == self._confirmed_count:
            self._candidate_count = 0
            self._candidate_hits = 0
            self._latest_summary = proposed
            return False

        if proposed.pack_count != self._candidate_count:
            self._candidate_count = proposed.pack_count
            self._candidate_hits = 1
        else:
            self._candidate_hits += 1

        if self._candidate_hits < self._confirmations:
            return False

        self._confirmed_count = proposed.pack_count
        self._candidate_count = 0
        self._candidate_hits = 0
        self._latest_summary = proposed
        return True

    def combined_soc(self, fallback_soc: float) -> float:
        if self._latest_summary is None:
            return fallback_soc
        if self._latest_summary.pack_count != self._confirmed_count:
            return fallback_soc
        return self._latest_summary.combined_soc
