"""Frame diagnostics: split a raw frame into a "byte strip + per-field table" (plain text, no Tk dependency).

The diagnostics panel uses it to show the **latest frame** (one block each for sent/received): first the raw byte
strip, then, per command, each field's offset/length/name/type/raw bytes/decoded value.

Design trade-off: Tk's Text widget cannot merge cells, so the output has two blocks:
  ① byte strip: index row + byte row, monospaced columns, 32 bytes per row (the longest real HP20 frame is 26 bytes, always one row);
  ② field table: one field per row, so multi-byte fields fit naturally (a 2-byte temperature or a 20-byte name never gets squeezed).
Unknown commands get only the byte strip plus one line of explanation; the payload is **never force-decoded**.
All labels come from i18n.t().
"""
from __future__ import annotations

import unicodedata
from dataclasses import dataclass

import framing
import hp20_commands as hc
from i18n import t

BYTES_PER_LINE = 32          # fixed at 32, not computed from the window width (copied text must compare character by character)
RAW_DISPLAY_MAX = 6          # at most this many bytes in the table's "raw bytes" column (see the byte strip for longer fields)

# The reply to a write command is just a 1-byte ack, not the "write parameters" field layout
_WRITE_CMDS = {hc.CMD_SET_THERMOSTAT, hc.CMD_SET_PREHEAT, hc.CMD_SET_REFLOW,
               hc.CMD_SET_NAME, hc.CMD_SET_REPAIR}


@dataclass(frozen=True)
class Field:
    """One field: raw bytes + decoded text."""
    offset: int
    length: int
    name: str
    type_text: str
    raw: bytes
    decoded: str


# ------------------------------------------------------------------ helpers
def _disp_width(text: str) -> int:
    """Display width (CJK characters count as 2 cells), for alignment in a monospaced font."""
    return sum(2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1 for ch in text)


def _pad(text: str, width: int, align: str = "l") -> str:
    gap = max(0, width - _disp_width(text))
    return (" " * gap + text) if align == "r" else (text + " " * gap)


def _u16(raw: bytes, offset: int) -> int:
    return int.from_bytes(raw[offset:offset + 2], "little", signed=False)


def _i16(raw: bytes, offset: int) -> int:
    return int.from_bytes(raw[offset:offset + 2], "little", signed=True)


def _hex(raw: bytes) -> str:
    return framing.to_hex(raw)


def _mode_text(mode: int) -> str:
    return f"{hc.mode_name(mode)}({mode})"


def _slot_text(mode: int, slot: int) -> str:
    names = hc.slot_names(mode)
    if names and 0 <= slot < len(names):
        return names[slot]
    return t("status.field_value", value=slot)


# ------------------------------------------------------------------ header / LRC
def _header_fields(raw: bytes) -> list[Field]:
    sof = raw[0]
    dev = raw[1] | (raw[2] << 8)
    cmd = raw[3]
    length = raw[4]
    actual = max(0, len(raw) - 6)
    len_note = t("diag.n_bytes", n=length)
    if actual != length:
        len_note += t("diag.len_mismatch", actual=actual)
    return [
        Field(0, 1, t("diag.f_sof"), "u8", raw[0:1],
              {framing.REQ_HEADER: t("diag.sof_req"),
               framing.RESP_HEADER: t("diag.sof_resp")}.get(sof, t("diag.unknown_hex", value=f"{sof:02X}"))),
        Field(1, 2, t("diag.f_dev"), "u16le", raw[1:3],
              f"{hc.DEV_TYPES.get(dev, t('diag.unknown_model'))} (0x{dev:04X})"),
        Field(3, 1, t("diag.f_cmd"), "u8", raw[3:4],
              f"0x{cmd:02X} {hc.command_name(cmd, t('diag.unknown_cmd'))}"),
        Field(4, 1, t("diag.f_len"), "u8", raw[4:5], len_note),
    ]


def _lrc_field(raw: bytes) -> Field:
    want = framing.compute_lrc(raw[:-1])
    got = raw[-1]
    return Field(len(raw) - 1, 1, t("diag.f_lrc"), "u8", raw[-1:],
                 "ok" if got == want else t("diag.lrc_bad", want=f"{want:02X}"))


def _short(cmd: int, payload: bytes, expect: int) -> tuple[list[Field], str]:
    field = Field(5, len(payload), t("diag.f_short"), t("diag.expect_bytes", n=expect),
                  bytes(payload), t("diag.got_bytes", n=len(payload)))
    return [field], t("diag.short_note", cmd=f"{cmd:02X}", n=expect)


# ------------------------------------------------------------------ payload layouts
def _field_8x16(fields_order, payload: bytes, base: int) -> list[Field]:
    out: list[Field] = []
    for i, name in enumerate(fields_order):
        offset = base + i * 2
        _lo, _hi, unit = hc.FIELD_LIMITS[name]
        out.append(Field(offset, 2, f"{hc.field_label(name)}({unit})", "u16le",
                         payload[i * 2:i * 2 + 2], f"{_u16(payload, i * 2)}{unit}"))
    return out


def _payload_fields(raw: bytes, cmd: int) -> tuple[list[Field], str]:
    """Return (payload fields, note). Empty payload / unknown command / bad length give only a note."""
    payload = raw[5:-1]
    is_tx = raw[0] == framing.REQ_HEADER
    if not payload:
        return [], ""
    if not is_tx and cmd in _WRITE_CMDS:
        return [Field(5, len(payload), t("diag.f_ack"), "u8", bytes(payload),
                      t("diag.ack_ok") if payload[0] == 0 else f"0x{payload[0]:02X}")], ""

    if cmd == hc.CMD_IDENTIFY:
        dev = payload[0] | (payload[1] << 8) if len(payload) >= 2 else None
        if dev is None:
            return _short(cmd, payload, 2)
        is_hp20 = len(payload) >= 2 and payload[:2] == hc.IDENT_PAYLOAD
        return [Field(5, 2, t("diag.f_model"), "dev_id+family", payload[0:2],
                      f"HP20 (0x{dev:04X})" if is_hp20 else t("diag.not_hp20", dev=f"{dev:04X}"))], ""

    if cmd == hc.CMD_SET_THERMOSTAT and is_tx:
        if len(payload) < 3:
            return _short(cmd, payload, 3)
        index = payload[0]
        index_text = (t("diag.target_t5") if index == hc.TARGET_INDEX
                      else f"T{index + 1}" if 0 <= index < hc.TARGET_INDEX
                      else t("diag.bad_index", index=index))
        return [Field(5, 1, "index", "u8", payload[0:1], index_text),
                Field(6, 2, t("diag.f_temp"), "i16le", payload[1:3],
                      f"{_i16(payload, 1)}℃")], ""

    if cmd == hc.CMD_SET_PREHEAT and is_tx:
        channel = payload[0]
        text = (t("diag.t4_stop_fixed") if channel == hc.STOP_CHANNEL
                else f"T{channel + 1}" if 0 <= channel <= 3 else t("diag.bad_channel", channel=channel))
        return [Field(5, 1, "channel", "u8", payload[0:1], text)], ""

    if cmd in (hc.CMD_GET_THERMOSTAT, hc.CMD_GET_REFLOW, hc.CMD_GET_REPAIR) and not is_tx:
        expect = 8 if cmd == hc.CMD_GET_THERMOSTAT else 16
        if len(payload) < expect:
            return _short(cmd, payload, expect)
        out: list[Field] = []
        if cmd == hc.CMD_GET_THERMOSTAT:
            for i in range(4):
                name = hc.PRESET_NAMES[i] + (t("diag.stop_fixed_suffix")
                                             if i == hc.STOP_CHANNEL else "")
                out.append(Field(5 + i * 2, 2, t("diag.f_preset", n=i + 1), "i16le",
                                 payload[i * 2:i * 2 + 2], f"{_i16(payload, i * 2)}℃ [{name}]"))
            return out, ""
        order = hc.REFLOW_FIELDS if cmd == hc.CMD_GET_REFLOW else hc.REPAIR_FIELDS
        return _field_8x16(order, payload, 5), ""

    if cmd == hc.CMD_SET_REFLOW and is_tx:
        if len(payload) < 16:
            return _short(cmd, payload, 16)
        return _field_8x16(hc.REFLOW_FIELDS, payload, 5), ""

    if cmd == hc.CMD_SET_REPAIR and is_tx:
        if len(payload) < 16:
            return _short(cmd, payload, 16)
        return _field_8x16(hc.REPAIR_FIELDS, payload, 5), ""

    if cmd == hc.CMD_SET_NAME and is_tx:
        text = hc.decode_name(payload)
        return [Field(5, len(payload), t("diag.f_name"), f"ASCII×{len(payload)}", bytes(payload),
                      repr(text))], ""

    if cmd == hc.CMD_GET_NAME and not is_tx:
        return [Field(5, len(payload), t("diag.f_name"), f"ASCII×{len(payload)}", bytes(payload),
                      repr(hc.decode_name(payload)))], ""

    if cmd == hc.CMD_REALTIME and not is_tx:
        if len(payload) < 11:
            return _short(cmd, payload, 11)
        w1 = _u16(payload, 7)
        w2 = _u16(payload, 9)
        mode = (w1 >> 12) & 7
        return [
            Field(5, 2, t("diag.f_cur_temp"), "i16le", payload[0:2], f"{_i16(payload, 0)}℃"),
            Field(7, 1, t("diag.f_supply"), "u8", payload[2:3], f"{payload[2]}W"),
            Field(8, 2, t("diag.f_voltage"), "i16le", payload[3:5],
                  f"{_i16(payload, 3) / 10:.1f}V"),
            Field(10, 1, t("diag.f_out_state"), "u8", payload[5:6],
                  {0x00: t("state.standby"), 0x02: t("state.heating_running")}.get(
                      payload[5], t("diag.unknown_hex", value=f"{payload[5]:02X}"))),
            Field(11, 1, t("diag.f_power"), "u8", payload[6:7], f"{payload[6]}W"),
            Field(12, 2, t("diag.f_w1"), "i16le", payload[7:9],
                  t("diag.w1_value", target=w1 & 0x3FF, slot=_slot_text(mode, (w1 >> 10) & 3),
                    mode=_mode_text(mode))),
            Field(14, 2, t("diag.f_w2"), "i16le", payload[9:11],
                  t("diag.w2_value", timer=hc.format_timer(w2), hex=f"{w2:04X}", dec=w2)),
        ], ""

    return [], t("diag.unknown_cmd_note", cmd=f"{cmd:02X}", n=len(payload))


# ------------------------------------------------------------------ public API
def describe(raw: bytes) -> tuple[list[Field], str]:
    """Split one frame: return (field list, note)."""
    raw = bytes(raw)
    if len(raw) < 6:
        return [], t("diag.too_short", n=len(raw))
    fields = _header_fields(raw)
    payload_fields, note = _payload_fields(raw, raw[3])
    fields += payload_fields
    fields.append(_lrc_field(raw))
    return fields, note


def byte_band(raw: bytes) -> list[str]:
    """Byte strip: index row + byte row, 32 bytes per row."""
    raw = bytes(raw)
    lines = [t("diag.byte_strip")]
    for start in range(0, len(raw), BYTES_PER_LINE):
        chunk = raw[start:start + BYTES_PER_LINE]
        index_row = "".join(_pad(str(start + i), 4, "r") for i in range(len(chunk)))
        hex_row = "".join(_pad(f"{b:02X}", 4, "r") for b in chunk)
        lines.append(_pad("  " + t("diag.col_offset"), 9) + index_row)
        lines.append(_pad("  " + t("diag.col_byte"), 9) + hex_row)
    return lines


def field_table(fields: list[Field], note: str = "") -> list[str]:
    """Field table: one field per row."""
    widths = (6, 6, 32, 12, 14)
    head = (_pad(t("diag.col_offset"), widths[0], "r") + "  "
            + _pad(t("diag.col_length"), widths[1], "r") + "  "
            + _pad(t("diag.col_field"), widths[2]) + "  " + _pad(t("diag.col_type"), widths[3]) + "  "
            + _pad(t("diag.col_raw"), widths[4]) + "  " + t("diag.col_decoded"))
    lines = [t("diag.field_table"), "  " + head, "  " + "-" * _disp_width(head)]
    for f in fields:
        shown = f.raw[:RAW_DISPLAY_MAX]
        raw_text = _hex(shown) + (" …" if len(f.raw) > RAW_DISPLAY_MAX else "")
        lines.append("  " + _pad(str(f.offset), widths[0], "r") + "  "
                     + _pad(str(f.length), widths[1], "r") + "  "
                     + _pad(f.name, widths[2]) + "  " + _pad(f.type_text, widths[3]) + "  "
                     + _pad(raw_text, widths[4]) + "  " + f.decoded)
    if note:
        lines.append("  " + t("diag.note", note=note))
    return lines


def render(raw: bytes) -> list[str]:
    """Byte strip + field table (the diagnostics panel and "Copy all" share the same text)."""
    fields, note = describe(raw)
    return byte_band(raw) + [""] + field_table(fields, note)
