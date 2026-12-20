"""Non-GUI end-to-end self-test (--selftest): runs protocol / timing / CSV / reconnect against the in-process simulated device.

This used to live entirely in atk_hp20.py (_selftest_async: 252 lines, the longest function in the project and the main source
of its cyclomatic complexity of 80). After moving it out, behaviour, output format, the 44 checks and the exit code are all unchanged;
the only coupling, link_button_states, is injected by the caller to avoid a selftest <-> atk_hp20 circular import.
"""
from __future__ import annotations

import asyncio
import os
import tempfile
import time

import framing
import hp20_commands as hc
from connection import STATE_CONNECTED, ConnectionManager
from hp20_device import Hp20Device
from i18n import t
from logs import compact_header, make_recorder
from sim_device import SimTransport


async def run_selftest(opts, link_button_states) -> int:
    checks: list[tuple[str, bool, str]] = []

    def check(label: str, ok: bool, info: str = "") -> bool:
        checks.append((label, bool(ok), info))
        print(f"  [{len(checks)}] {label:<36} {'PASS' if ok else 'FAIL'}  {info}")
        return ok

    frames: list[tuple[str, bytes]] = []
    statuses: list[hc.RealtimeStatus] = []
    logs: list[str] = []
    conn_events: list[ConnectEvent] = []
    transport = SimTransport(latency=0.01, tick_dt=0.02)
    device = Hp20Device(transport, dev_id=opts.dev_id, family=opts.family,
                        timeout=opts.timeout, tick=0.005, write_gap=opts.gap,
                        poll_interval=0.05, retries=opts.retries)
    device.on_frame = lambda d, b: frames.append((d, b))
    device.on_status = statuses.append
    device.on_system = logs.append
    manager = ConnectionManager(transport, device, scan_timeout=1.0,
                                max_retries=2, backoff=(0.05, 0.1))
    manager.on_event = conn_events.append
    csv_path = os.path.join(tempfile.mkdtemp(prefix="hp20_selftest_"), "curve.csv")
    recorder = make_recorder("full", csv_path)
    compact_path = os.path.join(os.path.dirname(csv_path), "compact.csv")
    compact = make_recorder("compact", compact_path)
    ok_all = True

    print(t("st.banner"))
    none = t("st.none")
    try:
        ok_all &= check(t("st.scan_connect"), await manager.connect(), manager.state_text())
        info = device.info
        ok_all &= check(t("st.handshake"), bool(info and info.is_hp20),
                        f"{info.device_type} 0x{info.dev_header:04X}" if info else none)
        ident_tx = next((raw for d, raw in frames
                         if d == "TX" and framing.parse_frame(raw).cmd == hc.CMD_IDENTIFY), b"")
        ok_all &= check(t("st.handshake_bytes"), framing.to_hex(ident_tx) == "AF 09 02 00 00 46",
                        framing.to_hex(ident_tx) or none)
        ident_rx = next((raw for d, raw in frames
                         if d == "RX" and framing.parse_frame(raw).cmd == hc.CMD_IDENTIFY), b"")
        ok_all &= check(t("st.ident_header"), bool(ident_rx) and
                        framing.parse_frame(ident_rx).dev_header == 0xFFFF,
                        framing.to_hex(ident_rx) or none)

        presets = await device.read_presets()
        ok_all &= check(t("st.read_presets"), presets is not None, str(presets))
        # ---- start heating: first 0x05 selects the channel (the device sets the target to that preset); a custom target overrides it afterwards
        mark = len(frames)
        ok_all &= check(t("st.start_preset"), await device.start_heating(0),
                        t("st.start_preset_info"))
        preset_tx = [framing.to_hex(raw) for d, raw in frames[mark:]
                     if d == "TX" and framing.parse_frame(raw).cmd in (hc.CMD_SET_THERMOSTAT,
                                                                      hc.CMD_SET_PREHEAT)]
        ok_all &= check(t("st.preset_only_05"), preset_tx == ["AF 09 02 05 01 00 40"],
                        " → ".join(preset_tx) or none)
        mark = len(frames)
        ok_all &= check(t("st.start_custom"), await device.start_heating(0, 60),
                        t("st.start_custom_info"))
        combo = [framing.to_hex(raw) for d, raw in frames[mark:]
                 if d == "TX" and framing.parse_frame(raw).cmd in (hc.CMD_SET_THERMOSTAT,
                                                                  hc.CMD_SET_PREHEAT)]
        ok_all &= check(t("st.custom_after_channel"),
                        combo == ["AF 09 02 05 01 00 40", "AF 09 02 03 03 04 3C 00 00"],
                        " → ".join(combo) or none)
        ack = next((raw for d, raw in frames
                    if d == "RX" and framing.parse_frame(raw).cmd == hc.CMD_SET_THERMOSTAT), b"")
        ok_all &= check(t("st.write_ack_payload"), bool(ack) and len(
            framing.parse_frame(ack).payload) >= hc.ACK_MIN_PAYLOAD,
                        framing.to_hex(ack) or none)

        t0 = time.monotonic()
        last = None
        while time.monotonic() - t0 < 2.0:
            await asyncio.sleep(0.03)
            cur = device.status
            if cur is not None and cur is not last:
                last = cur
                recorder.record(cur)
                compact.record(cur)
        st = device.status
        ok_all &= check(t("st.read_status"), st is not None and len(statuses) > 3,
                        t("st.n_frames", n=len(statuses)))
        first_temp = statuses[0].current_temp if statuses else 0
        ok_all &= check(t("st.temp_from_payload"), bool(st and st.current_temp > first_temp),
                        f"{first_temp}℃ → {st.current_temp}℃" if st else none)
        ok_all &= check(t("st.voltage"),
                        bool(st and st.voltage_text == "27.8V"),
                        f"raw={st.input_voltage_raw} -> {st.voltage_text}" if st else none)
        ok_all &= check(t("st.target_w1"), bool(st and st.target_temp == 60),
                        f"target={st.target_temp}" if st else none)
        ok_all &= check(t("st.mode_map"), bool(st and st.mode in (0, 1, 2, 3, 4, 8)),
                        f"mode={st.mode} {st.mode_name}·{st.slot_text}" if st else none)
        ok_all &= check(t("st.output_state"),
                        bool(st and st.output_state_text in (t("state.standby"),
                                                             t("state.heating_running"))),
                        st.output_state_text if st else none)
        ok_all &= check(t("st.timer_packed"),
                        bool(st and (st.timer_text == "OFF" or ":" in st.timer_text)),
                        f"{st.timer_text}  W2=0x{st.w2:04X}={st.w2}s" if st else none)
        ok_all &= check(t("st.timer_label"),
                        bool(st and st.timer_label in (t("status.timer_heat"), t("status.timer_sleep"))),
                        f"{st.timer_label} {st.timer_text}" if st else none)
        ok_all &= check(t("st.power_pct"),
                        bool(st and 0 <= st.power_percent <= 100),
                        st.power_percent_text if st else none)
        ok_all &= check(t("st.no_fan"),
                        bool(st and not hasattr(st, "fan_on") and not hasattr(st, "fan_text")),
                        t("st.no_fan_info"))
        ok_all &= check(t("st.power_w"),
                        bool(st and st.supply_power_w == 140
                             and st.output_power_w >= 0),
                        t("st.power_w_info", power=st.power_text, supply=st.supply_text) if st else none)

        # ---- phase L bug: W2 changes every second; polling must never re-read 0x04/0x0C
        mark_poll = len(frames)
        await asyncio.sleep(1.6)
        poll_cmds = [framing.parse_frame(raw).cmd for d, raw in frames[mark_poll:]
                     if d == "TX"]
        hit = [c for c in poll_cmds if c in (hc.CMD_GET_THERMOSTAT, hc.CMD_GET_REPAIR)]
        ok_all &= check(t("st.no_refresh"), not hit,
                        t("st.no_refresh_ok", n=len(poll_cmds)) if not hit
                        else t("st.no_refresh_hit", hit=hit))

        # ---- stop heating (default path): 0x05 [3] selects the T4 stop channel
        mark = len(frames)
        ok_all &= check(t("st.stop"), await device.stop_heating(), "0x05 [3]")
        stop_tx = [framing.to_hex(raw) for d, raw in frames[mark:]
                   if d == "TX" and framing.parse_frame(raw).cmd == hc.CMD_SET_PREHEAT]
        ok_all &= check(t("st.stop_bytes"), stop_tx[:1] == ["AF 09 02 05 01 03 3D"],
                        stop_tx[0] if stop_tx else none)
        await asyncio.sleep(0.6)
        stopped = device.status
        ok_all &= check(t("st.stopped"),
                        bool(stopped and stopped.output_power_w == 0
                             and stopped.target_temp == 0),
                        stopped.summary() if stopped else none)
        ok_all &= check(t("st.fallback_stop"),
                        framing.to_hex(hc.frame_stop_by_target())
                        == "AF 09 02 03 03 04 00 00 3C",
                        "0x03 index=4 temp=0")

        curve = [120, 20, 150, 30, 200, 15, 80, 40]
        ok_all &= check(t("st.write_reflow"), await device.write_reflow(curve))
        ok_all &= check(t("st.read_reflow"), await device.read_reflow() == curve, str(curve))
        params = [100, 10, 130, 20, 160, 30, 190, 40]
        ok_all &= check(t("st.write_repair"), await device.write_repair(params))
        ok_all &= check(t("st.read_repair"), await device.read_repair() == params)
        ok_all &= check(t("st.read_name"), await device.read_name() == "HP20",
                        str(device.device_name))

        # ---- automatic reconnect after a drop (the core case for the user's "it disconnects a lot")
        before = len(statuses)
        transport.simulate_disconnect(t("st.sim_drop"))
        await asyncio.sleep(0.05)
        saw_reconnect = False
        deadline = time.monotonic() + 8.0
        while time.monotonic() < deadline:
            if manager.state == STATE_CONNECTED and len(statuses) > before + 2:
                saw_reconnect = True
                break
            await asyncio.sleep(0.05)
        ok_all &= check(t("st.reconnect"), saw_reconnect,
                        t("st.reconnect_info", state=manager.state_text(), n=len(statuses) - before))
        ok_all &= check(t("st.rehandshake"), sum(
            1 for e in conn_events if e.kind.endswith("connect_ok") or e.kind == "connect_ok") >= 2,
                        f"{[e.kind for e in conn_events][-6:]}")
        ok_all &= check(t("st.events_logged"), len(manager.recent(20)) >= 3,
                        t("st.n_entries", n=len(manager.recent(20))))
    finally:
        rows = recorder.close()
        try:
            await manager.disconnect()
        except Exception:  # noqa: BLE001
            pass

    ok_all &= check(t("st.disconnect"), not transport.is_connected)
    compact_rows = compact.close()
    ok_all &= check(t("st.csv_power"), t("csv.power_pct") in recorder.header and rows > 0,
                    t("st.csv_power_info", col=t("csv.power_pct"), n=rows))
    if rows > 0:
        with open(csv_path, encoding="utf-8-sig") as fh:
            head = fh.readline().strip()
            body = fh.readline().strip()
        ok_all &= check(t("st.csv_row"), "," in body and body.split(",")[2] != "",
                        body[:60] + "…")
        ok_all &= check(t("st.csv_header"), t("csv.power_pct") in head and t("csv.cur_temp") in head,
                        head[:60] + "…")
        with open(csv_path, "rb") as fh:
            bom = fh.read(3)
        ok_all &= check(t("st.csv_bom"), bom == b"\xef\xbb\xbf",
                        "EF BB BF")
        with open(compact_path, encoding="utf-8-sig") as fh:
            chead = fh.readline().strip()
            cbody = fh.readline().strip()
        ok_all &= check(t("st.compact_header"), chead == ",".join(compact_header()),
                        t("st.compact_header_info", head=chead, n=compact_rows))
        ok_all &= check(t("st.compact_row"), cbody.count(",") == 2 and ":" in cbody,
                        cbody or none)

    print("\n" + t("st.key_frames"))
    wanted = {hc.CMD_IDENTIFY, hc.CMD_GET_THERMOSTAT, hc.CMD_SET_THERMOSTAT,
              hc.CMD_SET_PREHEAT, hc.CMD_REALTIME}
    seen: set[tuple[str, int]] = set()
    shown = 0
    for direction, raw in frames:
        try:
            cmd = framing.parse_frame(raw).cmd
        except ValueError:
            continue
        if cmd in wanted and (direction, cmd) not in seen:
            seen.add((direction, cmd))
            print(f"  {direction} {framing.to_hex(raw)}")
            shown += 1
        if shown >= 8:
            break
    print("\n" + t("st.conn_events"))
    for event in manager.recent(20):
        print("  " + event.format())

    tx = sum(1 for d, _ in frames if d == "TX")
    rx = sum(1 for d, _ in frames if d == "RX")
    print("\n" + t("st.traffic", tx=tx, rx=rx, stats=device.stats))
    if logs:
        print(t("st.last_message", msg=logs[-1]))
    # ---- phase M: relaxed timer rule (the device may report more than the value set on the panel)
    ok_all &= check(t("st.timer_base64"),
                    hc.format_timer(1600) == "25:00"
                    and hc.format_timer(1280) == "20:00"
                    and hc.format_timer(1229) == "19:13"
                    and hc.format_timer(0x29BF) == "OFF",
                    f"1600->{hc.format_timer(1600)} 1280->{hc.format_timer(1280)} "
                    f"1229->{hc.format_timer(1229)} 0x29BF->{hc.format_timer(0x29BF)}")

    # ---- phase M: total connection budget (no silent retrying even when all three stages fail)
    budget_mgr = ConnectionManager(transport, device, address="AA:BB:CC:DD:EE:FF",
                                   scan_timeout=0.4, find_timeout=0.4,
                                   connect_timeout=0.4, max_retries=3,
                                   backoff=(0.1, 0.2, 0.4), total_budget=0.9)
    budget_events: list = []
    budget_mgr.on_event = budget_events.append
    b_start = time.monotonic()
    budget_ok = await budget_mgr.connect()
    b_spent = time.monotonic() - b_start
    hint_ok = any(e.kind == "give_up" and t("conn.not_responding") in e.detail for e in budget_events)
    ok_all &= check(t("st.budget"),
                    (not budget_ok) and b_spent <= 1.3 and hint_ok,
                    t("st.budget_info", spent=f"{b_spent:.2f}",
                      hint=t("st.present") if hint_ok else t("st.missing")))

    ok_all &= check(t("st.buttons"),
                    link_button_states(False) == ("normal", "disabled")
                    and link_button_states(False, True) == ("normal", "disabled")
                    and link_button_states(True) == ("disabled", "normal"),
                    t("st.buttons_info"))
    passed = sum(1 for _, ok, _ in checks if ok)

    print("\n" + t("st.result", verdict="PASS" if ok_all else "FAIL", passed=passed, total=len(checks)))
    return 0 if ok_all else 1
