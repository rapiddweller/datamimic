# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com

"""Time-series iteration helper for the ``<generate>`` element.

Activated by ``start``/``end``/``interval`` attributes on ``<generate>``. Strict
ISO 8601 inputs:

* ``start``, ``end`` -- ISO 8601 datetime (``2026-01-01T00:00:00Z`` etc.)
* ``interval``      -- ISO 8601 duration (``PT1H``, ``PT15M``, ``P1D``, ``PT0.001S``)

Exposes a ``ts`` namespace in the script context per iteration:

* ``ts.now``    -- ``datetime`` of the current tick
* ``ts.step``   -- ``int`` 0..N-1 (position within one series)
* ``ts.series`` -- ``int`` 0..count-1 (which series this row belongs to)

Note on naming: a ``<key name="ts">`` output column would shadow the namespace,
because ``current_product`` overrides ``current_variables`` in the script scope
(so a key can reference its own previously-assigned value). Pick a different
column name for the timestamp, e.g. ``<key name="timestamp" script="ts.now.isoformat()">``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

import isodate


class TimeSeriesConfigError(ValueError):
    """An invalid user time-window attribute, with a stable repair location."""

    def __init__(self, attribute: Literal["start", "end", "interval"], message: str) -> None:
        self.attribute = attribute
        super().__init__(message)

    def __reduce__(self) -> tuple[type[TimeSeriesConfigError], tuple[str, str]]:
        return type(self), (self.attribute, str(self))


@dataclass(frozen=True)
class TimeSeriesNamespace:
    """Per-iteration view exposed as ``ts`` in the script context."""

    now: datetime
    step: int
    series: int


@dataclass(frozen=True)
class TimeSeriesConfig:
    """Parsed ``<generate start/end/interval>`` attributes.

    Built once per ``<generate>`` and reused for every iteration so the ISO
    strings are not re-parsed in the hot loop.
    """

    start: datetime
    interval: timedelta
    ticks_per_series: int

    @classmethod
    def parse(cls, start: str, end: str, interval: str) -> TimeSeriesConfig:
        start_dt = cls._parse_datetime(start, "start")
        end_dt = cls._parse_datetime(end, "end")
        interval_td = cls._parse_duration(interval)
        if (start_dt.utcoffset() is None) != (end_dt.utcoffset() is None):
            raise TimeSeriesConfigError("end", "<generate start/end> must use matching timezone awareness")
        if end_dt <= start_dt:
            raise TimeSeriesConfigError(
                "end", f"<generate end=...> must be after <generate start=...>; got start={start!r}, end={end!r}"
            )
        ticks = int((end_dt - start_dt).total_seconds() // interval_td.total_seconds())
        return cls(start=start_dt, interval=interval_td, ticks_per_series=ticks)

    def row_count(self, series_count: int | None) -> int:
        """An omitted count declares one series. An explicit zero declares none."""
        return self.ticks_per_series * (1 if series_count is None else series_count)

    def at(self, global_idx: int) -> TimeSeriesNamespace:
        """``ts`` namespace for one iteration.

        Loop order is contiguous-per-series: series 0 steps 0..N-1, then series 1, etc.
        This guarantees first-N-stability: the first ticks of series 0 are byte-
        identical regardless of total window length.
        """
        series = global_idx // self.ticks_per_series
        step = global_idx % self.ticks_per_series
        return TimeSeriesNamespace(now=self.start + self.interval * step, step=step, series=series)

    @staticmethod
    def _parse_datetime(value: str, attr: Literal["start", "end"]) -> datetime:
        try:
            return datetime.fromisoformat(value)
        except ValueError as exc:
            raise TimeSeriesConfigError(
                attr,
                f"<generate {attr}=...> must be an ISO 8601 datetime "
                f"(e.g. '2026-01-01T00:00:00Z' or '2026-01-01'), got {value!r}",
            ) from exc

    @staticmethod
    def _parse_duration(value: str) -> timedelta:
        try:
            delta = isodate.parse_duration(value)
        except (isodate.ISO8601Error, OverflowError) as exc:
            raise TimeSeriesConfigError(
                "interval",
                f"<generate interval=...> must be an ISO 8601 duration "
                f"(e.g. 'PT1H', 'PT15M', 'P1D', 'PT0.001S' for ms), got {value!r}",
            ) from exc
        # isodate.parse_duration may return Duration (months/years); we don't accept those
        # because they don't map to a constant-length timedelta. Equally, sub-microsecond
        # inputs (PT0.0000001S etc.) round down to timedelta(0) -- treat both the same way.
        if not isinstance(delta, timedelta) or delta <= timedelta(0):
            raise TimeSeriesConfigError(
                "interval",
                f"<generate interval=...> must be a positive duration of at least 1us "
                f"(datetime.timedelta microsecond floor; months/years are not constant-length "
                f"and not supported); got {value!r}",
            )
        return delta
