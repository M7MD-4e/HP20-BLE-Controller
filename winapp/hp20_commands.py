"""HP20 command table and status decoding: the app's single source of protocol constants.

Sources: protocol/hp20_commands.json + docs/hp20_protocol.md (A1 reverse engineering)
     + calibration against the real device (2026-10-17, HP20 AA:BB:CC:DD:EE:FF)
When they conflict, **the measurements win**; documented values are kept in constants/comments for reference.

Measured facts (where they differ from the docs):
  - Frame: <header> <dev_id> <family> <cmd> <length> <payload> <LRC>, request side 09 02;
    the identify reply's header is FF FF (DF FF FF 00 02 09 02 16); the model is read only from the first two payload bytes.
  - Write-command replies carry a 1-byte payload.
  - Live status payload[0:2] is the **real current temperature**; [3:5] is the **input voltage x0.1 V** (200=20.0V, 278=27.8V);
    [2] is the **supply power in W** (65 -> 140 when the power supply was swapped); [6] is the **current output power in W**.
  - mode: (W1>>12)&7 measured 0=standby, 2=heating mode (power may be 0); the docs' "0/1=heating, 2=reflow" is wrong.
  - The official APP has only three channels, T1/T2/T3; **T4 is a hidden fourth channel with its preset fixed at 0℃; selecting it stops heating**.

User-visible labels come from i18n.t(); nothing here that is sent to the device is translated.
"""
from __future__ import annotations

import struct
from dataclasses import dataclass
from typing import Iterable, Sequence

from framing import RESP_HEADER, build_frame
from i18n import t
from proto_const import Proto

# ------------------------------------------------------------------ device header
# All derived from proto_const.Proto: no literals here (change one place, it applies everywhere)
DEV_ID = Proto.DEV_ID
FAMILY = Proto.FAMILY
DEV_HEADER = Proto.DEV_HEADER

DEV_TYPES: dict[int, str] = {
    0x0207: "HP15",
    DEV_HEADER: "HP20",          # keyed by the derived constant; the model header literal appears nowhere else
    0x0305: "DM40",
    0x0306: "ND1",
    0x0307: "EL15",
}

# ------------------------------------------------------------------ command bytes
CMD_IDENTIFY = 0x00        # handshake / read model  -> payload[0:2] = 09 02
CMD_SET_THERMOSTAT = 0x03  # [index, i16le]  index 0..3=T1..T4, 4=T5 (target temperature)
CMD_GET_THERMOSTAT = 0x04  # -> 4 x i16le
CMD_SET_PREHEAT = 0x05     # [channel 0..3]  start / select preheat channel
CMD_SET_REFLOW = 0x06      # 8 x u16le
CMD_GET_REFLOW = 0x07      # -> 8 x u16le
CMD_SET_NAME = 0x08        # 20 bytes ASCII, zero-padded
CMD_GET_NAME = 0x09        # -> ASCII with 0x00 removed
CMD_REALTIME = 0x0A        # -> live status, payload >= 11 bytes
CMD_SET_REPAIR = 0x0B      # 8 x u16le
CMD_GET_REPAIR = 0x0C      # -> 8 x u16le

# Command byte -> i18n key of its display name (use command_name() to get the text)
COMMAND_NAMES: dict[int, str] = {
    CMD_IDENTIFY: "cmd.identify",
    CMD_SET_THERMOSTAT: "cmd.set_thermostat",
    CMD_GET_THERMOSTAT: "cmd.get_thermostat",
    CMD_SET_PREHEAT: "cmd.set_preheat",
    CMD_SET_REFLOW: "cmd.set_reflow",
    CMD_GET_REFLOW: "cmd.get_reflow",
    CMD_SET_NAME: "cmd.set_name",
    CMD_GET_NAME: "cmd.get_name",
    CMD_REALTIME: "cmd.realtime",
    CMD_SET_REPAIR: "cmd.set_repair",
    CMD_GET_REPAIR: "cmd.get_repair",
}


def command_name(cmd: int, default: str | None = None) -> str | None:
    """Display name of a command byte in the current language (default if unknown)."""
    key = COMMAND_NAMES.get(cmd)
    return t(key) if key else default

# ---------------------------------------------------------------- heating timer (W2)
# Real-device timing: the W2 sequence 1268 -> 1229 has 40 change points over 39.23 s, i.e. -1 **unit** per real second.
# The unit is **not a second**: W2 is MM:SS packed in base 64 (64 units per minute), matching the official APP's heartTimeStr.
#   set 25 min -> W2=1600 = 25 x 64 -> 25:00
#   set 20 min -> W2=1280 = 20 x 64 -> 20:00
# ⚠ Converting it as "1 unit = 1 second" total seconds (1229 -> 20:29) was **wrong**: 1229 is actually 19:13.
# The same W2 field has a label that changes with the mode (observed by the user against the official APP):
#   1 reflow / 2 heating / 4 repair -> "heating time"   (i18n key status.timer_heat)
#   0 standby / 3 settings / 8 home -> "sleep countdown" (i18n key status.timer_sleep)

# W2 is **MM:SS packed in base 64** (64 units per minute, -1 per real second),
# not base 60 and not total seconds. This is what the official APP's heartTimeStr does, and what we measured.
# Decisive anchors (value the user set vs the raw W2 we read):
#   set 25 min -> W2=1600 = 25 x 64 -> MM=1600>>6=25, SS=1600&0x3F=0 -> "25:00"
#   set 20 min -> W2=1280 = 20 x 64 -> MM=20,      SS=0          -> "20:00"
# Both settings are exactly "minutes x 64"; that cannot be a coincidence.
TIMER_OFF_SENTINEL = Proto.TIMER_OFF_SENTINEL   # 10687: low bits SS=63 >= 60, i.e. treated as OFF


def format_timer(w2: int) -> str:
    """W2 -> 'MM:SS' (base-64 packed); SS >= 60 means the timer is off -> 'OFF'."""
    mm = (w2 >> 6) & 0x7F
    ss = w2 & 0x3F
    if ss >= 60:
        return "OFF"
    return f"{mm:02d}:{ss:02d}"


# Identification rule: first two payload bytes == 09 02 (the frame header cannot be trusted; measured FF FF)
IDENT_PAYLOAD = Proto.IDENT_PAYLOAD
ACK_MIN_PAYLOAD = Proto.ACK_MIN_PAYLOAD

# ------------------------------------------------------------------ timing
PROTOCOL_TIMEOUT_S = Proto.PROTOCOL_TIMEOUT_S   # documented value (disassembly 0x3E8), for reference only
RESPONSE_TIMEOUT_S = Proto.RESPONSE_TIMEOUT_S   # runtime default: the real device can take 0.7-1.5 s
POLL_INTERVAL_S = Proto.POLL_INTERVAL_S
TIMEOUT_TICK_S = Proto.TIMEOUT_TICK_S
WRITE_GAP_S = Proto.WRITE_GAP_S
POST_CONNECT_DELAY_S = Proto.POST_CONNECT_DELAY_S
RECONNECT_BACKOFF_S = Proto.RECONNECT_BACKOFF_S
RECONNECT_MAX_ATTEMPTS = Proto.RECONNECT_MAX_ATTEMPTS
NAME_LEN = Proto.NAME_LEN

# ------------------------------------------------------------------ input ranges (user manual)
# Temperature control 40-350℃; every reflow/repair field follows the manual's range exactly. They are defined only
# in this table; both the UI labels and the write-command validation derive from it, so we never get
# "the hint says 120-180 but the code accepts 0-250".
#
# The keys are internal ids (never sent to the device); field_label() gives the display name.
PRESET_NAMES = ("T1", "T2", "T3", "T4")
TARGET_INDEX = 4           # T5 = the "target temperature" on the main screen
TEMP_MIN_C = 40
TEMP_MAX_C = 350

FIELD_LIMITS: dict[str, tuple[float, float, str]] = {
    # reflow soldering
    "preheat_temp": (120, 180, "℃"),
    "soak_temp": (150, 220, "℃"),
    "reflow_temp": (230, 300, "℃"),
    "cool_temp": (50, 80, "℃"),
    "preheat_time": (60, 300, "s"),
    "soak_time": (30, 300, "s"),
    "reflow_time": (30, 300, "s"),
    "cool_time": (300, 480, "s"),
    # repair
    "debond_temp": (60, 150, "℃"),
    "delam_temp": (60, 260, "℃"),
    "lam_temp": (60, 260, "℃"),
    "reball_temp": (40, 300, "℃"),
    "debond_time": (10, 300, "s"),
    "delam_time": (10, 300, "s"),
    "lam_time": (10, 300, "s"),
    "reball_time": (10, 300, "s"),
}

# One-to-one with the 8 fields of the 0x06 / 0x0B payload (per stage: temperature first, then time)
REFLOW_FIELDS = ("preheat_temp", "preheat_time", "soak_temp", "soak_time",
                 "reflow_temp", "reflow_time", "cool_temp", "cool_time")
REPAIR_FIELDS = ("debond_temp", "debond_time", "delam_temp", "delam_time",
                 "lam_temp", "lam_time", "reball_temp", "reball_time")

# Repair groups (U4 closed: the user found the 4 group names on the device panel)
REPAIR_GROUP_KEYS = ("group.debond", "group.delam", "group.lam", "group.reball")


def field_label(name: str) -> str:
    """Display name of a field id, e.g. 'preheat_temp' -> 'Preheat temp'."""
    return t(f"field.{name}")


def field_unit(name: str) -> str:
    return FIELD_LIMITS[name][2]


def repair_groups() -> tuple[str, ...]:
    """Display names of the 4 repair groups in the current language."""
    return tuple(t(key) for key in REPAIR_GROUP_KEYS)


def reflow_labels() -> tuple[tuple[str, str], ...]:
    """(label, unit) for each of the 8 reflow fields."""
    return tuple((field_label(name), field_unit(name)) for name in REFLOW_FIELDS)


def repair_labels() -> tuple[tuple[str, str], ...]:
    """(label, unit) for each of the 8 repair fields, e.g. ('Debond temp', '℃')."""
    out = []
    for i, name in enumerate(REPAIR_FIELDS):
        group = repair_groups()[i // 2]
        key = "label.group_temp" if i % 2 == 0 else "label.group_time"
        out.append((t(key, group=group), field_unit(name)))
    return tuple(out)


# Factory defaults from the manual (used by "Reset to defaults"; single source)
REFLOW_DEFAULTS = (150, 120, 180, 90, 260, 60, 80, 300)
REPAIR_DEFAULTS = (100, 120, 80, 120, 80, 120, 260, 120)


def field_range_text(name: str) -> str:
    """For UI labels: 'Preheat temp 120–180℃'."""
    lo, hi, unit = FIELD_LIMITS[name]
    return f"{field_label(name)} {lo:g}–{hi:g}{unit}"


def validate_fields(values: Sequence[int], fields: Sequence[str]) -> tuple[bool, str]:
    """Validate a set of field values against FIELD_LIMITS; returns (valid, reason for the user).

    **All** fields of a command must be valid before it is sent (8 values each for reflow/repair).
    """
    if len(values) != len(fields):
        return False, t("validate.field_count", need=len(fields), got=len(values))
    for value, name in zip(values, fields):
        lo, hi, unit = FIELD_LIMITS[name]
        if not (lo <= value <= hi):
            return False, t("validate.field_range", name=field_label(name), lo=f"{lo:g}",
                            hi=f"{hi:g}", unit=unit, value=value)
    return True, ""

# ------------------------------------------------------------------ encoding helpers
def pack_u16(values: Iterable[int]) -> bytes:
    out = bytearray()
    for v in values:
        v = int(v)
        if not -0x8000 <= v <= 0xFFFF:
            raise ValueError(f"value out of 16-bit range: {v}")
        out += (v & 0xFFFF).to_bytes(2, "little")
    return bytes(out)


def pack_i16(value: int) -> bytes:
    return struct.pack("<h", int(value))


def unpack_u16(payload: bytes, count: int) -> list[int] | None:
    if len(payload) < count * 2:
        return None
    return list(struct.unpack_from(f"<{count}H", payload, 0))


def unpack_i16(payload: bytes, count: int) -> list[int] | None:
    if len(payload) < count * 2:
        return None
    return list(struct.unpack_from(f"<{count}h", payload, 0))


def _i16(payload: bytes, offset: int) -> int:
    value = payload[offset] | (payload[offset + 1] << 8)
    return value - 0x10000 if value & 0x8000 else value


# ------------------------------------------------------------------ request frames
def frame_identify(dev_id: int = DEV_ID, family: int = FAMILY) -> bytes:
    return build_frame(CMD_IDENTIFY, b"", dev_id=dev_id, family=family)


def frame_set_thermostat(index: int, temp_c: int,
                         dev_id: int = DEV_ID, family: int = FAMILY) -> bytes:
    if not 0 <= int(index) <= TARGET_INDEX:
        raise ValueError(f"index must be in 0..{TARGET_INDEX}: {index}")
    return build_frame(CMD_SET_THERMOSTAT, bytes((int(index),)) + pack_i16(temp_c),
                       dev_id=dev_id, family=family)


def parse_set_thermostat(payload: bytes) -> tuple[int, int] | None:
    """Parse the payload of the 0x03 write command = [index] + i16le (same layout as frame_set_thermostat).

    This layout once had 3 implementations (dead code in hp20_commands / hand-built in hp20_device / hand-parsed
    in sim_device). Now encoding only uses frame_set_thermostat, decoding only uses this, and the simulator uses it too.
    """
    if len(payload) < 3:
        return None
    value = unpack_i16(bytes(payload[1:3]), 1)
    if not value:
        return None
    return int(payload[0]), int(value[0])


def frame_get_thermostat(dev_id: int = DEV_ID, family: int = FAMILY) -> bytes:
    return build_frame(CMD_GET_THERMOSTAT, b"", dev_id=dev_id, family=family)


def frame_set_preheat(channel: int, dev_id: int = DEV_ID, family: int = FAMILY) -> bytes:
    if not 0 <= int(channel) <= 3:
        raise ValueError(f"channel must be in 0..3: {channel}")
    return build_frame(CMD_SET_PREHEAT, bytes((int(channel),)),
                       dev_id=dev_id, family=family)


def frame_set_reflow(values: Sequence[int],
                     dev_id: int = DEV_ID, family: int = FAMILY) -> bytes:
    return build_frame(CMD_SET_REFLOW, _check8(values, "reflow curve"),
                       dev_id=dev_id, family=family)


def frame_get_reflow(dev_id: int = DEV_ID, family: int = FAMILY) -> bytes:
    return build_frame(CMD_GET_REFLOW, b"", dev_id=dev_id, family=family)


# Two measured ways to stop heating:
#   Default: 0x05 [3] selects T4. T4 is the official APP's hidden fourth channel with its preset fixed at 0℃; selecting it
#         -> target becomes 0℃ -> heating stops, and the device panel shows T3. Frame bytes AF 09 02 05 01 03 3D (matches
#         the "start T4" example in the A1 JSON).
#   Fallback: 0x03 index=4 sets the T5 target to 0℃ -> power drops to zero at once and the temperature falls (AF 09 02 03 03 04 00 00 3C).
STOP_CHANNEL = 3
STOP_TARGET_TEMP = 0


def frame_stop_by_channel(dev_id: int = DEV_ID, family: int = FAMILY) -> bytes:
    """Stop heating (default path) = send 0x05 [3] to select the T4 stop channel."""
    return frame_set_preheat(STOP_CHANNEL, dev_id=dev_id, family=family)


def frame_stop_by_target(dev_id: int = DEV_ID, family: int = FAMILY) -> bytes:
    """Stop heating (fallback path) = set the T5 target temperature to 0℃."""
    return frame_set_thermostat(TARGET_INDEX, STOP_TARGET_TEMP,
                               dev_id=dev_id, family=family)


def build_name_payload(name: str) -> bytes:
    raw = name.encode("ascii", "replace")[:NAME_LEN]
    return raw + b"\x00" * (NAME_LEN - len(raw))


def frame_set_name(name: str, dev_id: int = DEV_ID, family: int = FAMILY) -> bytes:
    return build_frame(CMD_SET_NAME, build_name_payload(name),
                       dev_id=dev_id, family=family)


def frame_get_name(dev_id: int = DEV_ID, family: int = FAMILY) -> bytes:
    return build_frame(CMD_GET_NAME, b"", dev_id=dev_id, family=family)


def frame_realtime(dev_id: int = DEV_ID, family: int = FAMILY) -> bytes:
    return build_frame(CMD_REALTIME, b"", dev_id=dev_id, family=family)


def frame_set_repair(values: Sequence[int],
                     dev_id: int = DEV_ID, family: int = FAMILY) -> bytes:
    return build_frame(CMD_SET_REPAIR, _check8(values, "repair parameters"),
                       dev_id=dev_id, family=family)


def frame_get_repair(dev_id: int = DEV_ID, family: int = FAMILY) -> bytes:
    return build_frame(CMD_GET_REPAIR, b"", dev_id=dev_id, family=family)


def _check8(values: Sequence[int], what: str) -> bytes:
    if len(values) != 8:
        raise ValueError(f"{what} must be 8 u16 values, got {len(values)}")
    return pack_u16(values)


def decode_name(payload: bytes) -> str:
    return bytes(b for b in payload if b != 0x00).decode("ascii", "replace").strip()


def identify_matches(payload: bytes) -> bool:
    return len(payload) >= 2 and payload[:2] == IDENT_PAYLOAD


# ------------------------------------------------------------------ live status
MODE_IDLE = 0
MODE_REFLOW = 1
MODE_HEATING = 2
MODE_SETTING = 3
MODE_REPAIR = 4
MODE_MAIN = 8

# Follows the user manual: 1=reflow, 2=heating.
# ⚠ The official APP's stateStr has the string tables for 1/2 swapped (cf==1 returns T1..T4, cf==2 returns PH/SK/RF/CL).
#   We follow the manual here; do not copy the APP.
# Mode -> i18n key of its display name (use mode_name() to get the text)
MODE_NAMES = {
    MODE_IDLE: "mode.idle",
    MODE_REFLOW: "mode.reflow",
    MODE_HEATING: "mode.heating",
    MODE_SETTING: "mode.setting",
    MODE_REPAIR: "mode.repair",
    MODE_MAIN: "mode.main",
}


def mode_name(mode: int) -> str:
    """Display name of a mode in the current language; 'Unknown (n)' for anything else."""
    key = MODE_NAMES.get(mode)
    return t(key) if key else t("mode.unknown", mode=mode)


# The meaning of the channel/stage field (W1>>10)&3 depends on the mode
_SLOT_KEYS = {
    MODE_REFLOW: ("slot.ph", "slot.sk", "slot.rf", "slot.cl"),
    MODE_REPAIR: REPAIR_GROUP_KEYS,
}


def slot_names(mode: int) -> tuple[str, ...] | None:
    """Names of the channel/stage values for a mode (None if the field has no names in that mode)."""
    if mode == MODE_HEATING:
        return PRESET_NAMES
    keys = _SLOT_KEYS.get(mode)
    return tuple(t(key) for key in keys) if keys else None

# ------------------------------------------------------------------ "not heating" rule
# Measured: in the standby/settings screens the device still reports payload[5] as 0x02, and the power field may hold
# a stale value, so **[5] alone is not enough**; mode is the truth about "current screen / working mode". [5]==0x00 is always "not heating".
NON_HEATING_MODES = (MODE_IDLE, MODE_SETTING, MODE_MAIN)


def is_heating(status: "RealtimeStatus | None") -> bool:
    """Whether the device is heating right now (the single rule shared by main screen / CSV / chart)."""
    if status is None:
        return False
    return (status.effective_mode not in NON_HEATING_MODES
            and status.output_state_raw != 0x00)


def effective_power(status: "RealtimeStatus | None") -> int:
    """Output power for display/recording: always 0 when not heating (stale values from the device are ignored)."""
    if not is_heating(status):
        return 0
    return int(status.output_power_w)


@dataclass(frozen=True)
class RealtimeStatus:
    current_temp: int        # payload[0:2] i16, measured real temperature ℃
    supply_power_w: int      # payload[2], **supply power W** (measured 65 / 140, depends on the power supply)
    input_voltage_raw: int   # payload[3:5] i16, **input voltage x0.1V** (200=20.0V / 278=27.8V)
    output_state_raw: int    # payload[5], **output state**: 0x00 standby / 0x02 heating mode running
                             # (measured 0x02 also while holding temperature at 0 W, so it means "mode running", not "delivering power")
    output_power_w: int      # payload[6], **current output power W**
    target_temp: int         # W1 & 0x3FF
    channel_or_stage: int    # (W1>>10) & 3, channel T1..T4
    mode: int                # (W1>>12) & 7, measured 0=standby / 2=heating mode
    w2_low6: int             # W2 low 6 bits: the official APP's split, **disproved by measurement**, kept for comparison/diagnostics only
    w2_next7: int            # W2 next 7 bits: same as above
    bit12: int
    # Note: the status frame has **no fan information at all**. W2 bit13 was once taken as "fan running"; disproved:
    # the only samples with bit13=1 were all W2=0x29BF (the "heating timeout not enabled" sentinel), whose bit 13 is 1.
    celsius_bit: bool
    w1: int
    w2: int
    mode4: int = 0           # 4-bit diagnostic view (the documented &7 cannot hold 8)

    @property
    def effective_mode(self) -> int:
        """mode is (W1>>12)&7, which cannot hold 8; if the 4-bit view gives 8 (home), use that."""
        if self.mode4 != self.mode and self.mode4 in MODE_NAMES:
            return self.mode4
        return self.mode

    @property
    def mode_name(self) -> str:
        return mode_name(self.effective_mode)

    @property
    def slot_name(self) -> str:
        return f"T{self.channel_or_stage + 1}"

    @property
    def slot_text(self) -> str:
        """Text for the channel/stage field, interpreted according to the current mode.

        mode=2 heating -> T1..T4 (T4 is the hidden stop channel); mode=1 reflow -> PH/SK/RF/CL;
        mode=4 repair -> Debond/Delam/LAM/Reballing (confirmed by the user on the real device);
        mode=0/3/8 and others -> show the raw field value.
        """
        mode = self.effective_mode
        names = slot_names(mode)
        if not names:
            return t("status.field_value", value=self.channel_or_stage)
        if mode == MODE_HEATING and self.channel_or_stage == STOP_CHANNEL:
            return t("status.t4_stop")
        if self.channel_or_stage >= len(names):
            return t("status.field_value", value=self.channel_or_stage)
        return names[self.channel_or_stage]

    @property
    def unit(self) -> str:
        # The real device never sets w2 bit14; following the docs' "1=℃" would always show ℉ -> fixed ℃, bit14 is diagnostic only
        return "℃"

    @property
    def w2_text(self) -> str:
        """Raw W2 value (diagnostics); the human-readable timer is timer_text."""
        return f"W2=0x{self.w2:04X}"

    @property
    def timer_packed(self) -> int:
        """Raw W2 value, **base-64 packed** MM:SS, not seconds."""
        return self.w2

    @property
    def timer_label(self) -> str:
        """The W2 label follows the mode (the conversion formula stays the same)."""
        mode = self.effective_mode
        if mode in (MODE_REFLOW, MODE_HEATING, MODE_REPAIR):
            return t("status.timer_heat")
        if mode in (MODE_IDLE, MODE_SETTING, MODE_MAIN):
            return t("status.timer_sleep")
        return t("status.timer")

    @property
    def timer_text(self) -> str:
        """Heating timer (device's remaining time) -> MM:SS / OFF.

        **Base-64 packed**: MM=(W2>>6)&0x7F, SS=W2&0x3F, SS>=60 -> OFF.
        Set to 25 min, W2=1600 (=25x64) -> "25:00"; 20 min, W2=1280 -> "20:00".
        This timer is the device's local "heating timeout / sleep" setting; the protocol has no command to read or write
        it, so it is not guaranteed to match the panel exactly.
        """
        return format_timer(self.w2)

    @property
    def is_heating(self) -> bool:
        """Whether heating (see the rule in the module-level is_heating)."""
        return is_heating(self)

    @property
    def effective_power_w(self) -> int:
        """Output power for display/recording (not heating -> 0)."""
        return effective_power(self)

    @property
    def output_state_text(self) -> str:
        """Output state text, normalised by the "not heating" rule.

        The raw meaning of payload[5] is unchanged (the diagnostics page still shows the raw 0x02); the main screen shows
        "Standby" for standby/settings/home, so the user never sees "Heating active" when nothing is heating.
        """
        if not self.is_heating:
            return t("state.standby")
        mode = self.effective_mode
        if mode == MODE_REFLOW:
            return t("state.reflow_running")
        if mode == MODE_REPAIR:
            return t("state.repair_running")
        return t("state.heating_running")

    @property
    def input_voltage_v(self) -> float:
        return self.input_voltage_raw / 10.0

    @property
    def voltage_text(self) -> str:
        return f"{self.input_voltage_v:.1f}V"

    @property
    def supply_text(self) -> str:
        return f"{self.supply_power_w}W"

    @property
    def power_percent(self) -> float:
        """Output power as a percentage of supply power (not heating -> 0; same basis as effective_power)."""
        if self.supply_power_w <= 0:
            return 0.0
        return self.effective_power_w * 100 / self.supply_power_w

    @property
    def power_percent_text(self) -> str:
        return f"{self.power_percent:.1f}%"

    @property
    def power_text(self) -> str:
        return t("status.power_text", watts=self.effective_power_w, pct=self.power_percent_text)

    def summary(self) -> str:
        return t("status.summary", temp=self.current_temp, target=self.target_temp, unit=self.unit,
                 mode=self.mode_name, slot=self.slot_text, power=self.power_text,
                 supply=self.supply_text, voltage=self.voltage_text,
                 timer_label=self.timer_label, timer=self.timer_text, w2=self.w2_text)


def parse_realtime(payload: bytes) -> RealtimeStatus | None:
    """Decode the reply to cmd 0x0A; returns None if the payload is shorter than 11 bytes."""
    if len(payload) < 11:
        return None
    w1 = payload[7] | (payload[8] << 8)
    w2 = payload[9] | (payload[10] << 8)
    return RealtimeStatus(
        current_temp=_i16(payload, 0),
        supply_power_w=payload[2],
        input_voltage_raw=_i16(payload, 3),
        output_state_raw=payload[5],
        output_power_w=payload[6],
        target_temp=w1 & 0x3FF,
        channel_or_stage=(w1 >> 10) & 0x03,
        mode=(w1 >> 12) & 0x07,
        mode4=(w1 >> 12) & 0x0F,
        w2_low6=w2 & 0x3F,
        w2_next7=(w2 >> 6) & 0x7F,
        bit12=1 if w2 & 0x1000 else 0,
        celsius_bit=bool(w2 & 0x4000),
        w1=w1,
        w2=w2,
    )


def bar_power_percent(status: "RealtimeStatus | None") -> float:
    """Percentage for the progress bar: **recomputed every frame** as [6]/[2]; standby / no data is always 0%.

    In standby the real device still reports a static 1-2 W (see standby frame A in docs/hp20_extra_findings.md);
    computing the ratio directly leaves the bar stuck at 1-3%. User feedback: "in standby the output power bar
    is stuck; it should show 0%". The CSV power_pct column still uses power_percent, its meaning unchanged.
    """
    if status is None or status.mode == MODE_IDLE:
        return 0.0
    return status.power_percent


def build_realtime_payload(current_temp: int, supply_power_w: int, output_power_w: int,
                           target_temp: int, channel_or_stage: int, mode: int,
                           w2_low6: int = 0, w2_next7: int = 0,
                           celsius: bool = False,
                           input_voltage_raw: int = 200, output_state_raw: int = 0x02,
                           w2: int | None = None) -> bytes:
    """For the simulator/tests: build the 11-byte status payload from the measured bit fields.

    The meaning of w2 is not settled, so you can pass the whole word (w2=...) or the two raw bit groups to combine.
    """
    w1 = (target_temp & 0x3FF) | ((channel_or_stage & 3) << 10) | ((mode & 0xF) << 12)
    if w2 is None:
        w2 = ((w2_low6 & 0x3F) | ((w2_next7 & 0x7F) << 6)
              | (0x4000 if celsius else 0))
    payload = bytearray()
    payload += (int(current_temp) & 0xFFFF).to_bytes(2, "little")
    payload.append(supply_power_w & 0xFF)
    payload += (int(input_voltage_raw) & 0xFFFF).to_bytes(2, "little")
    payload.append(output_state_raw & 0xFF)
    payload.append(output_power_w & 0xFF)
    payload += w1.to_bytes(2, "little")
    payload += w2.to_bytes(2, "little")
    return bytes(payload)


def response_frame(cmd: int, payload: bytes = b"", dev_id: int = DEV_ID,
                   family: int = FAMILY) -> bytes:
    return build_frame(cmd, payload, dev_id=dev_id, family=family, header=RESP_HEADER)