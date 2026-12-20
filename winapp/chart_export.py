"""Chart export: off-screen Pillow redraw to PNG (2x size, about 200 DPI); falls back to SVG without Pillow.

Why not a screenshot: a screenshot only captures screen pixels (and depends on whether the window is covered), and
it looks blurry when pasted into a report. Here the same chart geometry is redrawn off-screen: curves + axes +
legend + title (device name / time range).

**Padding on all four sides** (V3 fix): the on-screen `chart.PAD_*` values are sized for a 14px font; the export uses
larger fonts and also needs a title and legend, so reusing them clipped the X-axis ticks at the canvas edge. The
export therefore uses `chart.PAD_*_EXPORT` (1x base, multiplied by scale); it is still **the same `chart.Layout` and
`chart.layout()`**, just with a different set of padding, so two layouts can never drift apart.
Every text position is measured with `textbbox` before drawing; no hard-coded pixel offsets.

This module does not import tkinter, so it can be unit-tested without a window.
"""
from __future__ import annotations

import os
import time
from typing import Sequence

import chart
from i18n import t

SCALE = 2                    # 2x size
BASE_W, BASE_H = 900.0, 300.0
DPI = 200

COLOR_TEMP = "#c0392b"
COLOR_TARGET = "#2c80c0"
COLOR_POWER = "#00BCD4"
COLOR_GRID = "#eeeeee"
COLOR_TEXT = "#444444"
COLOR_MUTED = "#666666"
BACKGROUND = (255, 255, 255)

try:                          # Pillow is optional: without it only SVG is produced
    from PIL import Image, ImageDraw, ImageFont
    PILLOW_ERR: str | None = None
except Exception as _exc:     # noqa: BLE001
    Image = ImageDraw = ImageFont = None      # type: ignore[assignment]
    PILLOW_ERR = str(_exc)

_FONT_CANDIDATES = ("msyh.ttc", "msyhl.ttc", "simhei.ttf", "segoeui.ttf")


def _font(size: int):
    """Try to get a TrueType font that has CJK glyphs; fall back to Pillow's built-in font."""
    size = max(8, int(size))
    for name in _FONT_CANDIDATES:
        try:
            return ImageFont.truetype(name, size)
        except Exception:     # noqa: BLE001
            continue
    try:
        return ImageFont.load_default(size)
    except Exception:         # noqa: BLE001
        return ImageFont.load_default()


def export_layout(width: int, height: int, scale: float = SCALE) -> chart.Layout:
    """Export layout: shares `chart.layout()` with the screen, only the padding is scaled up.

    On the 2x canvas that is left/right 70 px, top 60 px, bottom 70 px: enough for tick text, axis names, title and legend.
    """
    return chart.layout(width, height,
                        pad_l=chart.PAD_L_EXPORT * scale,
                        pad_r=chart.PAD_R_EXPORT * scale,
                        pad_t=chart.PAD_T_EXPORT * scale,
                        pad_b=chart.PAD_B_EXPORT * scale)


def _title(samples: Sequence[chart.Sample], device_name: str) -> str:
    t0, t1 = min(s.ts for s in samples), max(s.ts for s in samples)
    span = t1 - t0
    fmt = "%H:%M:%S" if span >= 60 else "%M:%S"
    lo = time.strftime(fmt, time.localtime(t0))
    hi = time.strftime(fmt, time.localtime(t1))
    return t("export.title", device=device_name, lo=lo, hi=hi, n=len(samples))


def _measure(draw, text: str, font) -> tuple[float, float]:
    """Measure the real width/height of the text (no hard-coded offsets, so a font/language change never clips)."""
    box = draw.textbbox((0, 0), text, font=font)
    return float(box[2] - box[0]), float(box[3] - box[1])


def _draw_text(draw, xy, text: str, font, fill: str) -> tuple[float, float]:
    """Top-left anchored (measure first, then draw; returns the actual width/height)."""
    draw.text(xy, text, fill=fill, font=font)
    return _measure(draw, text, font)


def _series(samples, axes, lay):
    """Coordinate series for the three curves (temperature/power/target; target is a list of segments)."""
    t0, t1 = min(s.ts for s in samples), max(s.ts for s in samples)
    xs = [chart.x_time(s.ts, t0, t1, lay) for s in samples]
    temps = [chart.y_temp(s.temp, lay, axes.temp_lo, axes.temp_hi) for s in samples]
    powers = [chart.y_power(s.power, lay, axes.power_max) for s in samples]
    target_segments: list[tuple[list[float], list[float]]] = []
    seg_x: list[float] = []
    seg_y: list[float] = []
    for s, x in zip(samples, xs):
        if s.heating:
            seg_x.append(x)
            seg_y.append(chart.y_temp(s.target, lay, axes.temp_lo, axes.temp_hi))
        elif seg_x:
            target_segments.append((seg_x, seg_y))
            seg_x, seg_y = [], []
    if seg_x:
        target_segments.append((seg_x, seg_y))
    return xs, temps, powers, target_segments


def _draw_header(draw, lay, width, scale, title: str, font_title, font_small):
    """Title (top left) + legend (top right); if it doesn't fit, shrink the legend font first, then wrap; never overlap the plot area."""
    title_w, title_h = _draw_text(draw, (lay.left, 6 * scale / 2), title,
                                  font_title, "#111111")
    items = ((COLOR_TEMP, t("export.legend_temp")), (COLOR_TARGET, t("export.legend_target")),
             (COLOR_POWER, t("export.legend_power")))
    swatch = 18 * scale / 2
    gap = 8 * scale / 2
    font_legend = font_small
    for _attempt in range(2):
        widths = [_measure(draw, text, font_legend)[0] for _c, text in items]
        total = sum(swatch + gap + w for w in widths) + gap * (len(items) - 1)
        x = width - 8 * scale / 2 - total
        y = 6 * scale / 2 + title_h + 4 * scale / 2
        if x >= lay.left + title_w + 10 * scale / 2:
            break
        font_legend = _font(int(8 * scale))      # too crowded: shrink the legend by one size
    for (color, text), tw in zip(items, widths):
        mid = y + _measure(draw, text, font_legend)[1] / 2
        draw.line([(x, mid), (x + swatch, mid)], fill=color, width=max(1, int(2 * scale / 2)))
        draw.text((x + swatch + gap, y), text, fill="#555555", font=font_legend)
        x += swatch + gap + tw + gap


def _draw_grid(draw, lay, axes, scale, font_small, width):
    """Grid + left/right ticks (the grid is drawn first so the curves cover it; otherwise a target dashed line
    lying exactly on a grid line would be hidden by it). All text is measured so it stays fully inside the canvas."""
    draw.rectangle([lay.left, lay.top, lay.right, lay.bottom], outline="#dddddd")

    # left axis: temperature (the top tick carries the axis name)
    value = axes.temp_lo
    while value <= axes.temp_hi + 1e-9:
        y = chart.y_temp(value, lay, axes.temp_lo, axes.temp_hi)
        draw.line([(lay.left, y), (lay.right, y)], fill=COLOR_GRID, width=1)
        is_top = value + axes.temp_step > axes.temp_hi
        text = f"{value:g}" + (" ℃" if is_top else "")
        tw, th = _measure(draw, text, font_small)
        draw.text((max(2.0, lay.left - 4 * scale - tw), y - th / 2),
                  text, fill=COLOR_TEMP, font=font_small)
        value += axes.temp_step

    # right axis: power (the top tick carries the axis name)
    for frac in (0.0, 0.5, 1.0):
        val = axes.power_max * frac
        y = chart.y_power(val, lay, axes.power_max)
        text = f"{val:g}" + (" W" if frac == 1.0 else "")
        tw, th = _measure(draw, text, font_small)
        x = min(width - tw - 2, lay.right + 4 * scale)
        draw.text((x, y - th / 2), text, fill=COLOR_POWER, font=font_small)

def _draw_time_axis(draw, lay, samples, scale, font_small):
    """X-axis time ticks (--:-- when there are fewer than 2 samples)."""
    ticks = chart.time_ticks(samples, 5)
    baseline = lay.bottom + 4 * scale
    if not ticks:
        text = "--:--"
        tw, _th = _measure(draw, text, font_small)
        draw.text(((lay.left + lay.right - tw) / 2, baseline), text,
                  fill="#999999", font=font_small)
        return
    for frac, label in ticks:
        x = lay.left + frac * lay.plot_w
        tw, _th = _measure(draw, label, font_small)
        left = min(max(x - tw / 2, 2.0), lay.width - tw - 2.0)
        draw.line([(x, lay.bottom), (x, lay.bottom + 3 * scale)], fill="#bbbbbb")
        draw.text((left, baseline), label, fill=COLOR_MUTED, font=font_small)


def render_png(path: str, samples: Sequence[chart.Sample], device_name: str = "HP20",
               scale: int = SCALE) -> tuple[int, int]:
    """Render the PNG off-screen; returns (width, height) in pixels. Raises RuntimeError without Pillow."""
    if Image is None:
        raise RuntimeError(f"Pillow not available: {PILLOW_ERR}")
    samples = list(samples)
    width = int(BASE_W * scale)
    height = int(BASE_H * scale)
    img = Image.new("RGB", (width, height), BACKGROUND)
    draw = ImageDraw.Draw(img)
    lay = export_layout(width, height, scale)
    axes = chart.dual_axis(samples)
    font_title = _font(int(11 * scale))
    font_small = _font(int(8 * scale))

    _draw_header(draw, lay, width, scale, _title(samples, device_name),
                 font_title, font_small)
    _draw_grid(draw, lay, axes, scale, font_small, width)

    xs, temps, powers, target_segments = _series(samples, axes, lay)
    for seg_x, seg_y in target_segments:
        if len(seg_x) >= 2:
            draw.line(list(zip(seg_x, seg_y)), fill=COLOR_TARGET, width=max(1, scale // 2))
    if len(xs) >= 2:
        draw.line(list(zip(xs, temps)), fill=COLOR_TEMP, width=scale)
        draw.line(list(zip(xs, powers)), fill=COLOR_POWER, width=scale)

    _draw_time_axis(draw, lay, samples, scale, font_small)

    img.save(path, dpi=(DPI, DPI))
    return width, height


def render_svg(path: str, samples: Sequence[chart.Sample],
               device_name: str = "HP20") -> tuple[int, int]:
    """Fallback: hand-built SVG (lossless, scalable). Returns (width, height)."""
    samples = list(samples)
    width = int(BASE_W * SCALE)
    height = int(BASE_H * SCALE)
    lay = export_layout(width, height, SCALE)
    axes = chart.dual_axis(samples)
    xs, temps, powers, target_segments = _series(samples, axes, lay)
    base = 8 * SCALE

    def _pts(px, py):
        return " ".join(f"{x:.1f},{y:.1f}" for x, y in zip(px, py))

    def _text(x, y, body, size, fill, anchor="start"):
        return (f'<text x="{x:.1f}" y="{y:.1f}" font-size="{size}" fill="{fill}" '
                f'text-anchor="{anchor}">{_escape(body)}</text>')

    parts = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}">',
        f'<rect width="100%" height="100%" fill="#ffffff"/>',
        _text(lay.left, 6 * SCALE + base, _title(samples, device_name), 11 * SCALE,
              "#111111"),
        f'<rect x="{lay.left}" y="{lay.top}" width="{lay.plot_w}" '
        f'height="{lay.plot_h}" fill="none" stroke="#dddddd"/>',
    ]
    # left-axis ticks: the top one carries the axis name ℃ (right-aligned text never goes out of bounds)
    value = axes.temp_lo
    while value <= axes.temp_hi + 1e-9:
        y = chart.y_temp(value, lay, axes.temp_lo, axes.temp_hi)
        is_top = value + axes.temp_step > axes.temp_hi
        parts.append(f'<line x1="{lay.left}" y1="{y:.1f}" x2="{lay.right}" '
                     f'y2="{y:.1f}" stroke="#eeeeee"/>')
        parts.append(_text(lay.left - 4 * SCALE, y + base / 2,
                           f"{value:g}" + (" ℃" if is_top else ""), base,
                           COLOR_TEMP, anchor="end"))
        value += axes.temp_step
    # right-axis ticks
    for frac in (0.0, 0.5, 1.0):
        val = axes.power_max * frac
        y = chart.y_power(val, lay, axes.power_max)
        parts.append(_text(lay.right + 4 * SCALE, y + base / 2,
                           f"{val:g}" + (" W" if frac == 1.0 else ""), base,
                           COLOR_POWER))
    # X-axis time ticks (bottom padding is 70px @2x, enough room)
    ticks = chart.time_ticks(samples, 5)
    if ticks:
        for frac, label in ticks:
            x = lay.left + frac * lay.plot_w
            parts.append(_text(x, lay.bottom + 4 * SCALE + base, label, base,
                               COLOR_MUTED, anchor="middle"))
    else:
        parts.append(_text((lay.left + lay.right) / 2, lay.bottom + 4 * SCALE + base,
                           "--:--", base, "#999999", anchor="middle"))
    for seg_x, seg_y in target_segments:
        if len(seg_x) >= 2:
            parts.append(f'<polyline points="{_pts(seg_x, seg_y)}" fill="none" '
                         f'stroke="{COLOR_TARGET}" stroke-width="1" '
                         f'stroke-dasharray="4 3"/>')
    if len(xs) >= 2:
        parts.append(f'<polyline points="{_pts(xs, temps)}" fill="none" '
                     f'stroke="{COLOR_TEMP}" stroke-width="{SCALE}"/>')
        parts.append(f'<polyline points="{_pts(xs, powers)}" fill="none" '
                     f'stroke="{COLOR_POWER}" stroke-width="{SCALE}"/>')
    parts.append("</svg>")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(parts))
    return width, height


def _escape(text: str) -> str:
    return (str(text).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;"))


def save_chart(path: str, samples: Sequence[chart.Sample], device_name: str = "HP20"
               ) -> tuple[bool, str]:
    """Save the chart: returns (success?, one sentence for the status bar).

    - Not enough data -> write no empty chart, just return a hint;
    - .svg -> SVG; .png with Pillow -> PNG; .png without Pillow -> automatically falls back to .svg and says so;
    - No exception is silent: a failure message is returned.
    """
    samples = list(samples)
    if len(samples) < 2:
        return False, t("export.no_data")
    ext = os.path.splitext(path)[1].lower()
    try:
        if ext == ".svg":
            width, height = render_svg(path, samples, device_name=device_name)
            return True, t("export.saved_svg", path=path, w=width, h=height)
        if Image is None:
            svg_path = os.path.splitext(path)[0] + ".svg"
            width, height = render_svg(svg_path, samples, device_name=device_name)
            return True, t("export.fallback_svg", err=PILLOW_ERR, path=svg_path, w=width, h=height)
        width, height = render_png(path, samples, device_name=device_name)
        return True, t("export.saved_png", path=path, w=width, h=height, dpi=DPI)
    except Exception as exc:  # noqa: BLE001
        return False, t("export.failed", err=exc)
