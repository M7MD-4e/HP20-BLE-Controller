"""HP20 frame layer: frame building, LRC, length-driven stream parsing (device-agnostic).

Frame structure (docs/hp20_protocol.md §4):
    <header> <dev_id> <family> <cmd> <length> <payload[length]> <LRC>
    header = 0xAF (request) / 0xDF (response/notification), total length = 6 + length
    LRC    = (256 - (sum(all bytes before the LRC) & 0xFF)) & 0xFF   <- includes the header
    dev_id | family<<8 is the 16-bit model header (HP20 = 0x0209)

This module holds no device-specific constants: dev_id/family come from the caller; header literals are all
derived from proto_const.Proto (the single source of truth). This module only does stream parsing.
"""
from __future__ import annotations

from dataclasses import dataclass

from proto_const import Proto      # single source of truth for frame headers / length limit


REQ_HEADER = Proto.REQ_HEADER
RESP_HEADER = Proto.RESP_HEADER
MIN_FRAME_LEN = Proto.MIN_FRAME_LEN
MAX_PAYLOAD = Proto.MAX_PAYLOAD


def compute_lrc(data: bytes) -> int:
    return (256 - (sum(data) & 0xFF)) & 0xFF


def to_hex(data: bytes) -> str:
    return " ".join(f"{b:02X}" for b in bytes(data))


def build_frame(cmd: int, payload: bytes = b"", *, dev_id: int, family: int,
                header: int = REQ_HEADER) -> bytes:
    payload = bytes(payload)
    if len(payload) > MAX_PAYLOAD:
        raise ValueError(f"payload exceeds {MAX_PAYLOAD} bytes: {len(payload)}")
    if not (0 <= dev_id <= 0xFF and 0 <= family <= 0xFF and 0 <= cmd <= 0xFF):
        raise ValueError("dev_id/family/cmd must each be a single byte")
    head = bytes((header, dev_id, family, cmd, len(payload))) + payload
    return head + bytes((compute_lrc(head),))


@dataclass(frozen=True)
class Frame:
    header: int
    dev_id: int
    family: int
    cmd: int
    payload: bytes
    raw: bytes

    @property
    def dev_header(self) -> int:
        return self.dev_id | (self.family << 8)

    @property
    def is_response(self) -> bool:
        return self.header == RESP_HEADER

    def hex(self) -> str:
        return to_hex(self.raw)

    def __str__(self) -> str:
        return (f"Frame({'RSP' if self.is_response else 'REQ'} "
                f"dev=0x{self.dev_header:04X} cmd=0x{self.cmd:02X} "
                f"payload={to_hex(self.payload)})")


def parse_frame(raw: bytes) -> Frame:
    """Strictly parse a single frame; raises ValueError if the length field or LRC does not match."""
    raw = bytes(raw)
    if len(raw) < MIN_FRAME_LEN:
        raise ValueError(f"frame too short ({len(raw)}): {to_hex(raw)}")
    if raw[0] not in (REQ_HEADER, RESP_HEADER):
        raise ValueError(f"unknown header {raw[0]:02X}: {to_hex(raw)}")
    length = raw[4]
    if len(raw) != MIN_FRAME_LEN + length:
        raise ValueError(f"length field={length} but frame length={len(raw)}: {to_hex(raw)}")
    if raw[-1] != compute_lrc(raw[:-1]):
        raise ValueError(f"LRC mismatch (expected {compute_lrc(raw[:-1]):02X}): {to_hex(raw)}")
    return Frame(raw[0], raw[1], raw[2], raw[3], raw[5:5 + length], raw)


class FrameParser:
    """Length-driven response stream parser (semantics of FrameParser::feed @0x43565c).

    - Accumulates across notify packets: waits for the next packet if a frame is incomplete
    - Several frames in one packet: yields them in a loop
    - Garbage bytes before a frame are dropped; frames with a bad LRC are silently dropped (not yielded, no error)
    - On a bad LRC, resynchronise byte by byte: the App drops the whole frame, but if the length field is
      corrupted that also swallows the good frames after it. We take the more robust resync; the external
      behaviour is still just "bad frames are not yielded"
    """

    def __init__(self, header: int = RESP_HEADER, max_payload: int = MAX_PAYLOAD) -> None:
        self._buf = bytearray()
        self._header = bytes((header,))
        self._max_payload = max_payload
        self.dropped = 0     # garbage bytes dropped
        self.bad_lrc = 0     # count of invalid LRC/length fields
        self.frames = 0      # frames successfully yielded

    @property
    def pending(self) -> int:
        return len(self._buf)

    def reset(self) -> None:
        self._buf.clear()

    def feed(self, chunk: bytes) -> list[Frame]:
        self._buf.extend(chunk)
        out: list[Frame] = []
        while True:
            idx = self._buf.find(self._header)
            if idx < 0:
                self.dropped += len(self._buf)
                self._buf.clear()
                return out
            if idx:
                self.dropped += idx
                del self._buf[:idx]
            if len(self._buf) < 5:
                return out
            length = self._buf[4]
            if length > self._max_payload:
                self.bad_lrc += 1
                self.dropped += 1
                del self._buf[:1]
                continue
            total = MIN_FRAME_LEN + length
            if len(self._buf) < total:
                return out
            cand = bytes(self._buf[:total])
            if cand[-1] == compute_lrc(cand[:-1]):
                out.append(Frame(cand[0], cand[1], cand[2], cand[3],
                                 cand[5:5 + length], cand))
                self.frames += 1
                del self._buf[:total]
                continue
            self.bad_lrc += 1
            self.dropped += 1
            del self._buf[:1]
