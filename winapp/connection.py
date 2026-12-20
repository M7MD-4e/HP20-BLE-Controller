"""Connect/reconnect state machine: scan -> connect -> handshake, back off and retry on failure; reconnect automatically in the background after a drop.

Measured on the real device (2026-10-17): the device can be held by the phone APP or asleep, fail to connect or drop with
"Not connected" midway, and for a while not show up in scans at all. Therefore:
  - Every attempt **scans again** to get a fresh BLEDevice (old objects are never reused);
  - Back off 1/2/4/8 s, retrying at most RECONNECT_MAX_ATTEMPTS times;
  - When nothing is found, give actionable text instead of a single log line;
  - Reconnect automatically after a drop; after success, handshake/identify again and resume polling.
"""
from __future__ import annotations

import asyncio
import time
from collections import deque
from dataclasses import dataclass
from typing import Awaitable, Callable

import hp20_commands as hc
from i18n import t
from transport import ScanResult

# event kinds
EVT_STAGE = "stage"
EVT_SCAN = "scan"
EVT_CONNECT_OK = "connect_ok"
EVT_CONNECT_FAIL = "connect_fail"
EVT_DISCONNECTED = "disconnected"
EVT_RECONNECT_START = "reconnect_start"
EVT_RECONNECT_OK = "reconnect_ok"
EVT_NOT_FOUND = "not_found"
EVT_GIVE_UP = "give_up"
EVT_CANCELLED = "cancelled"


def not_broadcast_hint() -> str:
    """Actionable hint shown when the device can't be found (current language)."""
    return t("conn.not_broadcast")


# Total connection budget: three stages + full backoff can reach 90s+ (one real-device run took 94.5s) while the user just waits.
# When over budget, stop and give an actionable hint instead of silently retrying (text: i18n key conn.budget_hint).
DEFAULT_TOTAL_BUDGET_S = 45.0

# Automatic choice without --address / --name: only a **single** candidate counts as unambiguous.
# It used to take found[0] unconditionally (the strongest-RSSI BLE device of any kind), so even the wrong device got a green light (P0).
MAX_AUTO_CANDIDATES = 1


def pick_unique_candidate(found) -> ScanResult | None:
    """Return the candidate if the scan has exactly one, otherwise None (leave the choice to the user)."""
    results = list(found or [])
    if len(results) == MAX_AUTO_CANDIDATES:
        return results[0]
    return None


STATE_IDLE = "idle"
STATE_CONNECTING = "connecting"
STATE_CONNECTED = "connected"
STATE_RECONNECTING = "reconnecting"
STATE_FAILED = "failed"


@dataclass(frozen=True)
class ConnectEvent:
    ts: float
    kind: str
    detail: str
    attempt: int = 0

    def stamp(self) -> str:
        return time.strftime("%H:%M:%S", time.localtime(self.ts))

    def format(self) -> str:
        attempt = f"#{self.attempt}" if self.attempt else ""
        return f"{self.stamp()}  {self.kind}{attempt}  {self.detail}"


class ConnectionManager:
    """Keeps "scan-connect-handshake" and "reconnect after a drop" in one place; only cares whether we get connected.

    Actual data exchange is still in Hp20Device; this class only calls transport.connect / device.open.
    """

    def __init__(self, transport, device, *, address: str | None = None,
                 name_hint: str | None = None, scan_timeout: float = 6.0,
                 find_timeout: float = 6.0, connect_timeout: float = 15.0,
                 max_retries: int = hc.RECONNECT_MAX_ATTEMPTS,
                 backoff: tuple[float, ...] = hc.RECONNECT_BACKOFF_S,
                 sleep: Callable[[float], Awaitable[None]] | None = None,
                 auto_reconnect: bool = True, keep_events: int = 50,
                 total_budget: float = DEFAULT_TOTAL_BUDGET_S,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.transport = transport
        self.device = device
        self.address = address
        self.name_hint = name_hint
        self.scan_timeout = scan_timeout
        self.find_timeout = find_timeout
        self.connect_timeout = connect_timeout
        self.last_address: str | None = address
        self.stage_log: list[tuple[str, bool]] = []     # lets tests assert the order of the three stages
        self.max_retries = max(1, int(max_retries))
        self.backoff = tuple(backoff) or (1.0,)
        self._sleep = sleep or asyncio.sleep
        self.auto_reconnect = auto_reconnect
        self.events: deque[ConnectEvent] = deque(maxlen=keep_events)
        self.on_event: Callable[[ConnectEvent], None] | None = None
        self.state = STATE_IDLE
        self.attempt = 0
        self.total_attempts = 0
        self.last_error = ""
        self.delays: list[float] = []      # lets tests assert the backoff sequence
        self.total_budget = max(0.05, float(total_budget))
        self._clock = clock
        self.started_at: float | None = None
        self.stage_text = ""               # current stage; the UI shows "② Direct connect … 12s"
        self.budget_exhausted = False
        self._preferred: ScanResult | None = None
        self._task: asyncio.Task | None = None
        self._closing = False
        self._cancel_requested = False
        self.device.on_disconnect = self._on_down

    # ---------------------------------------------------------------- state
    @property
    def connected(self) -> bool:
        return self.state == STATE_CONNECTED and self.transport.is_connected

    def state_text(self) -> str:
        if self.state == STATE_CONNECTED:
            return t("conn.connected")
        if self.state == STATE_RECONNECTING:
            return t("conn.reconnecting", n=self.attempt, total=self.max_retries)
        if self.state == STATE_CONNECTING:
            return t("conn.connecting", n=self.attempt, total=self.max_retries)
        if self.state == STATE_FAILED:
            return t("conn.failed")
        return t("conn.idle")

    def elapsed(self) -> float:
        """Seconds spent on this connection so far (refreshed every second by the UI)."""
        if self.started_at is None:
            return 0.0
        return max(0.0, self._clock() - self.started_at)

    def remaining(self) -> float:
        if self.started_at is None:
            return self.total_budget
        return max(0.0, self.total_budget - self.elapsed())

    def progress_text(self) -> str:
        """Progress for the UI, e.g. "② Direct connect … 12s"."""
        if not self.stage_text:
            return self.state_text()
        return f"{self.stage_text} … {self.elapsed():.0f}s"

    def _budget_hint(self) -> str:
        return t("conn.budget_hint", elapsed=f"{self.elapsed():.0f}", budget=f"{self.total_budget:g}")

    def recent(self, limit: int = 20) -> list[ConnectEvent]:
        return list(self.events)[-limit:]

    # ---------------------------------------------------------------- public API
    async def connect(self, preferred: ScanResult | None = None) -> bool:
        """First connection, with backoff retries. Returns False if the user cancels (no exception; the UI finishes normally)."""
        self._closing = False
        self._cancel_requested = False
        self._preferred = preferred
        self.state = STATE_CONNECTING
        self.started_at = self._clock()
        self.budget_exhausted = False
        self.stage_text = ""
        task = asyncio.current_task()
        self._task = task          # cancel() uses it to interrupt "the stage currently waiting"
        ok = False
        try:
            # hard timeout: no stage can get stuck past the total budget
            ok = await asyncio.wait_for(self._attempt_loop(is_reconnect=False),
                                       timeout=self.total_budget)
        except asyncio.TimeoutError:
            ok = await self._stop_on_budget()
        except asyncio.CancelledError:
            ok = False             # the user clicked "Cancel connect": common cleanup below
        finally:
            if self._task is task:
                self._task = None
        if self._cancel_requested:
            await self._abort(t("conn.what_connect"))
            return False
        return ok

    async def disconnect(self) -> None:
        """User-initiated disconnect: turn off automatic reconnect and clean up both sides."""
        self._closing = True
        self.cancel()
        await self.device.close()
        try:
            await self.transport.disconnect()
        except Exception:  # noqa: BLE001
            pass
        self.state = STATE_IDLE
        self.attempt = 0
        self._emit(EVT_DISCONNECTED, t("conn.user_disconnect"))

    def cancel(self) -> None:
        """Cancel the current connect/reconnect attempt.

        Sets _closing: after a cancel there must **never be an automatic reconnect** (that is the drop path's behaviour).
        The actual interruption is task.cancel(), which can break into whichever stage is waiting (① lookup / ② direct / ③ scan).
        """
        self._cancel_requested = True
        self._closing = True
        task, self._task = self._task, None
        if task is not None and not task.done():
            task.cancel()

    async def abort(self) -> None:
        """Cancel and clean up (the UI thread's "Cancel connect" comes here: cancel + release the link + state back to not connected)."""
        self.cancel()
        await self._abort(t("conn.what_connect"))

    async def _abort(self, label: str) -> None:
        """Release the link, set the state back to "not connected", and give a one-line hint with the elapsed time."""
        self._closing = True
        self.stage_text = ""
        try:
            await self._safe_close()      # device.close() + transport.disconnect() -> _cleanup()
        except Exception:  # noqa: BLE001
            pass
        self.state = STATE_IDLE
        self.attempt = 0
        self._emit(EVT_CANCELLED, t("conn.cancelled", what=label, secs=f"{self.elapsed():.1f}"))

    # ---------------------------------------------------------------- reconnecting
    def _on_down(self, reason: str) -> None:
        if self._closing or not self.auto_reconnect:
            return
        self._emit(EVT_DISCONNECTED, reason or t("conn.link_down"))
        if self._task is not None and not self._task.done():
            return
        self.state = STATE_RECONNECTING
        self.started_at = self._clock()
        self.budget_exhausted = False
        self.stage_text = ""
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self._task = loop.create_task(self._reconnect(), name="hp20-reconnect")

    async def _reconnect(self) -> None:
        try:
            await self.device.close()          # stop polling, clear in-flight state
        except Exception:  # noqa: BLE001
            pass
        try:
            await self.transport.disconnect()
        except Exception:  # noqa: BLE001
            pass
        try:
            ok = await asyncio.wait_for(self._attempt_loop(is_reconnect=True),
                                        timeout=self.total_budget)
        except asyncio.TimeoutError:
            ok = await self._stop_on_budget()
        except asyncio.CancelledError:
            ok = False
        if self._cancel_requested:
            await self._abort(t("conn.what_reconnect"))
            return
        if not ok:
            self.state = STATE_FAILED

    # ---------------------------------------------------------------- main loop
    async def _attempt_loop(self, is_reconnect: bool) -> bool:
        tries = self.max_retries + 1        # first try + max_retries retries
        for attempt in range(1, tries + 1):
            self.attempt = attempt
            if self._closing:
                return False
            if self.remaining() <= 0:
                return await self._stop_on_budget()
            ok, detail = await self._try_stages()
            if ok:
                self.state = STATE_CONNECTED
                self.last_error = ""
                self._emit(EVT_RECONNECT_OK if is_reconnect else EVT_CONNECT_OK,
                           detail, attempt)
                return True
            self.last_error = detail
            self._emit(EVT_CONNECT_FAIL, detail or not_broadcast_hint(), attempt)
            if attempt <= self.max_retries:
                delay = self.backoff[min(attempt - 1, len(self.backoff) - 1)]
                if delay >= self.remaining():
                    # the backoff is longer than the remaining budget: no point waiting, stop now
                    return await self._stop_on_budget()
                self.delays.append(float(delay))
                self._emit(EVT_RECONNECT_START,
                           t("conn.retry_in", delay=f"{delay:g}", n=attempt + 1, total=tries), attempt + 1)
                await self._sleep(delay)
        if self._closing:
            return False            # user cancelled: don't add "giving up / not found" noise
        self.state = STATE_FAILED if not self.connected else self.state
        if not self.connected:
            self._emit(EVT_NOT_FOUND, not_broadcast_hint(), tries)
        self._emit(EVT_GIVE_UP, self.last_error or not_broadcast_hint(), tries)
        return False

    async def _stop_on_budget(self) -> bool:
        """Total budget used up: stop and give an actionable hint (no more silent retries)."""
        self.budget_exhausted = True
        self.state = STATE_FAILED
        self.stage_text = ""
        hint = self._budget_hint()
        self.last_error = hint
        try:
            await self._safe_close()
        except Exception:  # noqa: BLE001
            pass
        self._emit(EVT_NOT_FOUND, hint, self.attempt)
        self._emit(EVT_GIVE_UP, hint, self.attempt)
        return False

    async def _try_stages(self) -> tuple[bool, str]:
        """Three-stage connect (measured: "can't find it in a scan" != "can't connect").

        ① find_device_by_address (system cache, 6s) -> connect
        ② create a BleakClient straight from the address (15s) -> connect
        ③ scan again (6s, match by name/address) -> connect
        Each stage has its own timeout; each emits a stage event when it starts so the UI can show progress; only when all three fail does the outer backoff take over.
        Measured: ① often waits 10s and still fails, ② succeeds after about 18s, so the defaults were tightened to 6/15/6,
        so the user isn't left without feedback for long. Reconnects start from the last address.
        """
        address = self.last_address or self.address
        if not address and self._preferred is not None:
            address = self._preferred.address
        errors: list[str] = []

        def _timeout(default: float) -> float:
            """No stage timeout may exceed what's left of the total budget, so the total time stays bounded."""
            return max(0.05, min(float(default), self.remaining()))

        if address:
            self.stage_text = t("conn.stage1", address=address)
            self._emit(EVT_STAGE, self.stage_text, self.attempt)
            result = None
            try:
                result = await self.transport.find_by_address(address, _timeout(self.find_timeout))
            except Exception as exc:  # noqa: BLE001
                errors.append(t("conn.stage1_error", err=exc))
            if result is not None:
                ok, err = await self._connect_and_open(result, "①")
                if ok:
                    return True, t("conn.stage1_ok", name=result.name, address=result.address)
                errors.append(err)
            elif not errors:
                errors.append(t("conn.stage1_missing"))

        if address and self.remaining() > 0:
            self.stage_text = t("conn.stage2", address=address)
            self._emit(EVT_STAGE, self.stage_text, self.attempt)
            connected = False
            try:
                await self.transport.connect_direct(address, _timeout(self.connect_timeout))
                connected = True
            except Exception as exc:  # noqa: BLE001
                errors.append(t("conn.stage2_error", err=exc))
                await self._safe_close()
            if connected:
                ok, err = await self._open_after_connect("②")
                if ok:
                    self.last_address = address
                    return True, t("conn.stage2_ok", address=address)
                errors.append(err)

        if self.remaining() > 0:
            self.stage_text = t("conn.stage3")
            self._emit(EVT_STAGE, self.stage_text, self.attempt)
        result = await self._resolve_by_scan(_timeout(self.scan_timeout))
        if result is None:
            errors.append(t("conn.stage3_none"))
        else:
            ok, err = await self._connect_and_open(result, "③")
            if ok:
                return True, t("conn.stage3_ok", name=result.name, address=result.address)
            errors.append(err)
        return False, " | ".join(errors)

    async def _connect_and_open(self, result: ScanResult, tag: str) -> tuple[bool, str]:
        try:
            await self.transport.connect(result, self.connect_timeout)
        except Exception as exc:  # noqa: BLE001
            await self._safe_close()
            return False, t("conn.connect_failed", tag=tag, err=exc)
        ok, err = await self._open_after_connect(tag)
        if not ok:
            return False, err
        self.last_address = result.address
        return True, ""

    async def _open_after_connect(self, tag: str) -> tuple[bool, str]:
        """Once the link is up, the **handshake/identification must succeed** before it counts as connected.

        P0: device.open() used to return normally on "identification failed / identified as non-HP20", so the upper layer
        reported CONNECTED with a green light. A working link != the right device; the identification result must be part of the decision.
        """
        try:
            opened = await self.device.open()
        except Exception as exc:  # noqa: BLE001
            await self._safe_close()
            return False, t("conn.handshake_failed", tag=tag, err=exc)
        if opened:
            return True, ""
        info = getattr(self.device, "info", None)
        what = (t("conn.what_type", type=info.device_type, header=f"{info.dev_header:04X}") if info is not None
                else t("conn.what_no_reply"))
        await self._safe_close()
        return False, t("conn.not_hp20", tag=tag, what=what)

    async def _safe_close(self) -> None:
        try:
            await self.device.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            await self.transport.disconnect()
        except Exception:  # noqa: BLE001
            pass

    async def _resolve_by_scan(self, timeout: float | None = None) -> ScanResult | None:
        """Stage 3: scan again, then match by address/name."""
        timeout = self.scan_timeout if timeout is None else float(timeout)
        self._emit(EVT_SCAN, t("conn.scan", secs=f"{timeout:g}"), self.attempt)
        try:
            found = await self.transport.scan(timeout)
        except Exception as exc:  # noqa: BLE001
            self.last_error = t("conn.scan_failed", err=exc)
            return None
        wanted = (self.address or self.last_address or
                  (self._preferred.address if self._preferred else None))
        if wanted:
            for r in found:
                if r.address.lower() == wanted.lower():
                    return r
        if self.name_hint:
            hint = self.name_hint.lower()
            for r in found:
                if hint in (r.name or "").lower():
                    return r
        if wanted is None:
            # Never connect blindly: with several candidates, let the user pick in the drop-down (it used to take the strongest-RSSI device of any kind)
            return pick_unique_candidate(found)
        return None

    # ---------------------------------------------------------------- events
    def _emit(self, kind: str, detail: str, attempt: int = 0) -> None:
        event = ConnectEvent(time.time(), kind, detail, attempt)
        self.events.append(event)
        cb = self.on_event
        if cb is not None:
            cb(event)
