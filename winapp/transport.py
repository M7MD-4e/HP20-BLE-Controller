"""Transport layer: abstract interface + real BLE (bleak) + a bridge to a separate asyncio event loop.

bleak runs entirely in AsyncRunner's own thread; the Tk main thread only submits work and polls futures,
so BLE IO never blocks the UI.
"""
from __future__ import annotations

import abc
import asyncio
import concurrent.futures
import threading
from dataclasses import dataclass, field
from typing import Any, Callable

from i18n import t

try:  # bleak is only needed for real BLE; --sim must still work without it
    from bleak import BleakClient, BleakScanner
    from bleak.backends.device import BLEDevice
    BLEAK_ERR: str | None = None
except Exception as _exc:  # noqa: BLE001
    BleakClient = BleakScanner = BLEDevice = None  # type: ignore[assignment]
    BLEAK_ERR = str(_exc)


# Measured on the real device (2026, AA:BB:CC:DD:EE:FF): service fff0, char fff1 [notify, write-without-response]
# does both directions; fff2 [notify, read], fff3 [write-without-response]. The ff01/ff02/ffff in the APK strings
# don't exist on the real device, so characteristics are always "picked by properties after discovery", never hard-coded by UUID
# (the UUID constants had no users left and were removed in 2026-10, so nobody brings them back as a "usable API").
class TransportError(RuntimeError):
    pass


@dataclass
class ScanResult:
    address: str
    name: str
    rssi: int | None = None
    source: str = "ble"
    detail: str = ""
    raw: Any = field(default=None, repr=False)

    def label(self) -> str:
        rssi = f"{self.rssi} dBm" if self.rssi is not None else "RSSI ?"
        return f"{self.name}  [{rssi}]  {self.address}"


class Transport(abc.ABC):
    """The upper layers depend only on these 6 members."""

    def __init__(self) -> None:
        self.on_data: Callable[[bytes], None] | None = None
        self.on_disconnect: Callable[[str], None] | None = None
        self.on_system: Callable[[str], None] | None = None

    def describe(self) -> str:
        return self.__class__.__name__

    @property
    @abc.abstractmethod
    def is_connected(self) -> bool:
        ...

    @property
    def char_summary(self) -> list[str]:
        return []

    @abc.abstractmethod
    async def scan(self, timeout: float = 6.0) -> list[ScanResult]:
        ...

    @abc.abstractmethod
    async def connect(self, target: ScanResult | str | None = None,
                      timeout: float = 20.0) -> None:
        ...

    async def find_by_address(self, address: str, timeout: float = 10.0) -> "ScanResult | None":
        """Stage 1: look up a known address (on Windows this uses the system cache; no advertising needed). The default implementation scans and matches."""
        for result in await self.scan(timeout):
            if result.address.lower() == address.lower():
                return result
        return None

    async def connect_direct(self, address: str, timeout: float = 20.0) -> None:
        """Stage 2: connect directly by address (no cache/advertising needed). The default implementation reuses connect."""
        await self.connect(address, timeout)

    @abc.abstractmethod
    async def disconnect(self) -> None:
        ...

    @abc.abstractmethod
    async def write(self, data: bytes) -> None:
        ...


class BleTransport(Transport):
    """Real BLE GATT transport.

    Characteristic resolution order: known UUID -> scan all characteristics by property (notify/indicate, write).
    If both fail, raise a TransportError with the full characteristic table, so the UUIDs can be fixed against the real device.
    """

    def __init__(self, write_with_response: bool = False,
                 notify_uuid: str | None = None,
                 write_uuid: str | None = None) -> None:
        super().__init__()
        self.write_with_response = write_with_response
        # An explicit override hook (for investigating other firmware); default None = auto-discover
        self.notify_uuid = notify_uuid
        self.write_uuid = write_uuid
        self._client: Any = None
        self._notify_char: Any = None
        self._write_char: Any = None
        self._known: dict[str, Any] = {}
        self._chars: list[str] = []

    def describe(self) -> str:
        return t("transport.ble_mode")

    @property
    def is_connected(self) -> bool:
        return bool(self._client is not None and self._client.is_connected)

    @property
    def char_summary(self) -> list[str]:
        return list(self._chars)

    # ------------------------------------------------------------------ scanning
    async def scan(self, timeout: float = 6.0) -> list[ScanResult]:
        if BleakScanner is None:
            raise TransportError(t("transport.no_bleak", err=BLEAK_ERR))
        found = await BleakScanner.discover(timeout=timeout, return_adv=True)
        results: list[ScanResult] = []
        items = found.items() if isinstance(found, dict) else [(d.address, (d, None)) for d in found]
        for address, pair in items:
            device, adv = pair if isinstance(pair, tuple) else (pair, None)
            name = getattr(device, "name", None)
            if not name and adv is not None:
                name = getattr(adv, "local_name", None)
            rssi = getattr(adv, "rssi", None) if adv is not None else None
            uuids = list(getattr(adv, "service_uuids", []) or []) if adv is not None else []
            detail = ", ".join(uuids[:4])
            results.append(ScanResult(address, name or t("transport.unnamed"), rssi, "ble", detail, device))
            self._known[address] = device
        results.sort(key=lambda r: (r.rssi if r.rssi is not None else -999), reverse=True)
        return results

    # ------------------------------------------------------------------ connecting
    async def connect(self, target: ScanResult | str | None = None,
                      timeout: float = 20.0) -> None:
        if BleakClient is None:
            raise TransportError(t("transport.no_bleak", err=BLEAK_ERR))
        address = target.address if isinstance(target, ScanResult) else (target or "")
        if not address:
            raise TransportError(t("transport.no_address"))
        await self._open_client(self._known.get(address, address), address, timeout)

    async def connect_direct(self, address: str, timeout: float = 20.0) -> None:
        """Stage 2: create a BleakClient straight from the address string (measured: works even when scanning can't find it)."""
        if not address:
            raise TransportError(t("transport.no_address"))
        await self._open_client(address, address, timeout)

    async def find_by_address(self, address: str, timeout: float = 10.0) -> ScanResult | None:
        """Stage 1: BleakScanner.find_device_by_address (uses the system cache; the device need not be advertising)."""
        if BleakScanner is None:
            raise TransportError(t("transport.no_bleak", err=BLEAK_ERR))
        try:
            device = await BleakScanner.find_device_by_address(address, timeout=timeout)
        except Exception as exc:  # noqa: BLE001  bleak raises DeviceNotFound when it can't find it
            if "not found" in str(exc).lower() or "NotFound" in type(exc).__name__:
                return None
            raise TransportError(t("transport.lookup_failed", err=exc)) from exc
        if device is None:
            return None
        self._known[address] = device
        return ScanResult(device.address, getattr(device, "name", None) or t("transport.unnamed"),
                          None, "ble", t("transport.cached_address"), device)

    async def _open_client(self, target: Any, address: str, timeout: float) -> None:
        # Safety net: any leftover from last time (even a half-dead client) must be cleaned up first; otherwise every
        # failure leaves one more zombie connection in the Windows BLE stack: "connects the first time, then less and less".
        await self._cleanup()
        client = BleakClient(target, disconnected_callback=self._on_disconnected,
                             timeout=timeout)
        self._client = client
        try:
            await client.connect()
            self._resolve_chars()
            await client.start_notify(self._notify_char, self._handle_notify)
        except BaseException:      # noqa: BLE001  includes CancelledError: failure and cancellation must both roll back
            await self._cleanup()
            raise
        self._system(t("transport.connected", address=address, notify=self._notify_char.uuid,
                       write=self._write_char.uuid))

    def _resolve_chars(self) -> None:
        """Pick characteristics by property: RX = first with notify/indicate, TX = first with write.

        On the real device fff1 has both notify and write-without-response, so both picks land on the same characteristic.
        Completely independent of UUIDs, and never fails because a UUID differs from the APK strings.
        """
        collection = self._client.services
        chars = list(collection.characteristics.values())
        self._chars = [f"{c.uuid}  handle={getattr(c, 'handle', '?')}  "
                       f"props={','.join(getattr(c, 'properties', []) or [])}"
                       for c in chars]
        notify = self._pick_uuid(chars, self.notify_uuid) or self._pick_props(
            chars, ("notify", "indicate"))
        write = self._pick_uuid(chars, self.write_uuid) or self._pick_props(
            chars, ("write-without-response",)) or self._pick_props(chars, ("write",))
        table = "\n".join(self._chars) or t("transport.no_chars")
        if notify is None:
            raise TransportError(t("transport.no_notify_char", table=table))
        if write is None:
            raise TransportError(t("transport.no_write_char", table=table))
        if len(notify.properties or []) and "write-without-response" in (
                getattr(notify, "properties", []) or []):
            self.write_with_response = False
        self._notify_char, self._write_char = notify, write
        self._system(t("transport.chars_selected", rx=notify.uuid, tx=write.uuid,
                       wwr=self.write_with_response))

    @staticmethod
    def _pick_uuid(chars, uuid: str | None):
        if not uuid:
            return None
        target = str(uuid).lower()
        for c in chars:
            if str(c.uuid).lower() == target:
                return c
        return None

    @staticmethod
    def _pick_props(chars, props: tuple[str, ...]):
        want = set(props)
        for c in chars:
            have = {p.lower() for p in (getattr(c, "properties", []) or [])}
            if have & want:
                return c
        return None

    async def disconnect(self) -> None:
        await self._cleanup()

    async def _cleanup(self) -> None:
        """Common teardown: stop_notify -> disconnect -> set the three references to None.

        References are cleared before awaiting: if the user clicks "Connect" during the await, the old object being torn down is never reused.
        A failure in one step never blocks the next; teardown failing must not become a new leak.
        """
        client, notify = self._client, self._notify_char
        self._clear_refs()
        if client is None:
            return
        try:
            if notify is not None and client.is_connected:
                await client.stop_notify(notify)
        except Exception as exc:  # noqa: BLE001
            self._system(t("transport.stop_notify_error", err=exc))
        try:
            if client.is_connected:
                await client.disconnect()
        except Exception as exc:  # noqa: BLE001
            self._system(t("transport.disconnect_error", err=exc))

    def _clear_refs(self) -> None:
        """Only clear the references (synchronous version): bleak's disconnect callback is synchronous and cannot await."""
        self._client = None
        self._notify_char = None
        self._write_char = None
        self._chars = []

    async def write(self, data: bytes) -> None:
        if not self.is_connected:
            raise TransportError(t("transport.not_connected"))
        await self._client.write_gatt_char(self._write_char, bytes(data),
                                          response=self.write_with_response)

    # ------------------------------------------------------------------ callbacks
    def _handle_notify(self, _char: Any, payload: bytearray) -> None:
        cb = self.on_data
        if cb is not None:
            cb(bytes(payload))

    def _on_disconnected(self, _client: Any) -> None:
        # Same cleanup path (synchronous version): the old client is already gone, so the references must not linger
        self._clear_refs()
        self._system(t("transport.link_lost"))
        cb = self.on_disconnect
        if cb is not None:
            cb(t("transport.link_lost"))

    def _system(self, text: str) -> None:
        cb = self.on_system
        if cb is not None:
            cb(text)


class AsyncRunner:
    """Runs the asyncio event loop in its own daemon thread, so the Tk main thread can submit coroutines and poll results."""

    def __init__(self) -> None:
        self.loop = asyncio.new_event_loop()
        self._thread: threading.Thread | None = None
        self._started = False
        self._futures: set[concurrent.futures.Future] = set()   # in-flight submissions, settled together on stop

    def start(self) -> None:
        if self._started:
            return
        self._started = True
        self._thread = threading.Thread(target=self._run, name="ble-io", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        asyncio.set_event_loop(self.loop)
        self.loop.run_forever()

    def submit(self, fn: Callable[..., Any], *args: Any) -> concurrent.futures.Future:
        """fn is an async callable; the coroutine is created inside the IO thread, so no coroutine is held across threads."""
        fut: concurrent.futures.Future = concurrent.futures.Future()
        if not self._started:
            raise RuntimeError("AsyncRunner is not running")

        def _create() -> None:
            if fut.cancelled():
                return
            try:
                coro = fn(*args)
            except Exception as exc:  # noqa: BLE001
                fut.set_exception(exc)
                return
            task = self.loop.create_task(coro)

            def _done(t: asyncio.Task) -> None:
                self._futures.discard(fut)
                if fut.cancelled():
                    return
                if t.cancelled():
                    fut.cancel()
                elif t.exception() is not None:
                    fut.set_exception(t.exception())
                else:
                    fut.set_result(t.result())

            task.add_done_callback(_done)

        self._futures.add(fut)
        self.loop.call_soon_threadsafe(_create)
        return fut

    def call_soon(self, fn: Callable[..., Any], *args: Any) -> None:
        """Schedule a synchronous call in the IO thread (used by the UI thread, e.g. to wake up polling)."""
        if self._started:
            self.loop.call_soon_threadsafe(fn, *args)

    def stop(self, timeout: float = 3.0) -> None:
        """Stop the IO thread: cancel unfinished tasks -> stop the loop -> join (with an is_alive check).

        After the window closes the thread must never hang; calling it twice is safe. A thread whose join timed out is put back into
        self._thread, so the next stop can retry (instead of dropping the reference and leaving an invisible zombie thread).
        """
        was_started, self._started = self._started, False
        thread, self._thread = self._thread, None
        if not was_started and thread is None:
            return
        if self.loop.is_running():
            try:
                self.loop.call_soon_threadsafe(self._cancel_pending)
                self.loop.call_soon_threadsafe(self.loop.stop)
            except RuntimeError:
                pass
        if thread is not None and thread.is_alive():
            thread.join(timeout=timeout)
            if thread.is_alive():
                self._thread = thread
        # Settle futures still in flight: the UI-side _watch finishes via fut.done(); leaving a future that never settles
        # would leave a wait that never wakes up, even after the window closes.
        for fut in list(self._futures):
            if not fut.done():
                fut.cancel()
        self._futures.clear()

    def _cancel_pending(self) -> None:
        """(Runs in the IO thread) cancel all unfinished tasks; don't leave hanging coroutines for process exit."""
        for task in asyncio.all_tasks(self.loop):
            task.cancel()
