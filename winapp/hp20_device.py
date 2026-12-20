"""HP20 device layer: identification, one-command-in-flight transactions, throttled writes, pausable polling, timeouts.

All timing constants come from the disassembly evidence in docs/hp20_protocol.md §8:
  polling 125 ms / reply timeout 1000 ms / wait granularity 10 ms / write gap 15 ms /
  one command in flight (reject when busy) / pause polling before a write / wait 1 s after connecting before the handshake.

All coroutines run in transport.AsyncRunner's IO thread; callbacks also fire in that thread, so the UI must hand them over itself.
"""
from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from typing import Callable

import framing
import hp20_commands as hc
from i18n import t
from transport import Transport

# The official APP's own "busy" message (i18n key device.busy), shown when a second user command arrives


@dataclass
class DeviceInfo:
    dev_header: int
    device_type: str
    is_hp20: bool


@dataclass
class DeviceStats:
    tx_frames: int = 0
    rx_frames: int = 0
    timeouts: int = 0
    retries: int = 0
    busy_rejects: int = 0
    bad_status: int = 0
    empty_acks: int = 0
    stale_replies: int = 0      # S2: late replies that were discarded (not in __str__, to keep the log format unchanged)

    def __str__(self) -> str:
        return t("device.stats", tx=self.tx_frames, rx=self.rx_frames, timeouts=self.timeouts,
                 retries=self.retries, busy=self.busy_rejects, empty=self.empty_acks)


class Hp20Device:
    def __init__(self, transport: Transport, dev_id: int = hc.DEV_ID,
                 family: int = hc.FAMILY, timeout: float = hc.RESPONSE_TIMEOUT_S,
                 tick: float = hc.TIMEOUT_TICK_S, write_gap: float = hc.WRITE_GAP_S,
                 poll_interval: float = hc.POLL_INTERVAL_S, retries: int = 0,
                 auto_refresh_params: bool = False,
                 require_nonempty_ack: bool = True,
                 handshake_delay: float | None = None) -> None:
        self.transport = transport
        self.dev_id = dev_id
        self.family = family
        self.timeout = timeout
        self.tick = tick
        self.write_gap = write_gap
        self.poll_interval = poll_interval
        self.retries = retries
        # Off by default: W2 changes every second while the timer runs; the old "re-read 0x04+0x0C whenever W2 changes"
        # sent two parameter reads per second and showed a hint each time, dragging the UI down. If needed, trigger only on "mode change", silently.
        # Off by default: W2 changes every second while the timer runs; "re-read 0x04+0x0C whenever W2 changes" sent two parameter
        # reads per second and showed a hint each time, dragging the UI down (bug reported by the user in phase L).
        # When needed, trigger only on "mode change", and the internal reads stay silent (nothing in the UI hint area).
        self.auto_refresh_params = auto_refresh_params
        # The real device's write-command replies carry a 1-byte payload; an empty payload counts as an abnormal reply
        self.require_nonempty_ack = require_nonempty_ack
        # None = use the protocol constant; tests/reconnects can inject a shorter value
        self.handshake_delay = handshake_delay

        # callbacks (all fire in the IO thread)
        self.on_frame: Callable[[str, bytes], None] | None = None
        self.on_status: Callable[[hc.RealtimeStatus], None] | None = None
        self.on_params: Callable[[str, object, bool], None] | None = None
        self.on_system: Callable[[str], None] | None = None
        self.on_disconnect: Callable[[str], None] | None = None
        self.on_identified: Callable[[DeviceInfo], None] | None = None

        self.stats = DeviceStats()
        self.info: DeviceInfo | None = None
        self.identified = False
        self.hp20: bool | None = None
        self.status: hc.RealtimeStatus | None = None
        self.presets: list[int] | None = None
        self.reflow: list[int] | None = None
        self.repair: list[int] | None = None
        self.device_name: str | None = None

        self._parser = framing.FrameParser(header=framing.RESP_HEADER)
        self._inbox: list[framing.Frame] = []
        self._tasks: list[asyncio.Task] = []
        self._running = False
        self._lock = asyncio.Lock()        # transaction slot: all send/receive is serialised
        self._cmd_inflight = False         # a user command is in flight (the App's field_4b busy flag)
        self._poll_paused = False
        self._blocked = False
        self._refresh_pending = False
        self._refresh_attempts = 0
        # why open() failed ("" / "no_reply" / "not_hp20"); --probe uses it to choose exit code 1 or 2
        self.open_failure = ""
        # S2 "owed replies" table: cmd -> expiry time. Protocol frames have no sequence number, so the only way to tell whether
        # the next frame for the same cmd is a late reply is "which request timed out". At most one owed reply per cmd, so they never stack up.
        self._stale: dict[int, float] = {}
        self._last_mode: int | None = None
        # Polling is scheduled on absolute times (matching the App's Timer.periodic(125ms)); used to wake up at once when the interval changes
        self._interval_event = asyncio.Event()
        self._last_write = 0.0

    # ---------------------------------------------------------------- lifecycle
    async def open(self, handshake_delay: float | None = None) -> bool:
        """Handshake/identify and start polling; returns **whether identification really succeeded**.

        When it returns False the upper layer must never report CONNECTED (P0 "fake connection success"). The reason stays in
        self.open_failure ("no_reply" / "not_hp20") so --probe can choose exit code 1 or 2.
        """
        if self._running:
            return self.identified and bool(self.hp20)
        # Connecting to the wrong device last time sets _blocked; without resetting it, switching back to the real device would "show identified but silently drop every command"
        self._blocked = False
        self.identified = False
        self.info = None
        self.hp20 = None
        self.open_failure = ""
        self._parser.reset()
        self._inbox.clear()
        self._stale.clear()
        self.transport.on_data = self._on_data
        self.transport.on_disconnect = self._on_transport_down
        self.transport.on_system = self._system
        self._running = True
        self._last_write = 0.0
        delay = (self.handshake_delay if handshake_delay is None else handshake_delay)
        delay = hc.POST_CONNECT_DELAY_S if delay is None else delay
        if delay > 0:
            await asyncio.sleep(delay)      # App: connect -> 1s -> discover/subscribe -> 1s -> handshake
        info = await self.identify()
        if info is None or not info.is_hp20:
            self.open_failure = "no_reply" if info is None else "not_hp20"
            self._system(t("device.poll_not_started", reason=(t("device.no_ident_reply") if info is None else
                                          t("device.not_hp20_type", type=info.device_type))))
            return False
        loop = asyncio.get_running_loop()
        self._tasks = [loop.create_task(self._poller(), name="hp20-poller")]
        self._system(t("device.poll_started", ms=f"{self.poll_interval * 1000:.0f}"))
        return True

    async def close(self) -> None:
        self._running = False
        for task in self._tasks:
            task.cancel()
        for task in self._tasks:
            try:
                await task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
        self._tasks = []
        self._fail_pending("closed", cancel=True)
        self.transport.on_data = None
        self.transport.on_disconnect = None

    @property
    def polling(self) -> bool:
        """Whether the polling task is running (should be True after a successful connect)."""
        return any(not t.done() for t in self._tasks)

    @property
    def dropped_frames(self) -> int:
        """Bytes/bad frames dropped by the parser (the "Dropped" count in the diagnostics panel)."""
        return self._parser.dropped + self._parser.bad_lrc

    @property
    def last_status(self) -> hc.RealtimeStatus | None:
        """Latest live status (alias, for external probes)."""
        return self.status

    # ---------------------------------------------------------------- identification
    async def identify(self) -> DeviceInfo | None:
        frame = await self.request_frame(
            hc.frame_identify(dev_id=self.dev_id, family=self.family),
            hc.CMD_IDENTIFY, t("cmd.identify"), pause_poll=False)
        if frame is None:
            self._system(t("device.ident_no_reply"))
            self.identified = False
            return None
        if len(frame.payload) < 2:
            self._system(t("device.ident_short", hex=frame.hex()))
            self.identified = False
            return None
        if frame.dev_header != hc.DEV_HEADER:
            # The real device's identify reply has device header FF FF; the model is read only from the first two payload bytes
            self._system(t("device.ident_header", header=f"{frame.dev_header:04X}",
                           payload=framing.to_hex(frame.payload[:2])))
        header = frame.payload[0] | (frame.payload[1] << 8)
        is_hp20 = header == hc.DEV_HEADER
        info = DeviceInfo(header, hc.DEV_TYPES.get(header, t("device.unknown_type", header=f"{header:04X}")), is_hp20)
        self.info, self.identified, self.hp20 = info, True, is_hp20
        if is_hp20:
            self._system(t("device.ident_ok", type=info.device_type, header=f"{header:04X}"))
        else:
            self._blocked = True
            self._system(t("device.ident_not_hp20", type=info.device_type, header=f"{header:04X}"))
        cb = self.on_identified
        if cb is not None:
            cb(info)
        return info

    # ---------------------------------------------------------------- transaction primitives
    async def request(self, cmd: int, payload: bytes = b"", description: str = "", *,
                      pause_poll: bool = True, internal: bool = False,
                      raw: bytes | None = None) -> framing.Frame | None:
        """One complete transaction: serialised + throttled + wait for the reply. Returns the reply frame or None.

        Priority layers (same as the App's runWithRealDataPaused):
        - User commands: pause polling first, then take the transaction slot; reject as busy only if "another user command is already in flight"
          (the App's "busy, duplicate call rejected"); never fails just because a poll happens to be running;
        - Polling (internal): silently skip this round if any transaction is in flight or a pause is requested.
        """
        if self._blocked:
            if cmd != hc.CMD_IDENTIFY:
                self._system(t("device.ignore_not_hp20", cmd=f"{cmd:02X}"))
            return None
        if internal:
            if self._cmd_inflight or self._poll_paused or self._lock.locked():
                return None
        elif self._cmd_inflight:
            self.stats.busy_rejects += 1
            self._system(t("device.busy", what=description or f"0x{cmd:02X}"))
            return None
        else:
            self._cmd_inflight = True
        paused_here = False
        if pause_poll and not self._poll_paused:
            self._poll_paused = True
            paused_here = True
        try:
            async with self._lock:
                return await self._transact(cmd, payload, description, raw)
        finally:
            if paused_here:
                self._poll_paused = False
            if not internal:
                self._cmd_inflight = False

    async def request_frame(self, frame: bytes, cmd: int, description: str, *,
                            pause_poll: bool = True,
                            internal: bool = False) -> framing.Frame | None:
        """Send one transaction with a frame built by hp20_commands.frame_* (arguments were validated while building it).

        The device layer no longer builds payloads by hand: each protocol layout has a single source, hc.frame_*, and with
        it the argument checks came back (index <= 4, channel <= 3, 8 u16 values, 20-byte name): invalid arguments raise
        ValueError **before a frame is sent**, instead of quietly sending a strange frame.
        """
        return await self.request(cmd, b"", description, pause_poll=pause_poll,
                                  internal=internal, raw=bytes(frame))

    async def _transact(self, cmd: int, payload: bytes, description: str,
                        raw: bytes | None) -> framing.Frame | None:
        attempts = self.retries + 1
        for attempt in range(attempts):
            gap = self.write_gap - (time.monotonic() - self._last_write)
            if gap > 0:
                await asyncio.sleep(gap)
            data = raw if raw is not None else framing.build_frame(
                cmd, payload, dev_id=self.dev_id, family=self.family)
            self._drop_inbox(cmd)      # clear stale replies for the same cmd so pairing never mixes them up
            # The TX log event is still emitted before the write: the simulator replies inside write(), otherwise the log would show RX first.
            # But the **count** must wait until the write succeeds; counting a frame whose write failed would make the stats, our only evidence, lie.
            self._emit_frame("TX", data)
            await self.transport.write(data)
            self.stats.tx_frames += 1
            self._last_write = time.monotonic()
            reply = await self._await_response(cmd)
            if reply is not None:
                if (self.require_nonempty_ack and cmd != hc.CMD_IDENTIFY
                        and len(reply.payload) < hc.ACK_MIN_PAYLOAD):
                    self.stats.empty_acks += 1
                    self._system(t("device.empty_ack", cmd=f"{cmd:02X}", what=description))
                    if attempt + 1 >= attempts:
                        return None
                    continue
                return reply
            self.stats.timeouts += 1
            if attempt + 1 < attempts:
                self.stats.retries += 1
                self._system(t("device.timeout_retry", n=attempt + 1, total=attempts - 1, what=description))
            else:
                # Give up on this request for good: its reply will land in the inbox sooner or later; record it as owed so the next one discards it.
                # Not recorded during retries: then the next frame for the same cmd is more likely the reply to the retry itself.
                self._arm_stale(cmd)
                self._system(t("device.timeout", ms=f"{self.timeout * 1000:.0f}", what=description))
        return None

    async def _await_response(self, cmd: int) -> framing.Frame | None:
        deadline = time.monotonic() + self.timeout
        while time.monotonic() < deadline:
            await asyncio.sleep(self.tick)        # 10 ms wait granularity (the App uses Timer.periodic)
            frame = self._take_current(cmd)
            if frame is not None:
                return frame
        return self._take_current(cmd)

    def _take_current(self, cmd: int) -> framing.Frame | None:
        """Take the reply to **this request**; discard late replies first and keep looking (S2).

        Protocol frames have no sequence field; the only pairing key is the cmd byte. After the previous request timed out we gave up
        on its reply, but that reply will still land in the inbox sooner or later, carrying the previous round's data. It must never stand in for
        this request, or the UI would always show the previous temperature (data systematically one step behind).
        """
        while True:
            frame = self._take(cmd)
            if frame is None:
                return None
            if not self._consume_stale(cmd):
                return frame

    def _arm_stale(self, cmd: int) -> None:
        """Record "the reply to this request is still owed": the next frame for the same cmd is first discarded as a late reply.

        At most one owed reply per cmd (they don't stack), valid only within one reply window; frames arriving even later can no
        longer be told apart from this request at the protocol level. The cost: if that reply really was lost, this request waits one frame for nothing;
        that is far cheaper than "silently returning the previous round's data".
        """
        if cmd not in self._stale:
            self._stale[cmd] = time.monotonic() + self.timeout

    def _consume_stale(self, cmd: int) -> bool:
        """Is this frame the late reply to a request that timed out? If so, consume the owed entry and return True."""
        expiry = self._stale.pop(cmd, None)
        if expiry is None:
            return False
        if time.monotonic() >= expiry:
            return False                     # owed entry expired: that reply probably will never come
        self.stats.stale_replies += 1
        self._system(t("device.stale_dropped", cmd=f"{cmd:02X}"))
        return True

    # ---------------------------------------------------------------- commands
    async def poll_once(self) -> bool:
        return await self.request_frame(
            hc.frame_realtime(dev_id=self.dev_id, family=self.family),
            hc.CMD_REALTIME, t("cmd.realtime"), pause_poll=False, internal=True) is not None

    async def set_thermostat(self, index: int, temp_c: int) -> bool:
        what = t("device.t5_target") if index == hc.TARGET_INDEX else f"T{index + 1}"
        frame = hc.frame_set_thermostat(index, temp_c, dev_id=self.dev_id,
                                        family=self.family)
        return await self.request_frame(frame, hc.CMD_SET_THERMOSTAT,
                                        t("device.set_temp", what=what, temp=temp_c)) is not None

    async def set_preheat(self, channel: int) -> bool:
        return await self.request_frame(
            hc.frame_set_preheat(channel, dev_id=self.dev_id, family=self.family),
            hc.CMD_SET_PREHEAT, t("device.start_channel", n=channel + 1)) is not None

    async def start_heating(self, channel: int, target_c: int | None = None) -> bool:
        """Start heating: **first** 0x05 [channel], then, if a custom target is wanted, 0x03 index=4.

        Measured on the real device (phase H): 0x05 [ch] overwrites the target with that channel's preset, so a custom
        target must be sent **after** selecting the channel, or the preset overwrites it (the user's input gets swallowed).
        target_c=None means use the channel preset directly; no second frame is sent.
        Both transactions keep the 15 ms write gap + one command in flight.
        """
        if not await self.set_preheat(channel):
            return False
        if target_c is None:
            return True
        preset = self._preset_of(channel)
        if preset is not None and int(target_c) == int(preset):
            self._system(t("device.target_same", temp=target_c, n=channel + 1))
            return True
        self._system(t("device.custom_target_preset", temp=target_c, n=channel + 1, preset=preset)
                     if preset is not None else
                     t("device.custom_target", temp=target_c, n=channel + 1))
        return await self.set_thermostat(hc.TARGET_INDEX, target_c)

    def _preset_of(self, channel: int) -> int | None:
        if not self.presets or not 0 <= channel < len(self.presets):
            return None
        return int(self.presets[channel])

    async def stop_heating(self) -> bool:
        """Stop heating (default path): send 0x05 [3] to select the T4 stop channel.

        The official APP has only three channels, T1/T2/T3; T4 is a hidden fourth channel with its preset fixed at 0℃.
        Measured on the real device: select T4 -> target becomes 0℃ -> heating stops, and the device panel shows T3.
        Frame bytes AF 09 02 05 01 03 3D (matches the "start T4" example in the A1 JSON).
        The physical panel button remains the final safeguard.
        """
        self._system(t("device.stop_t4"))
        return await self.set_preheat(hc.STOP_CHANNEL)

    async def stop_heating_by_target(self) -> bool:
        """Stop heating (fallback path): set the T5 target temperature to 0℃ (0x03 index=4)."""
        self._system(t("device.stop_fallback"))
        return await self.set_thermostat(hc.TARGET_INDEX, hc.STOP_TARGET_TEMP)

    async def read_presets(self, internal: bool = False) -> list[int] | None:
        frame = await self.request_frame(
            hc.frame_get_thermostat(dev_id=self.dev_id, family=self.family),
            hc.CMD_GET_THERMOSTAT, t("device.read_presets"), internal=internal)
        values = hc.unpack_i16(frame.payload, 4) if frame is not None else None
        if values:
            self.presets = values
            self._emit_params("presets", values, silent=internal)
        return values

    async def read_reflow(self, internal: bool = False) -> list[int] | None:
        frame = await self.request_frame(
            hc.frame_get_reflow(dev_id=self.dev_id, family=self.family),
            hc.CMD_GET_REFLOW, t("cmd.get_reflow"), internal=internal)
        values = hc.unpack_u16(frame.payload, 8) if frame is not None else None
        if values:
            self.reflow = values
            self._emit_params("reflow", values, silent=internal)
        return values

    async def write_reflow(self, values) -> bool:
        return await self.request_frame(
            hc.frame_set_reflow(values, dev_id=self.dev_id, family=self.family),
            hc.CMD_SET_REFLOW, t("cmd.set_reflow")) is not None

    async def read_repair(self, internal: bool = False) -> list[int] | None:
        frame = await self.request_frame(
            hc.frame_get_repair(dev_id=self.dev_id, family=self.family),
            hc.CMD_GET_REPAIR, t("cmd.get_repair"), internal=internal)
        values = hc.unpack_u16(frame.payload, 8) if frame is not None else None
        if values:
            self.repair = values
            self._emit_params("repair", values, silent=internal)
        return values

    async def write_repair(self, values) -> bool:
        return await self.request_frame(
            hc.frame_set_repair(values, dev_id=self.dev_id, family=self.family),
            hc.CMD_SET_REPAIR, t("cmd.set_repair")) is not None

    async def read_name(self, internal: bool = False) -> str | None:
        frame = await self.request_frame(
            hc.frame_get_name(dev_id=self.dev_id, family=self.family),
            hc.CMD_GET_NAME, t("cmd.get_name"), internal=internal)
        if frame is None:
            return None
        name = hc.decode_name(frame.payload)
        self.device_name = name
        self._emit_params("name", name, silent=internal)
        return name

    async def write_name(self, name: str) -> bool:
        return await self.request_frame(
            hc.frame_set_name(name, dev_id=self.dev_id, family=self.family),
            hc.CMD_SET_NAME, t("device.write_name", name=name)) is not None

    async def send_raw(self, data: bytes) -> bool:
        """Send a raw frame: if the cmd can be recognised, wait for the reply as a transaction; otherwise just write."""
        data = bytes(data)
        if len(data) >= 6 and data[0] in (framing.REQ_HEADER, framing.RESP_HEADER):
            cmd = data[3]
            return await self.request(cmd, data[5:-1], t("device.raw_send"), raw=data) is not None
        if self._cmd_inflight:
            self.stats.busy_rejects += 1
            self._system(t("device.busy", what=t("device.raw_bytes")))
            return False
        self._cmd_inflight = True
        self._poll_paused = True
        try:
            async with self._lock:
                await self.transport.write(data)
                self.stats.tx_frames += 1
                self._emit_frame("TX", data)
            return True
        finally:
            self._poll_paused = False
            self._cmd_inflight = False

    # ---------------------------------------------------------------- polling
    async def _poller(self) -> None:
        loop = asyncio.get_running_loop()
        next_due = loop.time() + self.poll_interval
        while self._running:
            try:
                if not self._poll_paused and not self._cmd_inflight and not self._blocked:
                    if self._refresh_pending:
                        await self._refresh_params()
                    await self.poll_once()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                self._system(t("device.poll_error", err=exc))
            delay = next_due - loop.time()
            next_due += self.poll_interval
            if delay > 0:
                await self._wait_interval(delay)
            else:
                # the transaction itself took longer than one period: don't catch up, realign
                next_due = loop.time() + self.poll_interval

    async def _refresh_params(self) -> None:
        """Re-read parameters after w2 changes (App behaviour). Internal priority: if busy, try next period; at most 3 times."""
        values = await self.read_presets(internal=True)
        if values is None:
            self._refresh_attempts += 1
            if self._refresh_attempts >= 3:
                self._refresh_pending = False
                self._system(t("device.refresh_failed"))
            return
        await self.read_repair(internal=True)
        self._refresh_pending = False
        self._refresh_attempts = 0

    async def _wait_interval(self, delay: float) -> None:
        """Sleep until the next period. Sleeping in slices gets stretched to ~180ms by the Windows 15.6ms timer granularity,
        so this sleeps in one go; when the UI changes the interval, rearm_poll() wakes it up at once to reschedule."""
        self._interval_event.clear()
        try:
            await asyncio.wait_for(self._interval_event.wait(), delay)
        except asyncio.TimeoutError:
            pass

    def rearm_poll(self) -> None:
        """Call after the poll interval changes (in the IO thread): reschedule the next poll right away."""
        self._interval_event.set()

    # ---------------------------------------------------------------- receiving
    def _on_data(self, data: bytes) -> None:
        for frame in self._parser.feed(data):
            self.stats.rx_frames += 1
            self._emit_frame("RX", frame.raw)
            self._inbox.append(frame)
            if len(self._inbox) > 64:
                del self._inbox[:-64]
            if frame.cmd == hc.CMD_REALTIME:
                self._handle_status(frame)

    def _handle_status(self, frame: framing.Frame) -> None:
        status = hc.parse_realtime(frame.payload)
        if status is None:
            self.stats.bad_status += 1
            self._system(t("device.status_short", n=len(frame.payload)))
            return
        mode_changed = (self._last_mode is not None
                        and status.effective_mode != self._last_mode)
        self._last_mode = status.effective_mode
        self.status = status
        # Re-read parameters only on "mode change", and only if auto_refresh_params is explicitly enabled.
        # W2 changes every second; it must never be used as the trigger (phase L bug).
        if mode_changed and self.auto_refresh_params:
            self._refresh_pending = True
        cb = self.on_status
        if cb is not None:
            cb(status)

    def _take(self, cmd: int) -> framing.Frame | None:
        for i, frame in enumerate(self._inbox):
            if frame.cmd == cmd:
                del self._inbox[i]
                return frame
        return None

    def _drop_inbox(self, cmd: int) -> None:
        self._inbox = [f for f in self._inbox if f.cmd != cmd]

    # ---------------------------------------------------------------- callbacks / helpers
    def _on_transport_down(self, reason: str) -> None:
        self._fail_pending(reason)
        cb = self.on_disconnect
        if cb is not None:
            cb(reason)

    def _fail_pending(self, reason: str, cancel: bool = False) -> None:
        self._inbox.clear()
        self._stale.clear()
        if not cancel:
            self._system(t("device.link_broken", reason=reason))

    def _emit_frame(self, direction: str, data: bytes) -> None:
        cb = self.on_frame
        if cb is not None:
            cb(direction, bytes(data))

    def _emit_params(self, kind: str, values, silent: bool = False) -> None:
        cb = self.on_params
        if cb is not None:
            cb(kind, values, silent)

    def _system(self, text: str) -> None:
        cb = self.on_system
        if cb is not None:
            cb(text)
