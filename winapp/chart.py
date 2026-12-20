"""Curve geometry, hit testing and dual-axis data preparation; no tkinter dependency, so it can be unit-tested alone.

One chart, two Y axes: temperature (℃) on the left, power (W) on the right, sharing the X axis and one grid.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Sequence

from i18n import t

PAD_L = 58.0     # left: temperature scale
PAD_R = 58.0     # right: power scale
PAD_T = 18.0
PAD_B = 24.0


@dataclass(frozen=True)
class Sample:
    """One sample of the live status. Temperature from payload[0:2], power from payload[6]."""
    ts: float
    temp: int
    target: int
    power: int
    w2: int
    mode: int
    timer: str = ""       # timer text (MM:SS / OFF) filled in by the caller; chart stays device-agnostic
    mode_text: str = ""   # mode text, likewise filled in by the caller
    timer_label: str = "" # "Heating time" / "Sleep countdown", also filled in by the caller based on the mode
    heating: bool = True  # decided by the caller with hp20_commands.is_heating; no target curve when not heating


@dataclass(frozen=True)
class Layout:
    width: float
    height: float
    left: float      # left edge of the plot area
    right: float     # right edge of the plot area
    top: float
    bottom: float
    plot_w: float
    plot_h: float


@dataclass(frozen=True)
class DualAxis:
    """Data and both ranges for the single dual-axis chart."""
    temps: list[float] = field(default_factory=list)
    powers: list[float] = field(default_factory=list)
    temp_lo: float = 0.0
    temp_hi: float = 0.0
    temp_step: float = 10.0
    power_lo: float = 0.0        # the power axis always starts at 0 (same as the temperature axis)
    power_max: int = 10
    targets: list[float | None] = field(default_factory=list)   # target curve (None when not heating)


# Padding on all four sides for the exported chart (off-screen redraw), in **1x base units**; multiplied by scale.
# The on-screen PAD_* values are sized for a 14px font; the export uses larger fonts and also needs room for the
# title and legend, so it has its own set, but **still shares the same Layout struct and layout() function** so that
# "two layouts drifting apart" cannot happen.
PAD_L_EXPORT = 35.0
PAD_R_EXPORT = 35.0
PAD_T_EXPORT = 30.0
PAD_B_EXPORT = 35.0


def layout(width: float, height: float, pad_l: float = PAD_L, pad_r: float = PAD_R,
           pad_t: float = PAD_T, pad_b: float = PAD_B) -> Layout:
    width = max(float(width), 140.0)
    height = max(float(height), 100.0)
    left, right = pad_l, width - pad_r
    top, bottom = pad_t, height - pad_b
    return Layout(width=width, height=height, left=left, right=right,
                  top=top, bottom=bottom,
                  plot_w=max(right - left, 10.0), plot_h=max(bottom - top, 10.0))


def nice_bounds(lo: float, hi: float, target_ticks: int = 5) -> tuple[float, float, float]:
    """Expand the interval to whole ticks; returns (lo, hi, step)."""
    span = max(float(hi) - float(lo), 1e-6)
    for cand in (1, 2, 5, 10, 20, 25, 50, 100, 200, 250, 500, 1000):
        if span / cand <= target_ticks:
            step = float(cand)
            break
    else:
        step = span / target_ticks
    lo2 = (int(lo // step)) * step if lo >= 0 else -((-int(lo // step)) * step)
    hi2 = int(-(-hi // step)) * step
    if hi2 <= lo2:
        hi2 = lo2 + step
    return lo2, hi2, step


def power_bound(samples: Sequence[Sample], floor: int = 10) -> int:
    peak = max((s.power for s in samples), default=0)
    for cand in (10, 20, 50, 65, 100, 140, 150, 200, 300, 500, 1000):
        if cand >= peak:
            return max(cand, floor)
    return max(peak, floor)


AXIS_MIN = 0.0        # both axes have their lower bound fixed at 0 (user's request)


def dual_axis(samples: Sequence[Sample], temp_margin: float = 5.0) -> DualAxis:
    """Split the samples into (temperature series, power series, left-axis range, right-axis range).

    Lower bound fixed at 0: temperature and power both start at 0; the upper bound still adapts to the data (with
    some margin). The temperature lower bound used to follow the data, so stopped and heating sections got local
    ranges like 44-56 and 54-66, the slope of the same chart meant something different as data changed, and the
    user could not tell "how many degrees it rose".
    """
    samples = list(samples)
    if not samples:
        return DualAxis()
    temps = [float(s.temp) for s in samples]
    powers = [float(s.power) for s in samples]
    # When not heating, the target temperature is a stale device value: neither drawn nor allowed to stretch the range
    heating_targets = [float(s.target) for s in samples if s.heating]
    targets: list[float | None] = [float(s.target) if s.heating else None for s in samples]
    top = max(temps + heating_targets) if (temps or heating_targets) else AXIS_MIN
    lo, hi, step = nice_bounds(AXIS_MIN, top + temp_margin)
    return DualAxis(temps=temps, powers=powers, temp_lo=lo, temp_hi=hi,
                    temp_step=step, power_lo=AXIS_MIN,
                    power_max=power_bound(samples), targets=targets)


def viewport(samples: Sequence[Sample], limit: int) -> list[Sample]:
    if limit > 0 and len(samples) > limit:
        return list(samples)[-limit:]
    return list(samples)


def x_of(index: int, count: int, lay: Layout) -> float:
    if count <= 1:
        return lay.left
    return lay.left + index / (count - 1) * lay.plot_w


def x_time(ts: float, t0: float, t1: float, lay: Layout) -> float:
    """Real timestamp -> canvas x (the X axis is time, not sample index)."""
    span = t1 - t0
    if span <= 0:
        return lay.left
    frac = min(max((float(ts) - t0) / span, 0.0), 1.0)
    return lay.left + frac * lay.plot_w


# Granularity thresholds for time ticks (seconds)
TICK_SUB_SECOND_SPAN = 10.0      # <= 10 s: 3 ticks + 0.1 s precision
TICK_MINUTE_SPAN = 60.0          # <= 60 s: 4 ticks + MM:SS; longer: 5 ticks + HH:MM:SS


def _time_label(stamp: float, span: float) -> str:
    """Time label: span <=10s uses MM:SS.d (0.1 s), <=60s uses MM:SS, otherwise HH:MM:SS.

    In a window of a few seconds, second precision inevitably collides (28:46 would appear twice in a row), so short spans get 0.1 s.
    """
    if span <= TICK_SUB_SECOND_SPAN:
        tenth = round(float(stamp) * 10) / 10
        whole = int(tenth)
        frac = int(round((tenth - whole) * 10))
        return f"{time.strftime('%M:%S', time.localtime(whole))}.{frac}"
    if span <= TICK_MINUTE_SPAN:
        return time.strftime("%M:%S", time.localtime(stamp))
    return time.strftime("%H:%M:%S", time.localtime(stamp))


def _tick_count(span: float) -> int:
    """Tick count adapts to the span: shorter means fewer (few and accurate beats crowded repeated labels)."""
    if span <= TICK_SUB_SECOND_SPAN:
        return 3
    if span <= TICK_MINUTE_SPAN:
        return 4
    return 5


def time_ticks(samples: Sequence[Sample], n: int = 5) -> list[tuple[float, str]]:
    """X-axis time ticks: returns [(x_ratio 0..1, label)], 3-5 depending on the span, with labels **strictly distinct**.

    - Uses each sample's real ts (does not look at the poll interval, never uses the index as time);
    - Count: <=10s three, <=60s four, longer five; `n` is kept only for old callers and does not affect the count;
    - Labels are de-duplicated after generation (first one kept) so they strictly increase; if only one is left, fall back to the two end points;
    - Fewer than 2 samples, or all timestamps equal (no span), returns [] and the UI shows "--:--".
    """
    samples = list(samples)
    if len(samples) < 2:
        return []
    ts = [float(s.ts) for s in samples]
    t0, t1 = min(ts), max(ts)
    span = t1 - t0
    if span <= 0:
        return []
    count = _tick_count(span)
    ticks: list[tuple[float, str]] = []
    seen: set[str] = set()
    for i in range(count):
        frac = i / (count - 1)
        label = _time_label(t0 + span * frac, span)
        if label in seen:
            continue                      # second precision collided: drop the duplicate
        seen.add(label)
        ticks.append((frac, label))
    if len(ticks) <= 1:
        return [(0.0, _time_label(t0, span)), (1.0, _time_label(t1, span))]
    return ticks


def hit_time(x: float, lay: Layout, samples: Sequence[Sample]) -> Sample | None:
    """Canvas x -> the sample nearest in time (crosshair and tooltip are aligned by time)."""
    samples = list(samples)
    if not samples:
        return None
    frac = (float(x) - lay.left) / lay.plot_w
    if frac < -0.02 or frac > 1.02:
        return None
    frac = min(max(frac, 0.0), 1.0)
    ts = [float(s.ts) for s in samples]
    target = min(ts) + (max(ts) - min(ts)) * frac
    return min(samples, key=lambda s: abs(float(s.ts) - target))


def y_temp(value: float, lay: Layout, lo: float, hi: float) -> float:
    span = max(hi - lo, 1e-6)
    frac = (value - lo) / span
    frac = min(max(frac, 0.0), 1.0)
    return lay.bottom - frac * lay.plot_h


def y_power(value: float, lay: Layout, pmax: float) -> float:
    """The right-axis power uses the same plot area, just with a different range."""
    span = max(pmax, 1e-6)
    frac = min(max(value / span, 0.0), 1.0)
    return lay.bottom - frac * lay.plot_h


def hit_index(x: float, lay: Layout, count: int) -> int | None:
    """Canvas x -> data point index. Zooming/range changes only affect the layout, not this conversion."""
    if count <= 0:
        return None
    if count == 1:
        return 0
    frac = (float(x) - lay.left) / lay.plot_w
    if frac < -0.02 or frac > 1.02:
        return None
    frac = min(max(frac, 0.0), 1.0)
    return int(round(frac * (count - 1)))


def hit_sample(x: float, samples: Sequence[Sample], lay: Layout) -> Sample | None:
    idx = hit_index(x, lay, len(samples))
    if idx is None:
        return None
    return samples[idx]


# ---------------------------------------------------------------- power bar
POWER_BAR_COLORS = ((50.0, "#2e7d32"), (80.0, "#f57c00"), (100.01, "#c62828"))


def power_bar(percent: float) -> tuple[float, str]:
    """Output power share -> (fill ratio 0..1, colour). Thresholds: <50% green / <80% orange / otherwise red."""
    pct = min(max(float(percent), 0.0), 100.0)
    color = POWER_BAR_COLORS[-1][1]
    for limit, candidate in POWER_BAR_COLORS:
        if pct < limit:
            color = candidate
            break
    return pct / 100.0, color


def readout_rows(sample: Sample, unit: str = "℃") -> list[tuple[str, str]]:
    """Tooltip content (key, value); the UI only lays it out. Temperature and power together."""
    return [
        (t("chart.time"), _clock(sample.ts)),
        (t("chart.cur_temp"), f"{sample.temp} {unit}"),
        (t("chart.target_temp"), f"{sample.target} {unit}"),
        (t("chart.cur_power"), f"{sample.power} W"),
        (sample.timer_label or t("status.timer"), sample.timer or "--"),
        (t("chart.mode"), sample.mode_text or f"{sample.mode}"),
    ]


def _clock(ts: float) -> str:
    import time as _t
    return _t.strftime("%H:%M:%S", _t.localtime(ts))
