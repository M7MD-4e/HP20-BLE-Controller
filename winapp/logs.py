"""Frame log, connection event log and CSV (two formats: full / compact)."""
from __future__ import annotations

import csv
from typing import Callable
import datetime as _dt
import os
import sys
import time
from collections import deque
from dataclasses import dataclass

from i18n import t

ENCODING = "utf-8-sig"      # with BOM, so Excel doesn't decode non-ASCII text as GBK/ANSI garbage


def default_logs_dir() -> str:
    """Default logs folder.

    - Running from source: `<parent of winapp>/logs` (the parent of the program folder);
    - Packaged as an exe (`sys.frozen`) the winapp folder doesn't exist, so use **logs/ next to the exe**:
      double-click, shortcut or launching from any folder all write to the same writable place.
    """
    if getattr(sys, "frozen", False):
        return os.path.join(os.path.dirname(os.path.abspath(sys.executable)), "logs")
    here = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(os.path.dirname(here), "logs")


def legacy_logs_hint(new_dir: str, cwd: str | None = None) -> str | None:
    """Older versions wrote logs to <current working directory>/logs; if CSVs are still there, give a one-line migration hint.

    Since the default folder moved to default_logs_dir (parent of the program folder), launching from another cwd
    can't find the old logs, so on startup we hint once "old location -> new location".
    """
    old = os.path.join(cwd or os.getcwd(), "logs")
    if os.path.abspath(old) == os.path.abspath(new_dir):
        return None
    try:
        names = os.listdir(old)
    except OSError:
        return None
    if not any(name.lower().endswith(".csv") for name in names):
        return None
    return t("logs.legacy_hint", old=old, new=new_dir)


def _now_iso() -> str:
    return _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]


@dataclass(frozen=True)
class LogRecord:
    ts: str
    direction: str      # "TX" | "RX" | "EXC" | "SYS"
    text: str

    def format(self) -> str:
        return f"{self.ts} {self.direction:<3} {self.text}"


class FrameLogger:
    """In-memory ring buffer + optional append-to-file."""

    def __init__(self, path: str | None = None, keep: int = 4000) -> None:
        self.records: deque[LogRecord] = deque(maxlen=keep)
        self.path = path
        self._fh = None
        self.on_error: Callable[[str], None] | None = None
        self.write_errors = 0
        self.last_error = ""
        self._reported = False
        if path:
            self._open()

    def _open(self) -> None:
        os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
        self._fh = open(self.path, "a", encoding=ENCODING)

    def log(self, direction: str, text: str) -> LogRecord:
        rec = LogRecord(_now_iso(), direction, text)
        self.records.append(rec)     # the in-memory ring buffer always succeeds, so the UI still shows it
        if self._fh is not None:
            try:
                self._fh.write(rec.format() + "\n")
                self._fh.flush()
            except Exception as exc:  # noqa: BLE001
                # a disk-write failure must never propagate back to the event pump (disk full = frozen UI, an old trap)
                self._report_error(exc)
        return rec

    def _report_error(self, exc: Exception) -> None:
        self.write_errors += 1
        if self._reported:
            return                    # report only once, to avoid flooding on every frame
        self._reported = True
        self.last_error = t("logs.frame_write_failed", err=exc)
        cb = self.on_error
        if cb is not None:
            cb(self.last_error)

    def save(self, path: str) -> int:
        with open(path, "w", encoding=ENCODING) as fh:
            for rec in self.records:
                fh.write(rec.format() + "\n")
        return len(self.records)

    def close(self) -> None:
        if self._fh is not None:
            self._fh.close()
            self._fh = None


# Full CSV: every field, for later analysis
# Timer = heating time / sleep countdown (device's remaining time MM:SS / OFF); W2 raw keeps the raw value
# The frame has no fan information (W2 bit13 was disproved), so there is no fan column
# Header text follows the phone APP's naming and the UI language; **column order and values never change**, only the text


def csv_header() -> tuple[str, ...]:
    """Header row of the full CSV in the current language."""
    return tuple(t(f"csv.{key}") for key in (
        "time", "iso_time", "cur_temp", "target_temp", "out_power", "supply_power",
        "power_pct", "voltage", "mode", "mode_name", "channel", "out_state", "w2_raw", "timer"))


def compact_header() -> tuple[str, ...]:
    """Compact CSV: matches the phone APP's three columns, for direct comparison."""
    return (t("csv.time"), "V(℃)", "A(W)")


def _elapsed_text(seconds: float) -> str:
    """Session-relative time -> HH:MM:SS:mmm (milliseconds separated by a colon, same as the phone APP)."""
    seconds = max(0.0, seconds)
    hours, rest = divmod(int(seconds), 3600)
    minutes, secs = divmod(rest, 60)
    millis = int(round((seconds - int(seconds)) * 1000)) % 1000
    return f"{hours:02d}:{minutes:02d}:{secs:02d}:{millis:03d}"


class CsvRecorder:
    """Full CSV. Flushes to disk every flush_every rows (per-row flushing causes write jitter on Windows)."""

    kind = "full"

    @property
    def header(self) -> tuple[str, ...]:
        return csv_header()

    def __init__(self, path: str, flush_every: int = 10, encoding: str = ENCODING) -> None:
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self.path = path
        self.rows = 0
        self.encoding = encoding
        self._flush_every = max(1, int(flush_every))
        self.on_error: Callable[[str], None] | None = None
        self.write_errors = 0
        self.last_error = ""
        self._reported = False
        self._fh = open(path, "w", encoding=encoding, newline="")
        self._writer = csv.writer(self._fh)
        self._writer.writerow(self.header)
        self._fh.flush()

    def record(self, status) -> None:
        """status is an hp20_commands.RealtimeStatus; temp_c comes from payload[0:2].

        Write errors are swallowed right here (reported once): the CSV is a side recording; a disk error must not
        interrupt acquisition, and certainly must not freeze the UI via the event pump.
        """
        try:
            self._writer.writerow((
                f"{time.time():.3f}", _now_iso(), status.current_temp, status.target_temp,
                status.effective_power_w, status.supply_power_w,   # 0 when not heating (column name unchanged)
                f"{status.power_percent:.1f}", status.input_voltage_raw,
                status.mode, status.mode_name, status.channel_or_stage,
                status.output_state_text, status.w2, status.timer_text,
            ))
            self._rows_written()
        except Exception as exc:  # noqa: BLE001
            self._report_error(exc)

    def _report_error(self, exc: Exception) -> None:
        self.write_errors += 1
        if self._reported:
            return
        self._reported = True
        self.last_error = t("logs.csv_write_failed", err=exc)
        cb = self.on_error
        if cb is not None:
            cb(self.last_error)

    def _rows_written(self) -> None:
        self.rows += 1
        if self.rows % self._flush_every == 0:
            self._fh.flush()

    def close(self) -> int:
        if self._fh is not None:
            self._fh.flush()
            self._fh.close()
            self._fh = None
        return self.rows


class CompactCsvRecorder(CsvRecorder):
    """Compact CSV: time (session-relative) / temperature (1 decimal) / power (raw [6]).

    Header matches the phone APP: Time,V(℃),A(W)
    """

    kind = "compact"

    @property
    def header(self) -> tuple[str, ...]:
        return compact_header()

    def __init__(self, path: str, flush_every: int = 10, encoding: str = ENCODING) -> None:
        super().__init__(path, flush_every=flush_every, encoding=encoding)
        self._t0 = time.monotonic()

    def record(self, status) -> None:
        try:
            self._writer.writerow((
                _elapsed_text(time.monotonic() - self._t0),
                f"{status.current_temp:.1f}",
                status.output_power_w,
            ))
            self._rows_written()
        except Exception as exc:  # noqa: BLE001
            self._report_error(exc)


def make_recorder(kind: str, path: str):
    return CompactCsvRecorder(path) if kind == "compact" else CsvRecorder(path)
