"""In-process simulated HP20: the real command set + defaults measured on the real device + a minimal thermal model.

- Hp20SimCore is a purely synchronous state machine (no asyncio) and can be unit-tested on its own;
- SimTransport only moves bytes and adds a reply delay;
- It never pushes status frames on its own (the real device is poll-only); the upper layer polls every 125 ms;
- simulate_disconnect() can drop the link on purpose, to test the upper layer's automatic reconnect.
"""
from __future__ import annotations

import asyncio

import framing
import hp20_commands as hc
from i18n import t
from transport import ScanResult, Transport


class Hp20SimCore:
    """First-order thermal model. The real device's thermal behaviour is unknown; this only aims for "right shape, observable".

    Field meanings as measured: mode is only 0=standby / 2=heating mode; channel_or_stage is the channel T1..T4.
    """

    AMBIENT = 25.0
    HEAT_RATE = 0.05          # 1/s
    COOL_RATE = 0.015
    SUPPLY_POWER_W = 140      # measured payload[2] = supply power W (65 before the power supply was swapped, 140 after)
    INPUT_VOLTAGE_RAW = 278   # measured payload[3:5] = input voltage x0.1V (278 -> 27.8V; old supply 200 -> 20.0V)
    W2_RAW = hc.TIMER_OFF_SENTINEL   # "timer not enabled" sentinel (same source as the protocol constant, not rewritten)
    # Heating timeout defaults to 20 min: W2 is base-64 packed (20 x 64 = 1280), -1 per real second
    TIMER_START_PACKED = 1280

    def __init__(self, ambient: float = AMBIENT) -> None:
        self.ambient = ambient
        self.temp = ambient
        # Defaults measured on the real device (2026-10-17)
        self.presets = [66, 200, 300, 0]              # T1..T4 (T4 is the stop channel, fixed at 0℃)
        self.t5 = 0                                   # target temperature on the main screen
        self.reflow = [150, 120, 180, 90, 260, 60, 80, 300]
        self.repair = [100, 120, 80, 120, 80, 120, 260, 120]
        self.name = "HP20"
        self.mode = hc.MODE_IDLE                      # 0 standby / 2 heating mode
        self.channel = 0                              # channel T1..T4
        self.heating = False
        self.goal = 0.0
        self.output_power_w = 0                       # output power W
        self.timer = 0.0                              # time spent heating (local count)
        self.timer_left: float | None = None          # heating-timeout seconds left; None = not enabled (send the sentinel)
        self.celsius = False                          # the real device never sets bit14
        self.program: list[int] | None = None         # reflow/repair curve (the simulated device's local program)
        self.stage = 0
        self.stage_remaining = 0.0
        self.rx_frames = 0

    # ------------------------------------------------------------- physics / stepping
    def tick(self, dt: float) -> None:
        if dt <= 0:
            return
        if self.heating and self.program is not None:
            self._advance_stage(dt)
        if self.heating and self.timer_left is not None:
            self.timer_left = max(0.0, self.timer_left - dt)   # -1 base-64 unit per real second
            # In base 64, SS=60..63 are invalid seconds (the UI would show OFF). Whether the real device passes through these 4 values is unmeasured;
            # here we assume "the device never shows invalid seconds": when crossing a minute, jump straight to second 59 of the previous minute.
            units = int(self.timer_left)
            if units > 0 and (units & 0x3F) >= 60:
                self.timer_left = float((units & ~0x3F) + 59)
        if self.heating and self.goal > self.temp:
            self.temp += (self.goal - self.temp) * self.HEAT_RATE * dt
            self.timer += dt
            self.output_power_w = max(0, min(self.SUPPLY_POWER_W,
                                             round((self.goal - self.temp) * 0.5)))
        else:
            # When the target is below the current temperature (including "stop heating = target set to 0") the device delivers no power:
            # measured on the real device: power 6->0, temperature 60->59->58 falling naturally
            floor = max(self.goal, self.ambient) if self.heating else self.ambient
            self.temp += (floor - self.temp) * self.COOL_RATE * dt
            self.output_power_w = 0
            if self.heating:
                self.timer += dt

    def _advance_stage(self, dt: float) -> None:
        table = self.program or []
        self.stage_remaining -= dt
        while self.stage_remaining <= 0 and self.heating:
            self.stage += 1
            if self.stage >= 4 or self.stage * 2 + 1 >= len(table):
                self.mode, self.heating = hc.MODE_IDLE, False
                self.stage, self.stage_remaining, self.goal = 0, 0.0, 0.0
                self.program = None
                self.timer_left = None
                return
            self.stage_remaining += float(table[self.stage * 2 + 1])
            self.goal = float(table[self.stage * 2])

    # ------------------------------------------------------------- device-local actions
    def enter_program(self, table: list[int], channel: int = 0,
                      start_stage: int = 0, mode: int = hc.MODE_HEATING) -> None:
        """Simulate "the device starting a reflow/repair program locally" (the protocol has no start command, see U1)."""
        self.program = list(table)
        self.channel = channel
        self.mode = mode
        self.stage = start_stage
        self.stage_remaining = float(self.program[start_stage * 2 + 1])
        self.goal = float(self.program[start_stage * 2])
        self.heating, self.timer, self.output_power_w = True, 0.0, 0
        self.timer_left = float(self.TIMER_START_PACKED)

    def enter_reflow(self) -> None:
        # mode=1 = reflow (stages PH/SK/RF/CL), per the user manual
        self.enter_program(self.reflow, 0, 0, mode=hc.MODE_REFLOW)

    def enter_repair(self, sub: int) -> None:
        sub = max(0, min(3, sub))
        # mode=4 = repair (sub-functions Debond/Delam/LAM/Reballing), starting from the selected parameter group
        self.enter_program(self.repair, sub, sub, mode=hc.MODE_REPAIR)

    def simulate_panel_stop(self) -> None:
        """Simulate "stopping with the device's physical panel" (equivalent to target 0, but the mode returns to standby)."""
        self.mode, self.heating, self.goal = hc.MODE_IDLE, False, 0.0
        self.program, self.stage, self.stage_remaining = None, 0, 0.0

    # ------------------------------------------------------------- frame handling
    def handle(self, frame: framing.Frame, ack_payload: str = "one") -> list[bytes]:
        self.rx_frames += 1
        cmd, p = frame.cmd, frame.payload
        if cmd == hc.CMD_IDENTIFY:
            # The real device's identify reply has device header FF FF
            return [hc.response_frame(cmd, hc.IDENT_PAYLOAD, dev_id=0xFF, family=0xFF)]
        if cmd == hc.CMD_REALTIME:
            return [hc.response_frame(cmd, self.status_payload())]
        if cmd == hc.CMD_GET_THERMOSTAT:
            return [hc.response_frame(cmd, hc.pack_u16(self.presets))]
        if cmd == hc.CMD_GET_REFLOW:
            return [hc.response_frame(cmd, hc.pack_u16(self.reflow))]
        if cmd == hc.CMD_GET_REPAIR:
            return [hc.response_frame(cmd, hc.pack_u16(self.repair))]
        if cmd == hc.CMD_GET_NAME:
            return [hc.response_frame(cmd, self.name.encode("ascii", "replace") + b"\x00")]
        if cmd == hc.CMD_SET_THERMOSTAT:
            parsed = hc.parse_set_thermostat(p)      # same layout as frame_set_thermostat
            if parsed is None:
                return []
            index, value = parsed
            if index < 4:
                self.presets[index] = int(value)
            elif index == hc.TARGET_INDEX:
                self.t5 = int(value)
                if self.heating:
                    # Measured: changing T5 changes the active target at once (setting 0 equals stopping; power drops to zero immediately)
                    self.goal = float(value)
            return [self._ack(frame, ack_payload)]
        if cmd == hc.CMD_SET_PREHEAT and len(p) >= 1:
            channel = min(3, p[0])
            if channel == hc.STOP_CHANNEL:
                # Measured: selecting T4 (the hidden fourth channel, preset fixed at 0℃) -> target becomes 0 -> heating stops;
                # the channel field in the status = 3 (T4); the device's physical panel shows T3
                self.channel = hc.STOP_CHANNEL
                self.mode = hc.MODE_HEATING     # measured: mode stays 2 throughout (does not return to 0 after stopping)
                self.t5 = 0
                self.goal = 0.0
                self.heating = False
                self.timer = 0.0
                self.timer_left = None          # after stopping, back to the "timer not enabled" sentinel
                self.output_power_w = 0
                self.program, self.stage, self.stage_remaining = None, 0, 0.0
                return [self._ack(frame, ack_payload)]
            self.channel = channel
            self.mode = hc.MODE_HEATING
            # Measured: 0x05 [ch] overwrites the target with that channel's preset (a custom target must be sent after it)
            self.t5 = int(self.presets[channel]) if channel < len(self.presets) else 0
            self.goal = float(self.t5)
            self.heating, self.timer, self.output_power_w = True, 0.0, 0
            self.timer_left = float(self.TIMER_START_PACKED)
            self.program, self.stage, self.stage_remaining = None, 0, 0.0
            return [self._ack(frame, ack_payload)]
        if cmd == hc.CMD_SET_REFLOW:
            values = hc.unpack_u16(p, 8)             # reuse the protocol layer's unpacking, no separate struct code
            if values is None:
                return []
            self.reflow = values
            return [self._ack(frame, ack_payload)]
        if cmd == hc.CMD_SET_REPAIR:
            values = hc.unpack_u16(p, 8)
            if values is None:
                return []
            self.repair = values
            return [self._ack(frame, ack_payload)]
        if cmd == hc.CMD_SET_NAME and len(p) >= 1:
            self.name = hc.decode_name(p)
            return [self._ack(frame, ack_payload)]
        return []       # unknown commands get no reply, so the upper layer's timeout path really runs

    def _ack(self, frame: framing.Frame, ack_payload: str) -> bytes:
        if ack_payload == "empty":
            payload = b""
        elif ack_payload == "echo":
            payload = frame.payload
        else:                                    # "one": measured on the real device, it is exactly 1 byte 0x00
            payload = b"\x00"
        return hc.response_frame(frame.cmd, payload)

    def status_payload(self) -> bytes:
        target = int(round(self.goal)) if self.heating else int(self.t5)
        # with mode=1/4 this field is the stage/sub-function; otherwise it is the channel
        slot = self.stage if self.mode in (hc.MODE_REFLOW, hc.MODE_REPAIR) else self.channel
        return hc.build_realtime_payload(
            current_temp=int(round(self.temp)),
            supply_power_w=self.SUPPLY_POWER_W,
            output_power_w=self.output_power_w,
            target_temp=target,
            channel_or_stage=slot,
            mode=self.mode,
            w2=int(self.timer_left) if self.timer_left is not None else self.W2_RAW,
            celsius=self.celsius,
            input_voltage_raw=self.INPUT_VOLTAGE_RAW,
            output_state_raw=0x02 if self.heating else 0x00,
        )


class SimTransport(Transport):
    """Simulated transport: replies to requests with a fixed reply delay; can drop the link on purpose to test reconnecting."""

    ADDRESS = "SIM-00-00-00-00-00-01"

    def __init__(self, core: Hp20SimCore | None = None, latency: float = 0.01,
                 tick_dt: float = 0.02, ack_payload: str = "one",
                 name: str | None = None) -> None:
        super().__init__()
        self.core = core or Hp20SimCore()
        self.latency = latency
        self.tick_dt = tick_dt
        self.ack_payload = ack_payload
        self.name = name if name is not None else t("sim.name")
        self.connect_count = 0
        self._connected = False
        self._task: asyncio.Task | None = None
        self._parser = framing.FrameParser(header=framing.REQ_HEADER)
        self.last_tx = b""

    # ---------------------------------------------------------------- interface
    def describe(self) -> str:
        return t("sim.describe")

    @property
    def is_connected(self) -> bool:
        return self._connected

    @property
    def char_summary(self) -> list[str]:
        return [t("sim.chars")]

    async def scan(self, timeout: float = 1.0) -> list[ScanResult]:
        await asyncio.sleep(min(timeout, 0.05))
        return [ScanResult(self.ADDRESS, self.name, -40, "sim", t("sim.scan_detail"))]

    async def find_by_address(self, address: str, timeout: float = 10.0):
        await asyncio.sleep(min(timeout, 0.01))
        if (address or "").lower() != self.ADDRESS.lower():
            return None
        return ScanResult(self.ADDRESS, self.name, -40, "sim", t("sim.found_by_address"))

    async def connect_direct(self, address: str, timeout: float = 5.0) -> None:
        # Simulate "this device doesn't exist": connecting directly to a missing address must fail, so the upper layer runs all three stages
        if (address or "").lower() != self.ADDRESS.lower():
            raise RuntimeError(t("sim.direct_failed", address=address))
        await self.connect(ScanResult(address, t("sim.direct_name"), None, "sim"), timeout)

    async def connect(self, target=None, timeout: float = 5.0) -> None:
        await asyncio.sleep(self.latency)
        self.connect_count += 1
        self._connected = True
        self._parser.reset()
        loop = asyncio.get_running_loop()
        self._task = loop.create_task(self._ticker())
        self._emit_system(t("sim.connected", name=self.name, n=self.connect_count))

    async def disconnect(self) -> None:
        self._connected = False
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass

    async def write(self, data: bytes) -> None:
        if not self._connected:
            raise RuntimeError(t("sim.not_connected"))
        self.last_tx = bytes(data)
        for frame in self._parser.feed(data):
            replies = self.core.handle(frame, self.ack_payload)
            if replies:
                await asyncio.sleep(self.latency)
                for reply in replies:
                    self._deliver(reply)

    # ---------------------------------------------------------------- link-drop simulation
    def simulate_disconnect(self, reason: str | None = None) -> None:
        """Drop the link suddenly like the real device does: stop the clock and pass on_disconnect up to the upper layer."""
        if reason is None:
            reason = t("sim.disconnect_reason")
        self._connected = False
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
        cb = self.on_disconnect
        if cb is not None:
            cb(reason)

    # ---------------------------------------------------------------- internals
    async def _ticker(self) -> None:
        while True:
            await asyncio.sleep(self.tick_dt)
            self.core.tick(self.tick_dt)

    def _deliver(self, data: bytes) -> None:
        cb = self.on_data
        if cb is not None:
            cb(bytes(data))

    def _emit_system(self, text: str) -> None:
        cb = getattr(self, "on_system", None)
        if cb is not None:
            cb(text)
