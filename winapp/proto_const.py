"""The **single source of truth** for HP20 protocol constants: frame headers / device identity / timing / sentinels.

These facts used to be scattered across framing.py (frame headers), hp20_commands.py (device identity + timeouts)
and sim_device.py (the 0x29BF sentinel written out a second time). Changing one place but not another led to
"frames sent correctly but parsed wrongly", or worse: the simulator still passed the tests and only the real device
exposed the bug. Everything now lives here; the other modules only derive from it and contain no literals.
"""
from __future__ import annotations


class Proto:
    """Protocol constants. Pure data; imports no module of this project (it is the lowest layer, avoiding circular imports)."""

    # ------------------------------------------------------------- frame layer
    REQ_HEADER = 0xAF          # request frame header
    RESP_HEADER = 0xDF         # response/notification frame header
    MIN_FRAME_LEN = 6          # header + dev_id + family + cmd + length + LRC
    MAX_PAYLOAD = 0xFF

    # ------------------------------------------------------------- device identity
    DEV_ID = 0x09              # HP20 dev_id inside the frame
    FAMILY = 0x02              # HP20 family inside the frame
    DEV_HEADER = DEV_ID | (FAMILY << 8)          # 0x0209, derived rather than written out again
    IDENT_PAYLOAD = bytes((DEV_ID, FAMILY))      # first two payload bytes of the identify reply == 09 02
    ACK_MIN_PAYLOAD = 1        # measured: write-command replies carry a 1-byte payload

    # ------------------------------------------------------------- timing (ms -> s)
    # Documented value from the disassembly: 0x3E8 = 1000 ms. Some real-device replies take 0.7-1.5 s, so 1000 ms
    # gives false timeouts; the runtime default is RESPONSE_TIMEOUT_S. Both values live here so that "changing one
    # has no effect" cannot happen.
    PROTOCOL_TIMEOUT_S = 1.0
    RESPONSE_TIMEOUT_S = 2.0
    POLL_INTERVAL_S = 0.125    # 125 ms polling
    TIMEOUT_TICK_S = 0.010     # 10 ms granularity while waiting for a reply
    WRITE_GAP_S = 0.015        # 15 ms write throttle
    POST_CONNECT_DELAY_S = 1.0 # connect -> 1s -> subscribe -> 1s -> handshake
    RECONNECT_BACKOFF_S = (1.0, 2.0, 4.0, 8.0)
    RECONNECT_MAX_ATTEMPTS = 4

    # ------------------------------------------------------------- fixed device-side values
    NAME_LEN = 20              # Bluetooth name: 20 bytes ASCII, zero-padded
    TIMER_OFF_SENTINEL = 0x29BF   # W2 "timer not enabled" sentinel: SS=(>>0 &0x3F)=63 >= 60 -> OFF
