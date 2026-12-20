#!/usr/bin/env python3
"""ALIENTEK HP20 heating plate: Windows Bluetooth controller (bleak + Tkinter).

    python atk_hp20.py              # real BLE: scan -> connect -> handshake -> poll
    python atk_hp20.py --sim        # in-process simulated device, full workflow without hardware
    python atk_hp20.py --selftest   # non-GUI end-to-end self-test (simulated device)
    python atk_hp20.py --smoke 5    # open the window, run 5 seconds, close and print a verdict
    python atk_hp20.py --scan-only  # scan only and print the device table
    python atk_hp20.py --address AA:BB:CC:DD:EE:FF      # skip scanning, connect directly
    python atk_hp20.py --name HP20                      # find by name
    python atk_hp20.py --lang zh                        # original Chinese interface (default: English)

Field meanings follow the real-device measurements (see the top of hp20_commands.py): payload[0:2] is the current temperature,
payload[3:5] is constantly 200 and only diagnostic; U1: there is no stop command, the stop button is always disabled.

Threading model: bleak and device-layer callbacks all fire in AsyncRunner's own asyncio thread and are posted to a
queue.Queue, consumed on the main thread via Tk's after(), so the UI never blocks on BLE IO.
"""
from __future__ import annotations

import argparse
import asyncio
import collections
import os
import queue
import re
import sys
import time
import traceback

import chart
import chart_export
import framediag
import framing
import hp20_commands as hc
from connection import (EVT_STAGE, ConnectEvent, ConnectionManager,
                        not_broadcast_hint, pick_unique_candidate)
from hp20_device import DeviceInfo, Hp20Device
from i18n import LANGS, set_lang, t
from logs import (CsvRecorder, FrameLogger, default_logs_dir, legacy_logs_hint,
                  make_recorder)
from selftest import run_selftest
from sim_device import SimTransport
from transport import AsyncRunner, BleTransport, ScanResult

try:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
    _TK_ERR: str | None = None
except Exception as _exc:  # noqa: BLE001
    tk = None  # type: ignore[assignment]
    filedialog = messagebox = ttk = None  # type: ignore[assignment]
    _TK_ERR = str(_exc)

MONO = ("Consolas", 10)
CHART_WINDOW = 400
# U1 was solved by real-device measurement: there is no separate stop command; the equivalent is setting the T5 target below the current temperature.
FOLLOW_THRESHOLD = 0.999      # yview()[1] at or above this counts as "at the bottom"
TAB_DIAG = 6                  # index of the connection diagnostics tab in the notebook (don't write a bare 6)
TAB_DEVICE = 4                # device tab (where the diagnostics snapshot lives)
# CSV drop-down: the labels may change; the logic only uses the **index key**
CSV_KIND_LABEL_KEYS = ("csv.kind_full", "csv.kind_compact")
CSV_KIND_KEYS = ("full", "compact")
TEXT_MAX_LINES = 2000         # line limit for the raw-frame and diagnostics text boxes (long runs don't slow down)
DEBUG_MIN_INTERVAL = 0.5      # the diagnostics panel is rewritten at most 2x/second (rewriting every frame makes the scroll position jump)


def csv_kind_labels() -> tuple[str, ...]:
    """CSV drop-down labels in the current language (same order as CSV_KIND_KEYS)."""
    return tuple(t(key) for key in CSV_KIND_LABEL_KEYS)


def scroll_at_bottom(yview_end: float, threshold: float = FOLLOW_THRESHOLD) -> bool:
    return float(yview_end) >= threshold


def should_follow(manual_follow: bool, yview_end: float,
                  threshold: float = FOLLOW_THRESHOLD) -> bool:
    """Follow the newest frame? Only if enabled by hand AND the view is at the bottom (scrolled up = reading history = don't follow)."""
    return bool(manual_follow) and scroll_at_bottom(yview_end, threshold)


POLL_MIN_S, POLL_MAX_S = 0.05, 5.0
GAP_MIN_S, GAP_MAX_S = 0.0, 1.0


def parse_interval(text: str, lo: float, hi: float) -> float | None:
    """Convert entry text to a float within [lo, hi]; returns None if invalid or out of range.

    User feedback: typed values had no effect (only ▲▼ worked), so both entry paths (Enter / focus-out) must go through here.
    """
    try:
        value = float(str(text).strip())
    except (TypeError, ValueError):
        return None
    if value != value or value in (float("inf"), float("-inf")):
        return None
    if not (lo <= value <= hi):
        return None
    return value


def clamp_or_reject_temp(text) -> tuple[bool, int | None, str]:
    """Validate a temperature entry (pure function): returns (valid, integer value, reason for the user).

    The manual's control range is 40-350℃. Negative numbers must be stopped at this layer: -1 used to be packed by pack_i16 as 0xFFFF,
    which the device shows unsigned as 655, so the user saw "I set -1 and got 655℃".
    """
    lo, hi = hc.TEMP_MIN_C, hc.TEMP_MAX_C
    try:
        value = float(str(text).strip())
    except (TypeError, ValueError):
        return False, None, t("temp.range_nan", lo=f"{lo:g}", hi=f"{hi:g}")
    if value != value or value in (float("inf"), float("-inf")):
        return False, None, t("temp.range_nan", lo=f"{lo:g}", hi=f"{hi:g}")
    if not (lo <= value <= hi):
        return False, None, t("temp.range_got", lo=f"{lo:g}", hi=f"{hi:g}",
                              value=str(text).strip() or t("temp.empty"))
    return True, int(round(value)), ""


def link_button_states(connected: bool, connecting: bool = False) -> tuple[str, str]:
    """Return the ttk states of (connect button, disconnect button).

    After disconnecting / failing / finishing a scan, "Connect" must be usable, or the user is locked out (phase L bug).
    While connecting the "Connect" button **stays usable**: its text becomes "Cancel connect" and one click interrupts
    (user feedback: after picking the wrong device the only option was to wait out the full 45 s budget).
    """
    if connected:
        return "disabled", "normal"
    if connecting:
        return "normal", "disabled"
    return "normal", "disabled"


def connect_button_text(connecting: bool, connected: bool = False) -> str:
    """Text of the connect button: "Cancel connect" while in progress."""
    return t("top.cancel_connect") if (connecting and not connected) else t("top.connect")


def button_width(base: int, *texts: str) -> int:
    """ttk width in characters: at least `base` (sized for the Chinese UI), but wide enough for the longest text."""
    return max(base, *(len(text) + 2 for text in texts))


COLOR_TEMP = "#c0392b"
COLOR_TARGET = "#2c80c0"
COLOR_POWER = "#00BCD4"   # cyan: distinct from the red temperature line (user feedback: orange looked too much like the temperature line)


def _ts() -> str:
    return time.strftime("%H:%M:%S")


def should_auto_connect(opts) -> bool:
    """Connect automatically whenever --address / --name (or --sim) is given.

    Bug fix: it used to check only --sim, so "--address X --smoke 40" and starting with an address
    never started a connection at all (connected=False / samples=0).
    """
    return bool(getattr(opts, "sim", False) or getattr(opts, "address", None)
                or getattr(opts, "name", None))


def should_smoke_heat(opts) -> bool:
    """In a smoke run on the simulated device, start some heating so the output shows temperature/power changing."""
    smoke = getattr(opts, "smoke", None)
    return bool(getattr(opts, "sim", False) and smoke and smoke >= 3)


def schedule_startup(opts, schedule, *, auto_connect, smoke_heat, smoke_done) -> None:
    """Startup scheduling decisions (schedule can be replaced in unit tests; in the app it is root.after)."""
    if should_auto_connect(opts):
        schedule(150, auto_connect)
    if getattr(opts, "smoke", None):
        if should_smoke_heat(opts):
            schedule(1600, smoke_heat)
        schedule(int(opts.smoke * 1000), smoke_done)


def looks_like_address(text: str) -> bool:
    parts = (text or "").split(":")
    return len(parts) == 6 and all(len(p) == 2 for p in parts)


def make_transport(sim: bool):
    return SimTransport() if sim else BleTransport()


# ====================================================================== read-only probe
async def _wait_first_status(device: Hp20Device, timeout: float = 6.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if device.status is not None:
            return device.status
        await asyncio.sleep(0.05)
    return None


async def _probe_async(opts, transport=None, emit=print,
                     status_timeout: float = 6.0) -> int:
    """Read-only check of a real device without the GUI: connect -> identify -> read four parameter sets -> print one status frame -> exit.

    **Never writes**: only sends 0x00 (identify) / 0x04 / 0x07 / 0x0C / 0x09 / 0x0A (polling).
    Exit code: 0 = OK; 1 = device present but data/status abnormal; 2 = not connected (CI can treat it as skipped).
    """
    target = opts.probe
    address = target if looks_like_address(target) else None
    name_hint = None if address else target
    transport = transport if transport is not None else make_transport(opts.sim)
    device = Hp20Device(transport, dev_id=opts.dev_id, family=opts.family,
                        timeout=opts.timeout, tick=hc.TIMEOUT_TICK_S,
                        write_gap=opts.gap, poll_interval=opts.poll, retries=opts.retries)
    rx: list[bytes] = []

    def on_frame(direction: str, data: bytes) -> None:
        if direction == "RX":
            rx.append(bytes(data))

    device.on_frame = on_frame
    manager = ConnectionManager(transport, device, address=address, name_hint=name_hint,
                                max_retries=opts.connect_retries)
    started = time.monotonic()
    emit(t("probe.banner", target=target))
    try:
        if not await manager.connect():
            # Exit code meaning unchanged: linked but identification failed / wrong model = 1 (device present but abnormal),
            # link never came up = 2 (CI can treat it as skipped).
            if device.open_failure == "not_hp20" and device.info is not None:
                emit(t("probe.ident", type=device.info.device_type) + "  "
                     f"dev_header=0x{device.info.dev_header:04X}")
                emit(t("probe.not_hp20", type=device.info.device_type))
                return 1
            if device.open_failure == "no_reply":
                emit(t("probe.ident_no_reply"))
                return 1
            emit(t("probe.connect_failed", err=manager.last_error or t("probe.unknown_reason")))
            emit(not_broadcast_hint())
            emit(t("probe.exit2"))
            return 2
        info = device.info
        if info is None:
            emit(t("probe.ident_no_reply"))
            return 1
        emit(t("probe.address", address=manager.last_address or target,
               secs=f"{time.monotonic() - started:.1f}"))
        emit(t("probe.ident", type=info.device_type) + f"  dev_header=0x{info.dev_header:04X}"
             f"  polling={device.polling}")
        if not info.is_hp20:
            emit(t("probe.not_hp20", type=info.device_type))
            return 1
        ok = True
        presets = await device.read_presets()
        emit(t("probe.presets", values=presets))
        ok &= presets is not None
        reflow = await device.read_reflow()
        emit(t("probe.reflow", values=reflow))
        ok &= reflow is not None
        repair = await device.read_repair()
        emit(t("probe.repair", values=repair))
        ok &= repair is not None
        dev_name = await device.read_name()
        emit(t("probe.name", name=repr(dev_name)))
        ok &= dev_name is not None
        status = await _wait_first_status(device, status_timeout)
        if status is None:
            emit(t("probe.no_status", secs=f"{status_timeout:g}"))
            return 1
        raw = rx[-1] if rx else b""
        emit(t("probe.status", hex=framing.to_hex(raw), summary=status.summary()))
        emit(t("probe.readonly_note"))
        emit(t("probe.total", secs=f"{time.monotonic() - started:.1f}"))
        return 0 if ok else 1
    finally:
        try:
            await manager.disconnect()
        except Exception:  # noqa: BLE001
            pass


def _probe(opts) -> int:
    return asyncio.run(_probe_async(opts))


# ====================================================================== GUI
class Hp20App:
    def __init__(self, root, opts) -> None:
        self.root = root
        self.opts = opts
        self.events: queue.Queue = queue.Queue()
        self.runner = AsyncRunner()
        self.runner.start()
        self.logger = FrameLogger(opts.log)
        # A disk-write failure is reported only once, and via the queue: it must never drag the event pump down the logger's call stack
        self.logger.on_error = lambda msg: self.events.put(("sys", msg))
        self.transport = make_transport(opts.sim)
        self.device = Hp20Device(self.transport, dev_id=opts.dev_id, family=opts.family,
                                 timeout=opts.timeout, write_gap=opts.gap,
                                 poll_interval=opts.poll, retries=opts.retries)
        self.conn = ConnectionManager(self.transport, self.device,
                                      address=opts.address, name_hint=opts.name,
                                      max_retries=opts.connect_retries)
        self.scan_results: list[ScanResult] = []
        self.samples: collections.deque = collections.deque(maxlen=6000)
        self.csv: CsvRecorder | None = None
        self.connected = False
        self._connecting = False
        self._ticker_job: str | None = None
        self._pump_job: str | None = None
        self.raw_follow = True
        self.identified_ok: bool | None = None
        self.sample_count = 0
        self._power_pct = 0.0
        self._last_status = None
        self.tx_count = 0
        self.rx_count = 0
        self._chart_dirty = False
        # The frame the user pinned from the "Raw frame console" (direction, raw frame, time); only changed by the user
        self._pinned_frame: tuple[str, bytes, str] | None = None
        self._last_tx: tuple[bytes, str] | None = None    # (raw frame, time): the send side's own latest frame
        self._last_rx: tuple[bytes, str] | None = None    # same for the receive side; the two never overwrite each other (else TX/RX keep swapping places)
        self._debug_dirty = True
        self._debug_cache = ""
        self._debug_rendered_at = 0.0
        self._debug_timer = None
        self._reconnect_tries = 0
        self._reconnects_ok = 0
        self._cursor_x: float | None = None
        self._hover_job = None
        self._closing = False
        self.preset_vars: dict[int, tk.StringVar] = {}
        self.reflow_vars: list[tk.StringVar] = []
        self.repair_vars: list[tk.StringVar] = []
        self._wire_callbacks()
        self._build_ui()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self._pump_job = self.root.after(80, self._pump)
        self._log_sys(t("app.mode_log", mode=self.transport.describe(),
                        header=f"{opts.dev_id | (opts.family << 8):04X}"))
        logs_dir = default_logs_dir()
        self._log_sys(t("app.logs_dir", path=logs_dir))
        legacy = legacy_logs_hint(logs_dir)
        if legacy:
            self._log_sys(legacy)
        schedule_startup(opts, self.root.after,
                         auto_connect=self._auto_connect,
                         smoke_heat=self._smoke_heat,
                         smoke_done=self._smoke_done)

    # ------------------------------------------------------------ callback wiring
    def _wire_callbacks(self) -> None:
        self.device.on_status = lambda s: self.events.put(("status", s))
        self.device.on_frame = lambda d, b: self.events.put(("frame", (d, b)))
        self.device.on_system = lambda s: self.events.put(("sys", s))
        self.device.on_params = lambda k, v, silent=False: self.events.put(
            ("params", (k, v, silent)))
        self.device.on_identified = lambda i: self.events.put(("identified", i))
        self.conn.on_event = lambda e: self.events.put(("conn_event", e))
        self.transport.on_system = lambda s: self.events.put(("sys", s))

    # ------------------------------------------------------------ UI
    def _build_ui(self) -> None:
        self.root.title(f"{t('app.title')}  [{self.transport.describe()}]")
        self.root.geometry("1180x880")
        self.root.minsize(1000, 700)      # phase P: the device tab etc. must not be cut off at 1000x700

        top = ttk.Frame(self.root, padding=(8, 6))
        top.pack(fill="x")
        ttk.Label(top, text=t("top.device")).pack(side="left")
        self.device_var = tk.StringVar()
        # width is the minimum; it expands into spare space so longer English labels still fit at 1000 px
        self.device_box = ttk.Combobox(top, textvariable=self.device_var, width=30,
                                       state="readonly")
        self.device_box.pack(side="left", padx=(4, 6), fill="x", expand=True)
        self.scan_btn = ttk.Button(top, text=t("top.scan"), width=button_width(7, t("top.scan")),
                                   command=self._on_scan)
        self.scan_btn.pack(side="left")
        self.connect_btn = ttk.Button(top, text=t("top.connect"),
                                      width=button_width(7, t("top.connect"), t("top.cancel_connect")),
                                      command=self._on_connect)
        self.connect_btn.pack(side="left", padx=4)
        self.disconnect_btn = ttk.Button(top, text=t("top.disconnect"),
                                         width=button_width(7, t("top.disconnect")), state="disabled",
                                        command=self._on_disconnect)
        self.disconnect_btn.pack(side="left")
        self.reconnect_btn = ttk.Button(top, text=t("top.rescan_connect"),
                                        width=button_width(16, t("top.rescan_connect")),
                                        command=self._on_rescan_connect)
        self.reconnect_btn.pack(side="left", padx=4)
        self.link_var = tk.StringVar(value=t("conn.idle"))
        ttk.Label(top, textvariable=self.link_var).pack(side="left", padx=10)

        self.notebook = ttk.Notebook(self.root)
        self.notebook.pack(fill="both", expand=True, padx=8, pady=(0, 4))
        self._build_monitor_tab()
        self._build_heat_tab()
        self._build_reflow_tab()
        self._build_repair_tab()
        self._build_device_tab()
        self._build_raw_tab()
        self._build_diag_tab()
        self.notebook.bind("<<NotebookTabChanged>>", lambda _e: self._on_tab_changed())

        bar = ttk.Frame(self.root, padding=(10, 4))
        bar.pack(fill="x")
        self.stats_var = tk.StringVar(value="TX 0 / RX 0")
        ttk.Label(bar, textvariable=self.stats_var).pack(side="left")
        self.rate_var = tk.StringVar(value=t("bar.rate", poll=f"{self.opts.poll:.3f}",
                                             gap=f"{self.opts.gap:.3f}"))
        ttk.Label(bar, textvariable=self.rate_var).pack(side="left", padx=12)
        self.csv_var = tk.StringVar(value=t("csv.not_recording"))
        ttk.Label(bar, textvariable=self.csv_var).pack(side="left", padx=12)
        self.tip_var = tk.StringVar(value=t("bar.ready"))
        self._warn_tip = ""
        self.tip_label = ttk.Label(bar, textvariable=self.tip_var, foreground="#555")
        self.tip_label.pack(side="right")
        # Any non-warning text written here automatically resets the colour to the normal grey
        self.tip_var.trace_add("write", lambda *_a: self._on_tip_changed())

    @staticmethod
    def _wrap_label(widget, width: int, pad: int = 24) -> None:
        """Set wraplength from the container width so long text neither blows up the window nor gets cut off."""
        try:
            widget.configure(wraplength=max(200, int(width) - pad))
        except Exception:  # noqa: BLE001
            pass

    def _build_monitor_tab(self) -> None:
        tab = ttk.Frame(self.notebook, padding=8)
        self.notebook.add(tab, text=t("tab.monitor"))
        self.monitor_tab = tab

        big = ttk.Frame(tab)
        big.pack(fill="x", pady=(0, 4))
        self.cur_var = tk.StringVar(value="--.-")
        self.tgt_var = tk.StringVar(value="--.-")
        self.mode_var = tk.StringVar(value=t("conn.idle"))
        for col, (title, var, color) in enumerate((
                (t("mon.cur_temp"), self.cur_var, COLOR_TEMP),
                (t("mon.target_temp"), self.tgt_var, "#2c3e50"),
                (t("mon.mode"), self.mode_var, "#1f6f3f"))):
            box = ttk.LabelFrame(big, text=title, padding=6)
            box.grid(row=0, column=col, sticky="nsew", padx=4)
            big.columnconfigure(col, weight=1)
            ttk.Label(box, textvariable=var, font=("Consolas", 24, "bold"),
                      foreground=color).pack(anchor="center")

        # Output power share bar (= output power / supply power, same calculation as power_pct)
        bar_row = ttk.Frame(tab)
        bar_row.pack(fill="x", pady=(2, 2))
        self.power_pct_var = tk.StringVar(value=t("mon.power_share", pct="--"))
        ttk.Label(bar_row, textvariable=self.power_pct_var,
                  foreground="#333", width=button_width(22, t("mon.power_share", pct="100"))).pack(side="left")
        self.power_bar = tk.Canvas(bar_row, height=14, background="#eeeeee",
                                   highlightthickness=1, highlightbackground="#cccccc")
        self.power_bar.pack(side="left", fill="x", expand=True, padx=(2, 6))
        self.power_bar.bind("<Configure>", lambda _e: self._draw_power_bar())

        self.diag_var = tk.StringVar(
            value=t("mon.diag_idle"))
        ttk.Label(tab, textvariable=self.diag_var, foreground="#555").pack(anchor="w")

        info = ttk.Frame(tab)
        info.pack(fill="x", pady=(2, 0))
        self.chart_info_var = tk.StringVar(value=t("mon.chart_waiting"))
        ttk.Label(info, textvariable=self.chart_info_var, foreground="#555").pack(side="left")
        ttk.Button(info, text=t("mon.clear_chart"), command=self._clear_chart).pack(side="right")
        ttk.Button(info, text=t("mon.save_chart"), width=button_width(10, t("mon.save_chart")),
                   command=self._on_save_chart).pack(side="right", padx=6)
        ttk.Label(info, text=t("mon.gap_label")).pack(side="right", padx=(10, 2))
        self.gap_var = tk.StringVar(value=f"{self.opts.gap:.3f}")
        gap = ttk.Spinbox(info, from_=GAP_MIN_S, to=GAP_MAX_S, increment=0.005, width=6,
                          textvariable=self.gap_var, command=self._apply_gap)
        gap.pack(side="right")
        gap.bind("<Return>", lambda _e: self._apply_gap())
        gap.bind("<FocusOut>", lambda _e: self._apply_gap())
        ttk.Label(info, text=t("mon.poll_label")).pack(side="right", padx=(10, 2))
        self.poll_var = tk.StringVar(value=f"{self.opts.poll:.3f}")
        poll = ttk.Spinbox(info, from_=POLL_MIN_S, to=POLL_MAX_S, increment=0.025, width=6,
                           textvariable=self.poll_var, command=self._apply_poll)
        poll.pack(side="right")
        # User feedback: typed values had no effect (only ▲▼ worked) -> commit on both Enter and focus-out
        poll.bind("<Return>", lambda _e: self._apply_poll())
        poll.bind("<FocusOut>", lambda _e: self._apply_poll())
        self.poll_spin, self.gap_spin = poll, gap

        # CSV recording controls (moved from the raw-frame tab to the monitor tab, next to the chart)
        csv_row = ttk.Frame(tab)
        csv_row.pack(fill="x", pady=(0, 2))
        ttk.Label(csv_row, text="CSV:").pack(side="left")
        self.csv_kind_var = tk.StringVar(value=csv_kind_labels()[0])
        self.csv_kind_box = ttk.Combobox(csv_row, textvariable=self.csv_kind_var,
                                         width=button_width(6, *csv_kind_labels()),
                                         state="readonly", values=csv_kind_labels())
        self.csv_kind_box.current(0)
        self.csv_kind_box.pack(side="left", padx=(2, 6))
        self.csv_btn = ttk.Button(csv_row, text=t("csv.start"),
                                  width=button_width(10, t("csv.start"), t("csv.stop")),
                                  command=self._toggle_csv)
        self.csv_btn.pack(side="left")
        ttk.Label(csv_row, text=t("csv.kind_hint"),
                  foreground="#888").pack(side="left", padx=8)

        self.chart = tk.Canvas(tab, background="#fdfdfd", height=360,
                               highlightthickness=1, highlightbackground="#cccccc",
                               cursor="crosshair")
        self.chart.pack(fill="both", expand=True, pady=6)
        self.chart.bind("<Configure>", lambda _e: self._redraw_chart())
        self.chart.bind("<Motion>", self._on_chart_motion)
        self.chart.bind("<Leave>", self._on_chart_leave)

    def _build_heat_tab(self) -> None:
        tab = ttk.Frame(self.notebook, padding=10)
        self.notebook.add(tab, text=t("tab.heat"))

        t5 = ttk.LabelFrame(tab, text=t("heat.t5_box"), padding=8)
        t5.pack(fill="x", pady=(0, 8))
        self.target_var = tk.StringVar(value="60")
        self._temp_last = {"target": "60"}       # on invalid input, revert to the last valid value
        ttk.Entry(t5, textvariable=self.target_var, width=8,
                  font=("Consolas", 16)).pack(side="left")
        ttk.Label(t5, text="℃", font=("Segoe UI", 12)).pack(side="left", padx=(2, 10))
        self.t5_btn = ttk.Button(t5, text=t("heat.set_target"), width=button_width(13, t("heat.set_target")),
                                command=self._on_set_target)
        self.t5_btn.pack(side="left")

        pre = ttk.LabelFrame(tab, text=t("heat.presets_box"), padding=8)
        pre.pack(fill="x", pady=(0, 8))
        for i, name in enumerate(hc.PRESET_NAMES):
            is_stop_channel = (i == hc.STOP_CHANNEL)
            label = t("heat.stop_channel_label", name=name) if is_stop_channel else f"{name}:"
            ttk.Label(pre, text=label).grid(row=0, column=i * 3, sticky="e", padx=(8, 2))
            var = tk.StringVar(value="0" if is_stop_channel else "--")
            self.preset_vars[i] = var
            self._temp_last[f"preset{i}"] = var.get()
            entry = ttk.Entry(pre, textvariable=var, width=7, font=("Consolas", 12))
            entry.grid(row=0, column=i * 3 + 1, padx=2)
            # The T4 preset is fixed at 0℃: it never heats and may not be rewritten
            ttk.Button(pre, text=t("heat.write"), width=button_width(6, t("heat.write")),
                       state="disabled" if is_stop_channel
                       else "normal",
                       command=lambda idx=i: self._on_write_preset(idx)).grid(
                row=0, column=i * 3 + 2, padx=(2, 6))
        ttk.Button(pre, text=t("heat.read_presets"), command=self._on_read_presets).grid(
            row=1, column=0, columnspan=4, sticky="w", pady=(8, 0))
        ttk.Label(pre, foreground="#a05a00",
                  text=t("heat.t4_note")
                  ).grid(row=2, column=0, columnspan=13, sticky="w", pady=(4, 0))

        run = ttk.LabelFrame(tab, text=t("heat.channel_box"), padding=8)
        run.pack(fill="x", pady=(0, 8))
        ttk.Label(run, text=t("heat.channel")).pack(side="left")
        self.channel_var = tk.IntVar(value=0)
        for ch in range(3):          # the official APP has only T1/T2/T3; T4 is the stop channel
            ttk.Radiobutton(run, text=f"T{ch + 1}", value=ch,
                            variable=self.channel_var,
                            command=self._update_channel_hint).pack(side="left", padx=2)
        self.custom_target_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(run, text=t("heat.custom_target"), variable=self.custom_target_var,
                        command=self._update_channel_hint).pack(side="left", padx=(10, 2))
        self.channel_hint_var = tk.StringVar(value=t("heat.channel_hint", n=1, preset="--℃"))
        ttk.Label(run, textvariable=self.channel_hint_var,
                  foreground="#1f6f3f").pack(side="left", padx=(4, 10))
        self.start_btn = ttk.Button(run, text=t("heat.start"), width=button_width(12, t("heat.start")),
                                    command=self._on_start_heating)
        self.start_btn.pack(side="left", padx=(14, 4))
        self.stop_btn = ttk.Button(run, text=t("heat.stop"), width=button_width(20, t("heat.stop")),
                                   command=self._on_stop_heating)
        self.stop_btn.pack(side="left", padx=4)

        self.heat_var = tk.StringVar(value=t("heat.idle"))
        ttk.Label(tab, textvariable=self.heat_var, font=("Segoe UI", 11)).pack(anchor="w")

    def _build_reflow_tab(self) -> None:
        tab = ttk.Frame(self.notebook, padding=10)
        self.notebook.add(tab, text=t("tab.reflow"))

        box = ttk.LabelFrame(tab, text=t("reflow.box"), padding=8)
        box.pack(fill="x")
        stages = (t("reflow.stage_ph"), t("reflow.stage_sk"), t("reflow.stage_rf"), t("reflow.stage_cl"))
        for i, stage in enumerate(stages):
            ttk.Label(box, text=t("ui.label_colon", label=stage)).grid(row=i, column=0, sticky="e", padx=(4, 2))
            # The manual's range is written right next to each entry so the user doesn't have to remember it
            ttk.Label(box, text=hc.field_range_text(hc.REFLOW_FIELDS[i * 2])).grid(
                row=i, column=1, sticky="e")
            temp_var = tk.StringVar(value="--")
            self.reflow_vars.append(temp_var)
            ttk.Entry(box, textvariable=temp_var, width=8, font=MONO).grid(
                row=i, column=2, padx=(2, 12))
            ttk.Label(box, text=hc.field_range_text(hc.REFLOW_FIELDS[i * 2 + 1])).grid(
                row=i, column=3, sticky="e")
            time_var = tk.StringVar(value="--")
            self.reflow_vars.append(time_var)
            ttk.Entry(box, textvariable=time_var, width=8, font=MONO).grid(
                row=i, column=4, padx=(2, 12))

        act = ttk.Frame(tab)
        act.pack(fill="x", pady=8)
        ttk.Button(act, text=t("reflow.write"), width=button_width(12, t("reflow.write")),
                   command=self._on_write_reflow).pack(side="left")
        ttk.Button(act, text=t("reset.button"), width=button_width(14, t("reset.button")),
                   command=self._on_reset_reflow).pack(side="left", padx=6)
        ttk.Button(act, text=t("reflow.read"), width=button_width(12, t("reflow.read")),
                   command=self._on_read_reflow).pack(
            side="left", padx=6)
        ttk.Button(act, text=t("heat.stop"), width=button_width(20, t("heat.stop")),
                   command=self._on_stop_heating).pack(side="left", padx=6)
        self.reflow_var = tk.StringVar(value=t("reflow.idle"))
        # own row under the buttons: the status text is too long to share a row at 1000 px
        ttk.Label(tab, textvariable=self.reflow_var,
                  font=("Segoe UI", 11, "bold")).pack(anchor="w", pady=(0, 4))

    def _build_repair_tab(self) -> None:
        tab = ttk.Frame(self.notebook, padding=10)
        self.notebook.add(tab, text=t("tab.repair"))

        box = ttk.LabelFrame(tab, text=t("repair.box"), padding=8)
        box.pack(fill="x")
        for i, (name, unit) in enumerate(hc.repair_labels()):
            col = 0 if i % 2 == 0 else 2
            lo, hi, _u = hc.FIELD_LIMITS[hc.REPAIR_FIELDS[i]]
            ttk.Label(box, text=t("ui.label_colon", label=f"{name} {lo:g}–{hi:g}{unit}")).grid(
                row=i // 2, column=col, sticky="e", padx=(4, 2))
            var = tk.StringVar(value="--")
            self.repair_vars.append(var)
            ttk.Entry(box, textvariable=var, width=8, font=MONO).grid(
                row=i // 2, column=col + 1, padx=(2, 12))

        act = ttk.Frame(tab)
        act.pack(fill="x", pady=8)
        ttk.Button(act, text=t("repair.write"), width=button_width(12, t("repair.write")),
                   command=self._on_write_repair).pack(side="left")
        ttk.Button(act, text=t("reset.button"), width=button_width(14, t("reset.button")),
                   command=self._on_reset_repair).pack(side="left", padx=6)
        ttk.Button(act, text=t("repair.read"), width=button_width(12, t("repair.read")),
                   command=self._on_read_repair).pack(
            side="left", padx=6)
        ttk.Button(act, text=t("heat.stop"), width=button_width(20, t("heat.stop")),
                   command=self._on_stop_heating).pack(side="left", padx=6)
        self.repair_state_var = tk.StringVar(value=t("repair.idle"))
        # own row under the buttons: the status text is too long to share a row at 1000 px
        ttk.Label(tab, textvariable=self.repair_state_var,
                  font=("Segoe UI", 11, "bold")).pack(anchor="w", pady=(0, 4))

    def _build_device_tab(self) -> None:
        tab = ttk.Frame(self.notebook, padding=10)
        self.notebook.add(tab, text=t("tab.device"))
        self.device_tab = tab

        info = ttk.LabelFrame(tab, text=t("dev.ident_box"), padding=8)
        info.pack(fill="x")
        # grid + weight: a narrow window can't push content out of view (phase P bug: the right side of the device-header line was cut off)
        info.columnconfigure(0, weight=1)
        self.ident_var = tk.StringVar(value=t("dev.not_identified"))
        ttk.Label(info, textvariable=self.ident_var, font=("Segoe UI", 12, "bold"),
                  justify="left").grid(row=0, column=0, sticky="ew")
        self.ident_detail_var = tk.StringVar(value=t("dev.ident_detail_idle"))
        self.ident_detail_label = ttk.Label(info, textvariable=self.ident_detail_var,
                                            foreground="#555", justify="left")
        self.ident_detail_label.grid(row=1, column=0, sticky="ew", pady=(2, 0))
        ttk.Button(info, text=t("dev.identify"), command=self._on_identify).grid(
            row=2, column=0, sticky="w", pady=(6, 0))
        info.bind("<Configure>",
                  lambda e: self._wrap_label(self.ident_detail_label, e.width))

        name = ttk.LabelFrame(tab, text=t("dev.name_box"), padding=8)
        name.pack(fill="x", pady=8)
        self.name_var = tk.StringVar(value="")
        ttk.Entry(name, textvariable=self.name_var, width=26, font=MONO).pack(side="left")
        ttk.Button(name, text=t("dev.read"), width=button_width(8, t("dev.read")),
                   command=self._on_read_name).pack(side="left", padx=6)
        ttk.Button(name, text=t("heat.write"), width=button_width(8, t("heat.write")),
                   command=self._on_write_name).pack(side="left")

        detail = ttk.LabelFrame(tab, text=t("dev.detail_box"), padding=8)
        detail.pack(fill="both", expand=True)
        detail.rowconfigure(1, weight=1)
        detail.columnconfigure(0, weight=1)
        dbar = ttk.Frame(detail)
        dbar.grid(row=0, column=0, sticky="ew")
        ttk.Button(dbar, text=t("dev.copy_all"), width=button_width(10, t("dev.copy_all")),
                   command=self._copy_debug).pack(side="left")
        ttk.Button(dbar, text=t("dev.refresh_once"), width=button_width(10, t("dev.refresh_once")),
                   command=lambda: self._refresh_debug_panel(force=True)).pack(
            side="left", padx=6)
        self._debug_auto = tk.BooleanVar(value=True)
        ttk.Checkbutton(dbar, text=t("dev.auto_refresh"), variable=self._debug_auto,
                        command=self._on_debug_auto_toggle).pack(side="left", padx=(2, 6))
        ttk.Button(dbar, text=t("dev.clear"), width=button_width(8, t("dev.clear")),
                   command=self._clear_debug).pack(side="left")
        self.clear_pin_btn = ttk.Button(dbar, text=t("dev.clear_pin"),
                                       width=button_width(10, t("dev.clear_pin")), state="disabled",
                                       command=self._on_clear_pin)
        self.clear_pin_btn.pack(side="left", padx=6)
        # The hint sits under the text box (row 2) so a longer translation never pushes the buttons off-screen
        ttk.Label(detail, foreground="#888", wraplength=960, justify="left",
                  text=t("dev.snapshot_hint")
                  ).grid(row=2, column=0, sticky="w", pady=(4, 0))

        dbox = ttk.Frame(detail)
        dbox.grid(row=1, column=0, sticky="nsew", pady=(6, 0))
        dbox.rowconfigure(0, weight=1)
        dbox.columnconfigure(0, weight=1)
        self.debug_text = tk.Text(dbox, font=MONO, wrap="none", height=12,
                                  background="#fbfbfb", state="disabled")
        self.debug_text.grid(row=0, column=0, sticky="nsew")
        dscroll = ttk.Scrollbar(dbox, orient="vertical", command=self.debug_text.yview)
        dscroll.grid(row=0, column=1, sticky="ns")
        self.debug_text.configure(yscrollcommand=dscroll.set)

    def _build_raw_tab(self) -> None:
        tab = ttk.Frame(self.notebook, padding=10)
        self.notebook.add(tab, text=t("tab.raw"))
        self.raw_tab = tab

        row = ttk.Frame(tab)
        row.pack(fill="x", pady=(0, 6))
        ttk.Label(row, text="HEX:").pack(side="left")
        self.hex_var = tk.StringVar(value=framing.to_hex(hc.frame_realtime()))
        entry = ttk.Entry(row, textvariable=self.hex_var, font=MONO)
        entry.pack(side="left", fill="x", expand=True, padx=6)
        entry.bind("<Return>", lambda _e: self._on_send_hex())
        ttk.Button(row, text=t("raw.send"), width=button_width(8, t("raw.send")),
                   command=self._on_send_hex).pack(side="left")
        ttk.Button(row, text=t("raw.build_send"), width=button_width(10, t("raw.build_send")),
                   command=self._on_build_send).pack(side="left", padx=4)

        actions = ttk.Frame(tab)
        actions.pack(fill="x", pady=4)
        ttk.Button(actions, text=t("raw.clear_log"), command=self._clear_raw).pack(side="left")
        ttk.Button(actions, text=t("raw.save_log"), command=self._save_log).pack(side="left", padx=4)
        self.follow_btn = ttk.Button(actions, text=t("raw.pause_scroll"),
                                     width=button_width(14, t("raw.pause_scroll"), t("raw.resume_scroll")),
                                     command=self._toggle_follow)
        self.follow_btn.pack(side="left", padx=(12, 4))
        self.parse_sel_btn = ttk.Button(actions, text=t("raw.parse_selected"),
                                        width=button_width(12, t("raw.parse_selected")),
                                        state="disabled", command=self._on_parse_selected_raw)
        self.parse_sel_btn.pack(side="left", padx=(12, 4))
        self.follow_hint_var = tk.StringVar(value="")
        ttk.Label(actions, textvariable=self.follow_hint_var,
                  foreground="#a05a00").pack(side="left")

        box = ttk.Frame(tab)
        box.pack(fill="both", expand=True, pady=(6, 0))
        box.rowconfigure(0, weight=1)
        box.columnconfigure(0, weight=1)
        self.raw_text = tk.Text(box, font=MONO, wrap="none", height=18,
                                background="#101418", foreground="#d6e2e8")
        self.raw_text.grid(row=0, column=0, sticky="nsew")
        vbar = ttk.Scrollbar(box, orient="vertical", command=self.raw_text.yview)
        vbar.grid(row=0, column=1, sticky="ns")
        hbar = ttk.Scrollbar(box, orient="horizontal", command=self.raw_text.xview)
        hbar.grid(row=1, column=0, sticky="ew")
        self.raw_text.configure(yscrollcommand=vbar.set, xscrollcommand=hbar.set)
        # pause following automatically when the user scrolls up (to read history)
        for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>", "<Prior>", "<Next>"):
            self.raw_text.bind(seq, lambda _e: self.root.after(
                12, self._sync_follow_from_view), add="+")
        # single click = select the whole line (easy to pick one complete frame), double click = decode it; refresh button state when the selection changes
        self.raw_text.bind("<ButtonRelease-1>", self._on_raw_click)
        self.raw_text.bind("<Double-Button-1>", self._on_raw_double_click)
        self.raw_text.bind("<KeyRelease>", lambda _e: self._update_parse_button_state())

    def _build_diag_tab(self) -> None:
        tab = ttk.Frame(self.notebook, padding=10)
        self.notebook.add(tab, text=t("tab.diag"))

        head = ttk.Frame(tab)
        head.pack(fill="x")
        self.conn_state_var = tk.StringVar(value=t("conn.idle"))
        ttk.Label(head, textvariable=self.conn_state_var,
                  font=("Segoe UI", 12, "bold")).pack(side="left")
        ttk.Button(head, text=t("top.rescan_connect"), width=button_width(16, t("top.rescan_connect")),
                   command=self._on_rescan_connect).pack(side="right")
        ttk.Button(head, text=t("diag.cancel_reconnect"), width=button_width(10, t("diag.cancel_reconnect")),
                   command=self._on_cancel_reconnect).pack(side="right", padx=6)

        self.hint_var = tk.StringVar(
            value=t("diag.hint_idle"))
        ttk.Label(tab, textvariable=self.hint_var, foreground="#a05a00",
                  wraplength=980, justify="left").pack(anchor="w", pady=(6, 6))

        box = ttk.Frame(tab)
        box.pack(fill="both", expand=True)
        box.rowconfigure(0, weight=1)
        box.columnconfigure(0, weight=1)
        self.diag_text = tk.Text(box, font=MONO, wrap="none", height=16,
                                 background="#fbfbfb")
        self.diag_text.grid(row=0, column=0, sticky="nsew")
        vbar = ttk.Scrollbar(box, orient="vertical", command=self.diag_text.yview)
        vbar.grid(row=0, column=1, sticky="ns")
        self.diag_text.configure(yscrollcommand=vbar.set)

    # ------------------------------------------------------------ event pump
    def _pump(self) -> None:
        self._pump_job = None
        if self._closing:
            return
        # Reschedule first, then work: an exception in a Tk after() callback doesn't stop mainloop, but if rescheduling came after the loop,
        # any handler raising would stop the event pump for good: the window still there, buttons lit, data frozen, and no error shown.
        self._pump_job = self.root.after(80, self._pump)
        for _ in range(400):
            try:
                kind, payload = self.events.get_nowait()
            except queue.Empty:
                break
            try:
                self._handle_event(kind, payload)
            except Exception:  # noqa: BLE001  one failing event doesn't take the rest down: print it and keep pumping
                traceback.print_exc()
        if self._chart_dirty:
            self._chart_dirty = False
            self._redraw_chart()
        if self._debug_dirty:
            self._refresh_debug_panel()

    def _handle_event(self, kind: str, payload) -> None:
        if kind == "status":
            self._on_status(payload)
            self._debug_dirty = True
        elif kind == "frame":
            direction, data = payload
            self._append_raw(direction, data)
            self._note_debug_frame(direction, data)
            if direction == "TX":
                self.tx_count += 1
            else:
                self.rx_count += 1
            self.stats_var.set(f"TX {self.tx_count} / RX {self.rx_count}")
        elif kind == "params":
            self._apply_params(*payload)
        elif kind == "identified":
            self._apply_identified(payload)
        elif kind == "conn_event":
            self._on_conn_event(payload)
        elif kind == "sys":
            self._log_sys(payload)
        elif kind == "error":
            self.tip_var.set(t("app.error", err=payload))
            self._log_sys(t("app.error", err=payload))
        elif kind == "scan_done":
            self._apply_scan(payload)
        elif kind == "connect_done":
            self._connecting = False
            self._set_link(bool(payload), self.conn.state_text())
        elif kind == "disconnected":
            self._connecting = False
            self._set_link(False, self.conn.state_text())

    def _on_status(self, s: hc.RealtimeStatus) -> None:
        self.sample_count += 1
        self.cur_var.set(f"{s.current_temp} {s.unit}")
        self.tgt_var.set(f"{s.target_temp} {s.unit}")
        self.mode_var.set(f"{s.mode_name} · {s.slot_text}")
        self.diag_var.set(t("mon.diag",
            supply=s.supply_text, voltage=s.voltage_text,
            power=s.power_text, state=s.output_state_text,
            timer_label=s.timer_label, timer=s.timer_text))
        self.heat_var.set(t("heat.status", cur=s.current_temp, target=s.target_temp, unit=s.unit,
                            mode=s.mode_name, slot=s.slot_text, power=s.power_text,
                            supply=s.supply_text, voltage=s.voltage_text))
        self.reflow_var.set(t("mode.status", mode=s.mode_name, slot=s.slot_text,
                              timer_label=s.timer_label, timer=s.timer_text))
        self.repair_state_var.set(t("mode.status", mode=s.mode_name, slot=s.slot_text,
                                    timer_label=s.timer_label, timer=s.timer_text))
        self._last_status = s
        pct = hc.bar_power_percent(s)      # recomputed every frame; standby frames count as 0% (no carry-over from the last frame)
        self._power_pct = pct
        self.power_pct_var.set(t("mon.power_share", pct=f"{pct:.0f}"))
        self._draw_power_bar()
        self.samples.append(chart.Sample(ts=time.time(), temp=s.current_temp,
                                        target=s.target_temp,
                                        power=s.effective_power_w,      # 0 when not heating
                                        w2=s.w2, mode=s.effective_mode,
                                        timer=s.timer_text,
                                        mode_text=s.mode_name,
                                        timer_label=s.timer_label,
                                        heating=s.is_heating))
        self._chart_dirty = True
        if self.csv is not None:
            self.csv.record(s)
            self.csv_var.set(t("csv.status_rows", name=os.path.basename(self.csv.path), rows=self.csv.rows))

    def _apply_params(self, kind: str, values, silent: bool = False) -> None:
        # silent=True: internal re-read; only update the widgets, no user-visible hint (a hint every second would drag the UI down)
        if kind == "presets":
            for i, v in enumerate(values[:4]):
                self.preset_vars[i].set(str(v))
                self._temp_last[f"preset{i}"] = str(v)
            self._update_channel_hint()
            if not silent:
                self.tip_var.set(t("params.presets", values=values))
        elif kind == "reflow":
            for i, v in enumerate(values[:8]):
                self.reflow_vars[i].set(str(v))
            if not silent:
                self.tip_var.set(t("params.reflow_read"))
        elif kind == "repair":
            for i, v in enumerate(values[:8]):
                self.repair_vars[i].set(str(v))
            if not silent:
                self.tip_var.set(t("params.repair_read"))
        elif kind == "name":
            self.name_var.set(str(values))

    def _apply_identified(self, info: DeviceInfo) -> None:
        self.identified_ok = info.is_hp20
        self.ident_var.set(f"{info.device_type}  (0x{info.dev_header:04X})"
                           + ("" if info.is_hp20 else t("ident.not_hp20_suffix")))
        chars = t("ui.list_sep").join(self.transport.char_summary[:3]) or "--"
        self.ident_detail_var.set(t("dev.ident_detail", header=f"{info.dev_header:04X}", chars=chars))
        if not info.is_hp20:
            self.tip_var.set(t("ident.not_hp20_tip", type=info.device_type))
            self._log_sys(t("ident.not_hp20_log", header=f"{info.dev_header:04X}"))
        else:
            self.tip_var.set(t("ident.ok", type=info.device_type))
            # Presets are needed for "channel echo" and "does the custom target equal the preset", so read them once on connect
            self._submit(self.device.read_presets, label=t("label.read_presets"))

    def _on_conn_event(self, event: ConnectEvent) -> None:
        self.conn_state_var.set(self.conn.state_text())
        self._append_diag(event.format())
        if event.kind == EVT_STAGE:
            # reflect three-stage switching in the status bar at once, so the user doesn't think it froze
            self._connecting = True
            self._set_link(False, t("conn.connecting_detail", detail=event.detail))
        if event.detail:
            self.tip_var.set(f"{event.kind}: {event.detail}")
        if event.kind in ("not_found", "give_up"):
            self._show_hint(not_broadcast_hint() if event.kind == "not_found" else
                            (self.conn.last_error or not_broadcast_hint()))
        if event.kind == "reconnect_start":
            self._connecting = True
            self._set_link(False, self.conn.state_text())
        if event.kind in ("connect_ok", "reconnect_ok"):
            self._set_link(True, self.conn.state_text())
        if event.kind == "reconnect_start":
            self._reconnect_tries += 1
        if event.kind == "reconnect_ok":
            self._reconnects_ok += 1
        if event.kind in ("disconnected", "give_up", "connect_ok", "reconnect_ok", "cancelled"):
            self._stop_conn_ticker()
        if event.kind in ("disconnected", "give_up", "cancelled"):
            # After disconnect/give-up/cancel, "Connect" must become usable again (phase L bug: the button stayed grey after disconnecting)
            self._connecting = False
            self._set_link(False, self.conn.state_text())
        if event.kind == "cancelled":
            self.tip_var.set(event.detail)      # "Cancelled connect (took Xs)"
            self._debug_dirty = True
    def _append_diag(self, line: str) -> None:
        self.diag_text.insert("end", line + "\n")
        self._trim_text(self.diag_text)
        self.diag_text.see("end")

    @staticmethod
    def _trim_text(widget) -> None:
        """Past TEXT_MAX_LINES, cut the oldest 500 lines (after hours of running the UI would get slower and slower)."""
        lines = int(widget.index("end-1c").split(".")[0])
        if lines > TEXT_MAX_LINES:
            widget.delete("1.0", "500.0")

    def _set_tip(self, text: str, warn: bool = False) -> None:
        """Write the status bar; warn=True uses orange, for cases like "the command was sent but may not take effect"."""
        self._warn_tip = text if warn else ""
        if warn:
            try:
                self.tip_label.configure(foreground="#a05a00")
            except Exception:  # noqa: BLE001
                pass
        self.tip_var.set(text)

    def _on_tip_changed(self) -> None:
        if self.tip_var.get() != self._warn_tip:
            try:
                self.tip_label.configure(foreground="#555")
            except Exception:  # noqa: BLE001
                pass

    def _show_hint(self, text: str) -> None:
        self.hint_var.set(text)
        self.tip_var.set(text)
        self.notebook.select(TAB_DIAG)

    def _set_link(self, up: bool, text: str) -> None:
        self.connected = up
        if up:
            self._connecting = False
        else:
            self._reset_power_display()     # with no data, the last share must not linger
        self.link_var.set(text)
        self._refresh_buttons()

    def _reset_power_display(self) -> None:
        """Reset the bar to zero (no data / disconnected), so the last frame's share isn't left on screen."""
        self._power_pct = 0.0
        self.power_pct_var.set(t("mon.power_share", pct="0"))
        self._draw_power_bar()

    def _start_conn_ticker(self) -> None:
        """While waiting to connect/reconnect, refresh "② Direct connect … 12s" every second so the user sees it moving."""
        if self._ticker_job is not None:
            return

        def tick() -> None:
            self._ticker_job = None
            if not self._connecting:
                return
            self.link_var.set(self.conn.progress_text())
            self._ticker_job = self.root.after(1000, tick)

        self._ticker_job = self.root.after(1000, tick)

    def _stop_conn_ticker(self) -> None:
        job, self._ticker_job = self._ticker_job, None
        if job is not None:
            try:
                self.root.after_cancel(job)
            except Exception:  # noqa: BLE001
                pass

    def _refresh_buttons(self) -> None:
        connecting = getattr(self, "_connecting", False)
        connect_state, disconnect_state = link_button_states(self.connected, connecting)
        self.connect_btn.configure(
            state=connect_state,
            text=connect_button_text(connecting, self.connected))
        self.disconnect_btn.configure(state=disconnect_state)
        if self._connecting and not self.connected:
            self._start_conn_ticker()
        else:
            self._stop_conn_ticker()

    def _log_sys(self, text: str) -> None:
        rec = self.logger.log("SYS", text)
        self._append_text(f"{rec.ts} SYS {text}")
        self.tip_var.set(text)

    def _append_raw(self, direction: str, data: bytes) -> None:
        rec = self.logger.log(direction, framing.to_hex(data))
        self._append_text(f"{rec.ts} {direction} {framing.to_hex(data)}")

    # ------------------------------------------------------------ diagnostics snapshot (read-only)
    def _note_debug_frame(self, direction: str, data: bytes) -> None:
        """Keep one frame per direction (they never overwrite each other); the panel is rewritten after throttling.

        Polling comes in TX/RX pairs: keeping only "the latest frame" would make TX and RX take turns and the panel flicker.
        """
        if direction == "TX":
            self._last_tx = (bytes(data), _ts())
        else:
            self._last_rx = (bytes(data), _ts())
        self._debug_dirty = True

    def _counts_text(self) -> str:
        st = self.device.stats
        return t("debug.counts", tx=st.tx_frames, rx=st.rx_frames, timeouts=st.timeouts,
                 retries=st.retries, busy=st.busy_rejects, empty=st.empty_acks,
                 dropped=self.device.dropped_frames,
                 ok=self._reconnects_ok, tries=self._reconnect_tries)

    @staticmethod
    def _debug_block(title: str, where: str, item, placeholder: str) -> list[str]:
        """One diagnostics section (sent or received): the title carries direction and time; a placeholder instead of a blank when there's no data."""
        if item is None:
            return [f"{title} ({where}  {placeholder})"]
        raw, stamp = item
        return [f"{title} ({where}  {stamp})"] + framediag.render(raw)

    def _pinned_lines(self) -> list[str]:
        """Third section: the frame the user pinned (only changed by the user; polling/clearing don't touch it)."""
        item = self._pinned_frame
        if item is None:
            return []
        direction, raw, stamp = item
        where = t("debug.where_tx") if direction == "TX" else t("debug.where_rx")
        title = t("debug.pinned_title", where=where, stamp=stamp)
        if len(raw) < 6:
            return [title, "  " + t("debug.not_frame")]
        return [title] + framediag.render(raw)

    def _debug_snapshot(self) -> str:
        """Full diagnostics snapshot text: the pinned frame (if any) + latest sent + latest received + counters."""
        lines: list[str] = []
        pinned = self._pinned_lines()
        if pinned:
            lines += pinned + [""]
        lines += self._debug_block(t("debug.last_tx"), t("debug.where_tx"), self._last_tx, t("debug.no_tx"))
        lines.append("")
        lines += self._debug_block(t("debug.last_rx"), t("debug.where_rx"), self._last_rx, t("debug.no_rx"))
        lines += ["", t("debug.counters"), f"  {self._counts_text()}"]
        return "\n".join(lines)

    def _debug_visible(self) -> bool:
        """Is the panel's tab the current tab? (Not rewritten while hidden; refreshed when switching back.)"""
        tab = getattr(self, "device_tab", None)
        if tab is None:
            return False
        try:
            return self.notebook.select() == str(tab)
        except Exception:  # noqa: BLE001
            return False

    def _refresh_debug_panel(self, force: bool = False) -> None:
        """Rewrite the panel: throttled to 2x/second + read-only + keep scroll position + skip while hidden."""
        widget = getattr(self, "debug_text", None)
        if widget is None:
            return
        if not force and not self._debug_auto.get():
            return                       # auto refresh off: wait for the user to click "Refresh once"
        if not force and not self._debug_visible():
            return                       # not on this tab: stay dirty, refresh when switching back
        if not force:
            wait = DEBUG_MIN_INTERVAL - (time.monotonic() - self._debug_rendered_at)
            if wait > 0:
                # inside the throttle window: hold off, schedule one catch-up refresh so the last frame always shows up eventually
                if self._debug_timer is None:
                    self._debug_timer = self.root.after(
                        int(wait * 1000) + 5, self._on_debug_timer)
                return
        self._debug_dirty = False
        self._debug_rendered_at = time.monotonic()
        text = self._debug_snapshot()
        if text == self._debug_cache and not force:
            return
        self._debug_cache = text
        try:
            yview = widget.yview()
        except Exception:  # noqa: BLE001
            yview = None
        widget.configure(state="normal")
        widget.delete("1.0", "end")
        widget.insert("1.0", text)
        widget.configure(state="disabled")
        if yview is not None:
            try:
                widget.yview_moveto(yview[0])     # don't jump while the user is reading history
            except Exception:  # noqa: BLE001
                pass

    def _on_tab_changed(self) -> None:
        """When switching back to the device tab, render the frame that piled up (nothing is rewritten while hidden)."""
        if getattr(self, "_debug_dirty", False) and self._debug_visible():
            self._refresh_debug_panel(force=True)

    def _on_debug_timer(self) -> None:
        self._debug_timer = None
        if self._debug_dirty:
            self._refresh_debug_panel()

    def _on_debug_auto_toggle(self) -> None:
        if self._debug_auto.get():
            self._refresh_debug_panel(force=True)

    def _copy_debug(self) -> None:
        text = self._debug_snapshot()
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(text)
        except Exception as exc:  # noqa: BLE001
            self.tip_var.set(t("debug.copy_failed", err=exc))
            return
        self.tip_var.set(t("debug.copied", n=len(text)))

    def _clear_debug(self) -> None:
        self._last_tx = None
        self._last_rx = None
        self._debug_cache = ""
        self._debug_dirty = True
        self._refresh_debug_panel(force=True)

    # ------------------------------------------------------------ auto-scroll
    def _raw_yview_end(self) -> float:
        try:
            return float(self.raw_text.yview()[1])
        except Exception:  # noqa: BLE001
            return 1.0

    def _update_follow_ui(self) -> None:
        follow = self.raw_follow
        self.follow_btn.configure(text=t("raw.pause_scroll") if follow else t("raw.resume_scroll"))
        self.follow_hint_var.set("" if follow else t("raw.paused"))

    def _toggle_follow(self) -> None:
        self.raw_follow = not self.raw_follow
        if self.raw_follow:
            self.raw_text.see("end")
        self._update_follow_ui()

    def _sync_follow_from_view(self) -> None:
        """Callback after scrolling: pause following as soon as the view leaves the bottom."""
        if should_follow(self.raw_follow, self._raw_yview_end()):
            return
        if self.raw_follow:
            self.raw_follow = False
            self._update_follow_ui()

    def _append_text(self, line: str) -> None:
        self.raw_text.insert("end", line + "\n")
        self._trim_text(self.raw_text)
        # While following, always scroll to the end; "scroll up -> pause" is triggered by the user's scroll bindings.
        # yview can't be the condition (before the widget is shown, yview sits at the top, so it would look like following but never move).
        if self.raw_follow:
            self.raw_text.see("end")

    # ------------------------------------------------------------ chart
    def _draw_power_bar(self) -> None:
        canvas = getattr(self, "power_bar", None)
        if canvas is None:
            return
        canvas.delete("all")
        width = max(canvas.winfo_width(), 40)
        height = max(canvas.winfo_height(), 10)
        frac, color = chart.power_bar(getattr(self, "_power_pct", 0.0))
        canvas.create_rectangle(0, 0, width * frac, height, fill=color, outline="")
        canvas.create_text(width - 6, height / 2, anchor="e",
                           text=f"{getattr(self, '_power_pct', 0.0):.0f}%",
                           fill="#263238", font=("Segoe UI", 8, "bold"))

    def _clear_chart(self) -> None:
        self.samples.clear()
        self._redraw_chart()

    def _on_chart_motion(self, event) -> None:
        self._cursor_x = float(event.x)
        if self._hover_job is None:
            self._hover_job = self.root.after(20, self._hover_redraw)

    def _hover_redraw(self) -> None:
        self._hover_job = None
        self._chart_dirty = False
        self._redraw_chart()

    def _on_chart_leave(self, _event) -> None:
        self._cursor_x = None
        self._redraw_chart()

    @staticmethod
    def _polyline(canvas, xs, ys, **kw) -> None:
        points: list[float] = []
        for x, y in zip(xs, ys):
            points.extend((x, y))
        if len(points) >= 4:
            canvas.create_line(*points, **kw)

    def _redraw_chart(self) -> None:
        canvas = getattr(self, "chart", None)
        if canvas is None:
            return
        canvas.delete("all")
        width = max(canvas.winfo_width(), 200)
        height = max(canvas.winfo_height(), 160)
        lay = chart.layout(width, height)
        samples = chart.viewport(list(self.samples), CHART_WINDOW)
        if len(samples) < 2:
            canvas.create_text(width / 2, height / 2, text=t("chart.waiting"),
                               fill="#888888", font=("Segoe UI", 12))
            return
        # one chart, two axes: temperature on the left (red), power on the right (cyan), sharing the X axis and one grid
        axes = chart.dual_axis(samples)
        lo, hi, step, pmax = axes.temp_lo, axes.temp_hi, axes.temp_step, axes.power_max
        last = samples[-1]
        st = self._last_status
        supply = f"{st.supply_power_w}W" if st is not None else "--"
        voltage = st.voltage_text if st is not None else "--"
        self.chart_info_var.set(
            t("chart.info", n=len(samples), supply=supply, voltage=voltage, power=last.power))

        # plot frame
        canvas.create_rectangle(lay.left, lay.top, lay.right, lay.bottom,
                                outline="#dddddd")
        value = lo
        while value <= hi + 1e-9:
            y = chart.y_temp(value, lay, lo, hi)
            canvas.create_line(lay.left, y, lay.right, y, fill="#eeeeee")
            canvas.create_text(lay.left - 6, y, text=f"{value:g}", anchor="e",
                               fill="#c0392b", font=("Segoe UI", 8))
            value += step
        for frac in (0.0, 0.5, 1.0):
            val = pmax * frac
            y = chart.y_power(val, lay, pmax)
            canvas.create_text(lay.right + 6, y, text=f"{val:g}", anchor="w",
                               fill=COLOR_POWER, font=("Segoe UI", 8))
        canvas.create_text(lay.left + 2, lay.top - 8, anchor="w",
                           text=t("chart.axis_temp"), fill=COLOR_TEMP, font=("Segoe UI", 8))
        canvas.create_text(lay.right - 2, lay.top - 8, anchor="e",
                           text=t("chart.axis_power"), fill=COLOR_POWER, font=("Segoe UI", 8))
        canvas.create_text(lay.left + 2, lay.top + 2, anchor="nw",
                           text=t("chart.legend"), fill="#888888",
                           font=("Segoe UI", 8))

        # The X axis is **real time** (not sample index): changing the poll interval doesn't distort the spacing
        t0 = min(s.ts for s in samples)
        t1 = max(s.ts for s in samples)
        xs = [chart.x_time(s.ts, t0, t1, lay) for s in samples]

        # The target curve is drawn only for heating sections (when not heating the device reports a stale target)
        seg_x: list[float] = []
        seg_y: list[float] = []
        for s, x in zip(samples, xs):
            if s.heating:
                seg_x.append(x)
                seg_y.append(chart.y_temp(s.target, lay, lo, hi))
            else:
                self._polyline(canvas, seg_x, seg_y, fill=COLOR_TARGET, width=1,
                               dash=(4, 3))
                seg_x, seg_y = [], []
        self._polyline(canvas, seg_x, seg_y, fill=COLOR_TARGET, width=1, dash=(4, 3))

        self._polyline(canvas, xs, [chart.y_temp(s.temp, lay, lo, hi) for s in samples],
                       fill=COLOR_TEMP, width=2)
        self._polyline(canvas, xs, [chart.y_power(s.power, lay, pmax) for s in samples],
                       fill=COLOR_POWER, width=2)

        # X-axis time ticks (4-6; too few samples or all at the same instant -> --:--)
        ticks = chart.time_ticks(samples, 5)
        if ticks:
            for frac, label in ticks:
                x = lay.left + frac * lay.plot_w
                canvas.create_line(x, lay.bottom, x, lay.bottom + 4, fill="#bbbbbb")
                canvas.create_text(x, lay.bottom + 7, text=label, fill="#666666",
                                   anchor="n", font=("Segoe UI", 8))
        else:
            canvas.create_text((lay.left + lay.right) / 2, lay.bottom + 7,
                               text="--:--", fill="#999999", anchor="n",
                               font=("Segoe UI", 8))

        cursor_x = self._cursor_x
        if cursor_x is not None:
            sample = chart.hit_time(cursor_x, lay, samples)
            if sample is not None:
                x = chart.x_time(sample.ts, t0, t1, lay)
                canvas.create_line(x, lay.top, x, lay.bottom,
                                   fill="#999999", dash=(2, 2))
                canvas.create_oval(x - 3, chart.y_temp(sample.temp, lay, lo, hi) - 3,
                                   x + 3, chart.y_temp(sample.temp, lay, lo, hi) + 3,
                                   fill=COLOR_TEMP, outline="")
                py = chart.y_power(sample.power, lay, pmax)
                canvas.create_oval(x - 3, py - 3, x + 3, py + 3,
                                   fill=COLOR_POWER, outline="")
                self._draw_tooltip(canvas, sample, cursor_x, width, lay)

    def _draw_tooltip(self, canvas, sample: chart.Sample, cursor_x: float,
                      width: float, lay: chart.Layout) -> None:
        rows = chart.readout_rows(sample)
        box_w, line_h = 156, 16
        box_h = 10 + line_h * len(rows)
        x0 = min(max(cursor_x + 14, lay.left + 4), width - box_w - 6)
        y0 = lay.top + 6
        canvas.create_rectangle(x0, y0, x0 + box_w, y0 + box_h,
                                fill="#ffffff", outline="#888888")
        for i, (key, val) in enumerate(rows):
            y = y0 + 6 + i * line_h
            canvas.create_text(x0 + 8, y, text=key, anchor="nw", fill="#666666",
                               font=("Segoe UI", 8))
            canvas.create_text(x0 + box_w - 8, y, text=val, anchor="ne", fill="#222222",
                               font=("Segoe UI", 8, "bold"))

    # ------------------------------------------------------------ scan / connect
    def _on_scan(self) -> None:
        self.tip_var.set(t("scan.scanning"))
        self.scan_btn.configure(state="disabled")
        self._submit(self.transport.scan, 6.0, label=t("top.scan"), event="scan_done",
                     on_error=lambda e: self.scan_btn.configure(state="normal"))

    def _apply_scan(self, results: list[ScanResult]) -> None:
        self.scan_btn.configure(state="normal")
        self._connecting = False
        self._refresh_buttons()
        self.scan_results = list(results)
        labels = [r.label() for r in self.scan_results]
        self.device_box.configure(values=labels)
        if labels:
            self.device_box.current(0)
            self.tip_var.set(t("scan.done", n=len(labels)))
        else:
            self._show_hint(not_broadcast_hint())

    def _selected(self) -> ScanResult | None:
        idx = self.device_box.current()
        if 0 <= idx < len(self.scan_results):
            return self.scan_results[idx]
        if self.opts.address:
            return ScanResult(self.opts.address, t("scan.manual_address"), None, "ble")
        return None

    def _on_connect(self) -> None:
        if self._connecting and not self.connected:
            self._on_cancel_connect()      # right now the button is "Cancel connect"
            return
        target = self._selected()
        if target is None and not (self.opts.address or self.opts.name):
            self._show_hint(t("scan.select_first"))
            return
        self.conn.address = self.opts.address or (target.address if target else None)
        self.conn.name_hint = self.opts.name
        self._connecting = True
        self._refresh_buttons()
        self._submit(self.conn.connect, target, label=t("top.connect"), event="connect_done")

    def _on_rescan_connect(self) -> None:
        self._submit(self._rescan_connect_job, label=t("top.rescan_connect"),
                     event="connect_done")

    async def _rescan_connect_job(self) -> bool:
        found = await self.transport.scan(6.0)
        self.events.put(("scan_done", found))
        target = None
        if self.conn.address:
            target = next((r for r in found
                           if r.address.lower() == self.conn.address.lower()), None)
        else:
            target = pick_unique_candidate(found)   # never connect blindly to the strongest-RSSI device of any kind
        if target is None:
            self.events.put(("sys", t("scan.no_auto_pick")))
            return False
        self.conn.address = self.conn.address or target.address
        return await self.conn.connect(target)

    def _on_disconnect(self) -> None:
        self.disconnect_btn.configure(state="disabled")
        self._submit(self.conn.disconnect, label=t("top.disconnect"), event="disconnected")

    def _on_cancel_reconnect(self) -> None:
        self._on_cancel_connect()

    def _on_cancel_connect(self) -> None:
        """Cancel the connection in progress: interrupt the current stage + release the BLE client + state back to not connected.

        cancel() must run in the IO thread (task.cancel() isn't thread-safe), so it goes through call_soon.
        """
        self.tip_var.set(t("scan.cancelling"))
        self._stop_conn_ticker()
        self.runner.call_soon(self.conn.cancel)

    def _on_identify(self) -> None:
        self._submit(self.device.identify, label=t("dev.identify"))

    def _auto_connect(self) -> None:
        self._submit(self._auto_connect_job, label=t("label.auto_connect"), event="connect_done")

    async def _auto_connect_job(self) -> bool:
        if self.opts.address:
            target = ScanResult(self.opts.address, t("scan.cli_address"), None, "ble")
        elif self.opts.name:
            found = await self.transport.scan(4.0)
            self.events.put(("scan_done", found))
            target = next((r for r in found if self.opts.name.lower() in (r.name or "").lower()),
                          None)
        else:
            found = await self.transport.scan(3.0)
            self.events.put(("scan_done", found))
            target = pick_unique_candidate(found)
            if target is None:
                self.events.put(("sys", t("scan.found_pick", n=len(found))))
                return False
        return await self.conn.connect(target)

    # ------------------------------------------------------------ command buttons
    def _int_or_none(self, var: tk.StringVar, what: str) -> int | None:
        try:
            return int(float(var.get()))
        except (TypeError, ValueError):
            self.tip_var.set(t("input.not_number", what=what))
            return None

    def _collect(self, variables: list[tk.StringVar], what: str) -> list[int] | None:
        out: list[int] = []
        for i, var in enumerate(variables):
            try:
                out.append(int(float(var.get())))
            except (TypeError, ValueError):
                self.tip_var.set(t("input.nth_not_number", what=what, n=i + 1))
                return None
        return out

    def _temp_value(self, var, key: str, what: str) -> int | None:
        """Read a temperature entry: return it if valid; otherwise revert to the last valid value + show a hint, and **send no frame**."""
        ok, value, msg = clamp_or_reject_temp(var.get())
        if ok:
            self._temp_last[key] = str(var.get()).strip()
            return value
        var.set(self._temp_last.get(key, ""))
        self.tip_var.set(t("input.what_msg", what=what, msg=msg))
        return None

    def _on_set_target(self) -> None:
        value = self._temp_value(self.target_var, "target", t("mon.target_temp"))
        if value is not None:
            self._submit(self.device.set_thermostat, hc.TARGET_INDEX, value,
                         label=t("label.set_target", value=value))

    def _on_write_preset(self, index: int) -> None:
        value = self._temp_value(self.preset_vars[index], f"preset{index}", f"T{index + 1}")
        if value is not None:
            self._submit(self.device.set_thermostat, index, value,
                         label=t("label.write_preset", n=index + 1, value=value))

    def _on_read_presets(self) -> None:
        self._submit(self.device.read_presets, label=t("label.read_presets"))

    def _update_channel_hint(self) -> None:
        """Echo "the current channel's preset"; with custom target ticked, say the entry's value will be used."""
        channel = int(self.channel_var.get())
        preset = self.device._preset_of(channel)
        if self.custom_target_var.get():
            self.channel_hint_var.set(t("heat.channel_hint_custom", n=channel + 1, preset=preset))
        else:
            self.channel_hint_var.set(t("heat.channel_hint", n=channel + 1,
                                        preset='--' if preset is None else f'{preset}℃'))

    def _on_start_heating(self) -> None:
        channel = int(self.channel_var.get())
        target = None
        if self.custom_target_var.get():
            target = self._int_or_none(self.target_var, t("heat.custom_target_temp"))
            if target is None:
                return
        label = (t("label.start_custom", n=channel + 1, target=target) if target is not None
                 else t("label.start_preset", n=channel + 1))
        self._submit(self.device.start_heating, channel, target, label=label,
                     on_done=self._on_heating_sent)

    def _on_heating_sent(self, ok) -> None:
        """Hint after sending start-heating: command succeeded != the device really started heating.

        When the device sits in the standby/settings screen, the target is written to the device but heating may not start;
        we must not report "OK" then, or the user thinks it's heating when nothing is happening.
        """
        if ok is False:
            self._set_tip(t("heat.start_failed"))
            return
        status = self.device.status
        if not hc.is_heating(status):
            where = t("heat.current_mode", mode=status.mode_name) if status is not None else ""
            self._set_tip(t("heat.sent_not_heating", where=where), warn=True)
        else:
            self._set_tip(t("heat.start_ok"))

    def _on_stop_heating(self) -> None:
        self._submit(self.device.stop_heating, label=t("heat.stop"))

    def _on_write_reflow(self) -> None:
        values = self._collect(self.reflow_vars, t("reflow.box"))
        if values is None:
            return
        ok, msg = hc.validate_fields(values, hc.REFLOW_FIELDS)
        if not ok:
            self.tip_var.set(msg)          # all 8 values must be valid; if one is missing, nothing is sent
            return
        self._submit(self.device.write_reflow, values, label=t("cmd.set_reflow"))

    # ------------------------------------------------------------ reset to defaults
    def _on_reset_reflow(self) -> None:
        if not messagebox.askyesno(
                t("reset.title"),
                t("reset.reflow_body"),
                parent=self.root):
            return
        self._submit(self._reset_reflow_job, label=t("reset.reflow_label"))

    def _on_reset_repair(self) -> None:
        if not messagebox.askyesno(
                t("reset.title"),
                t("reset.repair_body"),
                parent=self.root):
            return
        self._submit(self._reset_repair_job, label=t("reset.repair_label"))

    async def _reset_reflow_job(self) -> str:
        return await self._reset_and_verify(hc.REFLOW_DEFAULTS, hc.REFLOW_FIELDS,
                                            self.device.write_reflow,
                                            self.device.read_reflow, t("reset.what_reflow"))

    async def _reset_repair_job(self) -> str:
        return await self._reset_and_verify(hc.REPAIR_DEFAULTS, hc.REPAIR_FIELDS,
                                            self.device.write_repair,
                                            self.device.read_repair, t("reset.what_repair"))

    async def _reset_and_verify(self, values, fields, write, read, what: str) -> str:
        """Write the manual's factory values -> read back and compare -> return one human-readable verdict (a single line for the status bar)."""
        values = [int(v) for v in values]
        ok, msg = hc.validate_fields(values, fields)
        if not ok:
            return t("reset.failed", what=what, msg=msg)
        if not await write(values):
            return t("reset.no_reply", what=what)
        got = await read()
        if got is None:
            return t("reset.readback_failed", what=what)
        got = [int(v) for v in got]
        if got != values:
            return t("reset.mismatch", what=what, values=values, got=got)
        return t("reset.ok", what=what)

    # ------------------------------------------------------------ export the chart
    def _on_save_chart(self) -> None:
        samples = chart.viewport(list(self.samples), CHART_WINDOW)
        if len(samples) < 2:
            self._set_tip(t("export.no_data"), warn=True)
            return
        path = filedialog.asksaveasfilename(
            title=t("export.dialog_title"), defaultextension=".png", initialdir=default_logs_dir(),
            initialfile=time.strftime("hp20_chart_%Y%m%d_%H%M%S.png"),
            filetypes=[(t("export.png_type"), "*.png"), (t("export.svg_type"), "*.svg")])
        if not path:
            return
        device = self.device.device_name or self.opts.name or "HP20"
        ok, msg = chart_export.save_chart(path, samples, device_name=device)
        self._set_tip(msg, warn=not ok)

    def _on_read_reflow(self) -> None:
        self._submit(self.device.read_reflow, label=t("cmd.get_reflow"))

    def _on_write_repair(self) -> None:
        values = self._collect(self.repair_vars, t("repair.box"))
        if values is None:
            return
        ok, msg = hc.validate_fields(values, hc.REPAIR_FIELDS)
        if not ok:
            self.tip_var.set(msg)
            return
        self._submit(self.device.write_repair, values, label=t("cmd.set_repair"))

    def _on_read_repair(self) -> None:
        self._submit(self.device.read_repair, label=t("cmd.get_repair"))

    def _on_read_name(self) -> None:
        self._submit(self.device.read_name, label=t("cmd.get_name"))

    def _on_write_name(self) -> None:
        name = (self.name_var.get() or "").strip()
        if not name:
            self.tip_var.set(t("dev.name_empty"))
            return
        self._submit(self.device.write_name, name, label=t("device.write_name", name=name))

    # ------------------------------------------------------------ raw frames
    def _parse_hex(self, text: str) -> bytes | None:
        clean = text.replace(" ", "").replace(",", "").replace("0x", "").replace("0X", "")
        if not clean or len(clean) % 2:
            self.tip_var.set(t("raw.hex_odd"))
            return None
        try:
            return bytes.fromhex(clean)
        except ValueError:
            self.tip_var.set(t("raw.hex_bad"))
            return None

    def _on_send_hex(self) -> None:
        data = self._parse_hex(self.hex_var.get())
        if data is not None:
            self._submit(self.device.send_raw, data, label=t("raw.raw_send"))

    def _on_build_send(self) -> None:
        data = self._parse_hex(self.hex_var.get())
        if data is None:
            return
        if len(data) >= 6 and data[0] in (framing.REQ_HEADER, framing.RESP_HEADER):
            self._submit(self.device.send_raw, data, label=t("raw.raw_send"))
            return
        frame = framing.build_frame(data[0], data[1:],
                                    dev_id=self.opts.dev_id, family=self.opts.family)
        self.hex_var.set(framing.to_hex(frame))
        self._append_text(f"{_ts()} SYS " + t("raw.built", hex=framing.to_hex(frame)))
        self._submit(self.device.send_raw, frame, label=t("raw.build_send"))

    # ------------------------------------------------ console -> diagnostics panel (pin one frame)
    @staticmethod
    def _parse_console_line(line: str):
        """Turn a console line `hh:mm:ss TX AF 09 …` back into (direction, raw bytes, time).

        Lines that aren't "time + direction + complete hex" (SYS comment lines, wrapped continuation lines, blank lines) return None.
        """
        # console frame line = log timestamp + direction + hex; the timestamp may be `2026-10-18 15:52:31.123`
        # (FrameLogger's ISO form) or just `15:52:31`; both must be recognised
        match = re.match(r"^\s*(?:\d{4}-\d{2}-\d{2}\s+)?(\d{2}:\d{2}:\d{2})(?:\.\d+)?"
                         r"\s+(TX|RX)\s+((?:[0-9A-Fa-f]{2}\s*)+)$", line or "")
        if not match:
            return None
        try:
            raw = bytes.fromhex(match.group(3).replace(" ", ""))
        except ValueError:
            return None
        if len(raw) < 6 or raw[0] not in (framing.REQ_HEADER, framing.RESP_HEADER):
            return None                 # structurally not a frame
        return match.group(2), raw, match.group(1)

    def _raw_selection_text(self) -> str:
        try:
            return self.raw_text.get("sel.first", "sel.last")
        except tk.TclError:
            return ""

    def _selected_raw_frame(self):
        return self._parse_console_line(self._raw_selection_text())

    def _update_parse_button_state(self) -> None:
        """Nothing selected, or the selection isn't a complete frame -> grey out "Decode selected frame" (with a hint if the pick was wrong)."""
        ok = self._selected_raw_frame() is not None
        btn = getattr(self, "parse_sel_btn", None)
        if btn is not None:
            btn.configure(state="normal" if ok else "disabled")
        if not ok and self._raw_selection_text().strip():
            self.tip_var.set(t("raw.select_frame"))

    def _on_raw_click(self, event) -> None:
        """Single click on a line = select the whole line; if the user already dragged a selection within one line, keep it."""
        try:
            first = self.raw_text.index("sel.first")
            last = self.raw_text.index("sel.last")
            keep = first.split(".")[0] == last.split(".")[0] and first != last
        except tk.TclError:
            keep = False
        if not keep:
            index = self.raw_text.index(f"@{event.x},{event.y}")
            self.raw_text.tag_remove("sel", "1.0", "end")
            self.raw_text.tag_add("sel", f"{index} linestart", f"{index} lineend")
        self._update_parse_button_state()

    def _on_raw_double_click(self, event) -> None:
        """Double-click a frame = click "Decode selected frame"."""
        index = self.raw_text.index(f"@{event.x},{event.y}")
        record = self._parse_console_line(
            self.raw_text.get(f"{index} linestart", f"{index} lineend"))
        if record is None:
            self.tip_var.set(t("raw.select_frame"))
            return
        self._pin_raw_frame(*record)

    def _on_parse_selected_raw(self) -> None:
        record = self._selected_raw_frame()
        if record is None:
            self.tip_var.set(t("raw.select_frame"))
            self._update_parse_button_state()
            return
        self._pin_raw_frame(*record)

    def _pin_raw_frame(self, direction: str, raw: bytes, stamp: str) -> None:
        """Pin a console frame into the third section of the diagnostics panel (polling refreshes never overwrite it)."""
        self._pinned_frame = (direction, bytes(raw), stamp)
        btn = getattr(self, "clear_pin_btn", None)
        if btn is not None:
            btn.configure(state="normal")
        self.notebook.select(self.device_tab)
        self._refresh_debug_panel(force=True)
        self.tip_var.set(t("raw.decoded", direction=direction, stamp=stamp))

    def _on_clear_pin(self) -> None:
        self._pinned_frame = None
        btn = getattr(self, "clear_pin_btn", None)
        if btn is not None:
            btn.configure(state="disabled")
        self._refresh_debug_panel(force=True)

    def _clear_raw(self) -> None:
        self.raw_text.delete("1.0", "end")
        self.raw_follow = True          # after clearing, go back to following the newest
        self._update_follow_ui()
        self._update_parse_button_state()      # selection gone -> button back to grey

    def _save_log(self) -> None:
        path = filedialog.asksaveasfilename(
            title=t("raw.save_log_title"), defaultextension=".log",
            initialdir=default_logs_dir(), initialfile="hp20_frames.log")
        if not path:
            return
        rows = self.logger.save(path)
        self.tip_var.set(t("raw.log_saved", rows=rows, path=path))

    def _toggle_csv(self) -> None:
        if self.csv is not None:
            rows = self.csv.close()
            self.tip_var.set(t("csv.saved", path=self.csv.path, rows=rows))
            self.csv = None
            self.csv_btn.configure(text=t("csv.start"))
            self.csv_var.set(t("csv.not_recording"))
            return
        kind = self._csv_kind_key()     # only the index key; the translated label never drives logic
        path = self.opts.csv
        if not path:
            os.makedirs(default_logs_dir(), exist_ok=True)
            stamp = time.strftime("hp20_%Y%m%d_%H%M%S.csv")
            path = os.path.join(default_logs_dir(),
                                f"hp20_curve_{stamp}" if kind == "full"
                                else f"hp20_compact_{stamp}")
        self.csv = make_recorder(kind, path)
        self.csv.on_error = lambda msg: self.events.put(("sys", msg))
        self.csv_btn.configure(text=t("csv.stop"))
        self.csv_var.set(t("csv.recording", name=os.path.basename(path)))

    def _csv_kind_key(self) -> str:
        """The drop-down's **internal key** (by index): changing the labels can't break the logic."""
        index = self.csv_kind_box.current()
        if 0 <= index < len(CSV_KIND_KEYS):
            return CSV_KIND_KEYS[index]
        return CSV_KIND_KEYS[0]

    def _apply_poll(self) -> None:
        value = parse_interval(self.poll_var.get(), POLL_MIN_S, POLL_MAX_S)
        if value is None:
            self.poll_var.set(f"{self.device.poll_interval:.3f}")     # revert to the value in effect
            self.tip_var.set(t("interval.poll_bad", lo=f"{POLL_MIN_S:g}", hi=f"{POLL_MAX_S:g}",
                               cur=f"{self.device.poll_interval:.3f}"))
            return
        self.device.poll_interval = value
        self.runner.call_soon(self.device.rearm_poll)
        self.poll_var.set(f"{value:.3f}")
        self._update_rate_text()
        self.tip_var.set(t("interval.poll_ok", value=f"{value:.3f}"))

    def _apply_gap(self) -> None:
        value = parse_interval(self.gap_var.get(), GAP_MIN_S, GAP_MAX_S)
        if value is None:
            self.gap_var.set(f"{self.device.write_gap:.3f}")
            self.tip_var.set(t("interval.gap_bad", lo=f"{GAP_MIN_S:g}", hi=f"{GAP_MAX_S:g}",
                               cur=f"{self.device.write_gap:.3f}"))
            return
        self.device.write_gap = value
        self.gap_var.set(f"{value:.3f}")
        self._update_rate_text()
        self.tip_var.set(t("interval.gap_ok", value=f"{value:.3f}"))

    def _update_rate_text(self) -> None:
        self.rate_var.set(t("bar.rate", poll=f"{self.device.poll_interval:.3f}",
                            gap=f"{self.device.write_gap:.3f}"))

    # ------------------------------------------------------------ submit and wait
    def _submit(self, fn, *args, label: str = "", event: str | None = None,
                on_error=None, on_done=None) -> None:
        try:
            fut = self.runner.submit(fn, *args)
        except Exception as exc:  # noqa: BLE001
            self._handle_event("error", t("submit.failed_to_submit", label=label, err=exc))
            if on_error:
                on_error(exc)
            return
        self._watch(fut, label, event, on_error, on_done)

    def _watch(self, fut, label: str, event: str | None, on_error, on_done=None) -> None:
        def check() -> None:
            if self._closing:
                return
            if not fut.done():
                self.root.after(80, check)
                return
            try:
                result = fut.result()
            except Exception as exc:  # noqa: BLE001
                self._handle_event("error", t("submit.failed", label=label or t("submit.operation"), err=exc))
                if on_error:
                    on_error(exc)
                return
            if event:
                self._handle_event(event, result)
            elif on_done is not None:
                on_done(result)          # handles its own hint (e.g. wording depends on the current state)
            elif label:
                if isinstance(result, str):
                    self._set_tip(result)          # the task brings its own verdict text
                else:
                    ok = t("submit.ok") if result is not False else t("submit.no_reply")
                    self._set_tip(f"{label}: {ok}")

        self.root.after(80, check)

    # ------------------------------------------------------------ shutdown
    def _smoke_heat(self) -> None:
        """Start some heating in a smoke run (via the custom-target path, checking 0x05 followed by 0x03)."""
        self.target_var.set("120")
        self.channel_var.set(0)
        self.custom_target_var.set(True)
        self._on_start_heating()

    def _smoke_done(self) -> None:
        print(f"SMOKE samples={self.sample_count} tx={self.tx_count} rx={self.rx_count} "
              f"connected={self.connected} identified={self.identified_ok} "
              f"state={self.conn.state_text()} stats={self.device.stats}")
        recent = self.conn.recent(1)
        if recent:
            print(f"SMOKE last_conn_event: {recent[0].format()}")
        last = self.samples[-1] if self.samples else None
        if last is not None:
            print(f"SMOKE last_sample temp={last.temp} target={last.target} "
                  f"power={last.power} w2=0x{last.w2:04X}")
        ok = self.sample_count > 0 and self.rx_count > 0 and self.identified_ok is True
        print(f"SMOKE {'OK' if ok else 'FAIL'} — " + t("smoke.ran", secs=f"{self.opts.smoke:g}"))
        self._on_close(exit_code=0 if ok else 1)

    def _on_close(self, exit_code: int | None = None) -> None:
        if self._closing:
            return
        self._closing = True
        self._stop_conn_ticker()
        for job in (getattr(self, "_pump_job", None),):
            if job is not None:
                try:
                    self.root.after_cancel(job)
                except Exception:  # noqa: BLE001
                    pass
        try:
            fut = self.runner.submit(self.conn.disconnect)
            fut.result(timeout=3.0)
        except Exception:  # noqa: BLE001
            pass
        self.runner.stop()
        if self.csv is not None:
            self.csv.close()
            self.csv = None
        self.logger.close()
        try:
            self.root.destroy()
        except Exception:  # noqa: BLE001
            pass
        if exit_code is not None:
            self.exit_code = exit_code


def run_gui(opts) -> int:
    if tk is None:
        print(t("gui.no_tk", err=_TK_ERR), file=sys.stderr)
        return 2
    try:
        root = tk.Tk()
    except Exception as exc:  # noqa: BLE001
        print(t("gui.no_window", err=exc), file=sys.stderr)
        return 2
    app = Hp20App(root, opts)
    app.exit_code = 0
    root.mainloop()
    return app.exit_code


# ====================================================================== CLI
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=t("app.title"))
    p.add_argument("--lang", choices=LANGS, default=None, help=t("cli.lang"))
    p.add_argument("--sim", action="store_true", help=t("cli.sim"))
    p.add_argument("--selftest", action="store_true", help=t("cli.selftest"))
    p.add_argument("--smoke", type=float, nargs="?", const=5.0, default=None, metavar=t("cli.seconds"),
                   help=t("cli.smoke"))
    p.add_argument("--scan-only", action="store_true", help=t("cli.scan_only"))
    p.add_argument("--probe", metavar=t("cli.address_or_name"),
                   help=t("cli.probe"))
    p.add_argument("--address", help=t("cli.address"))
    p.add_argument("--name", help=t("cli.name"))
    p.add_argument("--csv", help=t("cli.csv"))
    p.add_argument("--log", help=t("cli.log"))
    p.add_argument("--gap", type=float, default=hc.WRITE_GAP_S, help=t("cli.gap"))
    p.add_argument("--timeout", type=float, default=hc.RESPONSE_TIMEOUT_S,
                   help=t("cli.timeout"))
    p.add_argument("--retries", type=int, default=0, help=t("cli.retries"))
    p.add_argument("--connect-retries", type=int, default=hc.RECONNECT_MAX_ATTEMPTS,
                   help=t("cli.connect_retries"))
    p.add_argument("--poll", type=float, default=hc.POLL_INTERVAL_S,
                   help=t("cli.poll"))
    p.add_argument("--dev-id", type=lambda s: int(s, 0), default=hc.DEV_ID,
                   help=t("cli.dev_id"))
    p.add_argument("--family", type=lambda s: int(s, 0), default=hc.FAMILY,
                   help=t("cli.family"))
    return p


def _scan_only(opts) -> int:
    async def run() -> int:
        transport = make_transport(opts.sim)
        try:
            found = await transport.scan(6.0)
        except Exception as exc:  # noqa: BLE001
            print(t("conn.scan_failed", err=exc), file=sys.stderr)
            return 2
        print(t("scanonly.found", n=len(found), mode=transport.describe()))
        print(f"  {t('scanonly.col_address'):<20} {t('scanonly.col_name'):<26} {'RSSI':>8}  "
              + t("scanonly.col_services"))
        for r in found:
            print(f"  {r.address:<20} {r.name:<26} {str(r.rssi) + ' dBm':>8}  {r.detail}")
        print("\n" + t("scanonly.hint1"))
        print("     " + t("scanonly.hint2"))
        if not found:
            print("\n" + not_broadcast_hint())
        return 0

    return asyncio.run(run())


def main(argv=None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass
    # --lang must be applied before the parser is built, so --help is in the chosen language too
    pre = argparse.ArgumentParser(add_help=False)
    pre.add_argument("--lang", choices=LANGS, default=None)
    lang = pre.parse_known_args(argv)[0].lang
    if lang:
        set_lang(lang)
    opts = build_parser().parse_args(argv)
    if opts.probe:
        return _probe(opts)
    if opts.selftest:
        return asyncio.run(run_selftest(opts, link_button_states))
    if opts.scan_only:
        return _scan_only(opts)
    return run_gui(opts)


if __name__ == "__main__":
    sys.exit(main())
