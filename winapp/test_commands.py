"""Command table matches protocol/hp20_commands.json byte for byte (no drift) + status decoding with the measured meanings."""
import json
import pathlib
import re
import unittest

import framing
import hp20_commands as hc
from proto_const import Proto

JSON_PATH = pathlib.Path(__file__).resolve().parent.parent / "protocol" / "hp20_commands.json"

BUILDERS = {
    "identify": lambda args: hc.frame_identify(),
    "get_thermostat": lambda args: hc.frame_get_thermostat(),
    "set_thermostat": lambda args: hc.frame_set_thermostat(args["index"], args["temp"]),
    "set_preheat": lambda args: hc.frame_set_preheat(args["channel"]),
    "get_reflow": lambda args: hc.frame_get_reflow(),
    "set_reflow": lambda args: hc.frame_set_reflow(args["curve"]),
    "get_repair": lambda args: hc.frame_get_repair(),
    "set_repair": lambda args: hc.frame_set_repair(args["params"]),
    "set_ble_name": lambda args: hc.frame_set_name(args["name"]),
    "get_ble_name": lambda args: hc.frame_get_name(),
    "get_realtime": lambda args: hc.frame_realtime(),
}


class TestProtocolJsonDrift(unittest.TestCase):
    """Gate between code and the A1 protocol facts: if the JSON changes, this goes red first."""

    @classmethod
    def setUpClass(cls):
        cls.doc = json.loads(JSON_PATH.read_text(encoding="utf-8"))
        cls.cmds = {c["name"]: c for c in cls.doc["commands"]}

    def test_json_exists_and_complete(self):
        self.assertEqual(len(self.doc["commands"]), 11)
        self.assertEqual(set(self.cmds), set(BUILDERS))

    def test_device_header(self):
        want = int(self.doc["device_header"]["value"], 16)
        self.assertEqual(want, hc.DEV_HEADER)
        self.assertEqual(self.doc["device_header"]["bytes"].upper(),
                         f"{hc.DEV_ID:02X} {hc.FAMILY:02X}")

    def test_command_bytes(self):
        consts = {
            "identify": hc.CMD_IDENTIFY, "set_thermostat": hc.CMD_SET_THERMOSTAT,
            "get_thermostat": hc.CMD_GET_THERMOSTAT, "set_preheat": hc.CMD_SET_PREHEAT,
            "set_reflow": hc.CMD_SET_REFLOW, "get_reflow": hc.CMD_GET_REFLOW,
            "set_ble_name": hc.CMD_SET_NAME, "get_ble_name": hc.CMD_GET_NAME,
            "get_realtime": hc.CMD_REALTIME, "set_repair": hc.CMD_SET_REPAIR,
            "get_repair": hc.CMD_GET_REPAIR,
        }
        for name, entry in self.cmds.items():
            self.assertEqual(consts[name], int(entry["cmd"], 16), f"{name} cmd drifted")

    def test_all_example_frames_byte_exact(self):
        checked = 0
        for name, entry in self.cmds.items():
            for ex in entry.get("examples", []):
                want = ex["frame_hex"].replace(" ", "").upper()
                got = framing.to_hex(BUILDERS[name](ex.get("args") or {})).replace(" ", "")
                self.assertEqual(got, want, f"{name} / {ex.get('desc')} frame mismatch")
                checked += 1
        self.assertEqual(checked, 16, "the number of example frames changed; check whether the assertions need updating")

    def test_protocol_timing_constants(self):
        t = self.doc["timing"]
        self.assertAlmostEqual(hc.POLL_INTERVAL_S * 1000, t["poll_interval_ms"])
        # This constant now lives in proto_const.Proto; the documented value is for reference only (the runtime default 2.0 s is asserted next).
        # Here we still check the 1000 ms from the protocol JSON, and pin down "hc only derives from Proto".
        self.assertAlmostEqual(Proto.PROTOCOL_TIMEOUT_S * 1000, t["response_timeout_ms"])
        self.assertEqual(hc.PROTOCOL_TIMEOUT_S, Proto.PROTOCOL_TIMEOUT_S)
        self.assertAlmostEqual(hc.TIMEOUT_TICK_S * 1000, t["timeout_tick_ms"])
        self.assertAlmostEqual(hc.WRITE_GAP_S * 1000, t["write_interval_ms"])
        self.assertAlmostEqual(hc.POST_CONNECT_DELAY_S * 1000, t["post_connect_delay_ms"])
        self.assertTrue(t["single_command_in_flight"])

    def test_runtime_timeout_raised_to_2000ms(self):
        """Some real-device replies take 0.7-1.5s; 1000ms gives false timeouts -> runtime default 2000ms."""
        self.assertEqual(hc.RESPONSE_TIMEOUT_S, 2.0)

    def test_reconnect_backoff_sequence(self):
        self.assertEqual(tuple(hc.RECONNECT_BACKOFF_S), (1.0, 2.0, 4.0, 8.0))
        self.assertEqual(hc.RECONNECT_MAX_ATTEMPTS, 4)

    def test_realtime_length_min(self):
        self.assertEqual(self.cmds["get_realtime"]["response"]["length_min"], 11)

    def test_reflow_and_repair_have_8_fields(self):
        self.assertEqual(len(self.cmds["set_reflow"]["payload_format"]), 8)
        self.assertEqual(len(self.cmds["set_repair"]["payload_format"]), 8)
        self.assertEqual(len(hc.reflow_labels()), 8)
        self.assertEqual(len(hc.repair_labels()), 8)

    def test_no_stop_command_exists(self):
        """U1: the protocol has no stop/emergency-stop command; don't invent one."""
        self.assertFalse([n for n in self.cmds if "stop" in n or "abort" in n])


class TestRealtimeDecode(unittest.TestCase):
    def _payload(self, **kw):
        base = dict(current_temp=88, supply_power_w=140, output_power_w=11, target_temp=250,
                    channel_or_stage=0, mode=2, w2=0x04B2,
                    celsius=False, input_voltage_raw=278,
                    output_state_raw=0x02)
        base.update(kw)
        return hc.build_realtime_payload(**base)

    def test_temperature_comes_from_first_two_bytes(self):
        s = hc.parse_realtime(self._payload(current_temp=45))
        self.assertEqual(s.current_temp, 45)
        # payload layout: [0:2] temperature [2] rated [3:5] diagnostic [5] unknown [6] power [7:9] W1 [9:11] W2
        self.assertEqual(self._payload(current_temp=45)[:2], (45).to_bytes(2, "little"))

    def test_voltage_field_is_not_temperature(self):
        """[3:5] is the input voltage x0.1V, not a temperature (measured in phase G: 278 -> 27.8V, old supply 200 -> 20.0V)."""
        s = hc.parse_realtime(self._payload(current_temp=66, input_voltage_raw=278))
        self.assertEqual(s.current_temp, 66)
        self.assertEqual(s.input_voltage_raw, 278)
        self.assertAlmostEqual(s.input_voltage_v, 27.8, places=1)
        self.assertEqual(s.voltage_text, "27.8V")
        old = hc.parse_realtime(self._payload(current_temp=66, input_voltage_raw=200))
        self.assertEqual(old.voltage_text, "20.0V")
        self.assertEqual(old.current_temp, 66, "changing the voltage must not change the temperature")

    def test_negative_temperature(self):
        self.assertEqual(hc.parse_realtime(self._payload(current_temp=-20)).current_temp, -20)
        self.assertEqual(hc.parse_realtime(self._payload(current_temp=-1)).current_temp, -1)

    def test_mode_table_matches_manual(self):
        """1=reflow, 2=heating (the official APP's stateStr has these two swapped; we follow the manual)."""
        expected = {0: "Standby", 1: "Reflow", 2: "Heating", 3: "Settings", 4: "Repair", 8: "Home"}
        for mode, name in expected.items():
            self.assertEqual(hc.parse_realtime(self._payload(mode=mode)).mode_name, name,
                             f"mode={mode} name mismatch")
        self.assertEqual(hc.parse_realtime(self._payload(mode=5)).mode_name, "Unknown (5)")

    def test_slot_text_follows_mode(self):
        """slot_text depends on the mode; mode=1 must show PH/SK/RF/CL (guards against copying the APP's wrong table)."""
        reflow = ("PH Preheat", "SK Soak", "RF Reflow", "CL Cooling")
        for stage, name in enumerate(reflow):
            st = hc.parse_realtime(self._payload(mode=1, channel_or_stage=stage))
            self.assertEqual(st.slot_text, name)
            self.assertEqual(st.mode_name, "Reflow")
        # regression guard: mode=1 must never show T1..T4
        self.assertNotIn("T1", hc.parse_realtime(
            self._payload(mode=1, channel_or_stage=0)).slot_text)
        for ch, name in enumerate(("T1", "T2", "T3")):
            self.assertEqual(hc.parse_realtime(
                self._payload(mode=2, channel_or_stage=ch)).slot_text, name)
        # T4 is the stop channel and must be marked as such in the UI (slot_name is still plain T4)
        t4 = hc.parse_realtime(self._payload(mode=2, channel_or_stage=3))
        self.assertEqual(t4.slot_text, "T4 (stop channel)")
        self.assertEqual(t4.slot_name, "T4")
        self.assertEqual(hc.parse_realtime(
            self._payload(mode=4, channel_or_stage=0)).slot_text, "Debond")
        self.assertEqual(hc.parse_realtime(
            self._payload(mode=4, channel_or_stage=2)).slot_text, "LAM")
        self.assertEqual(hc.parse_realtime(
            self._payload(mode=4, channel_or_stage=3)).slot_text, "Reballing")

    def test_repair_group_names_confirmed(self):
        """U4 closed: the user confirmed on the device panel that the 4 groups are Debond/Delam/LAM/Reballing."""
        self.assertEqual(hc.repair_groups(),
                         ("Debond", "Delam", "LAM", "Reballing"))
        self.assertEqual(hc.repair_labels()[4], ("LAM temp", "℃"))
        self.assertEqual(hc.repair_labels()[6], ("Reballing temp", "℃"))
        self.assertEqual(hc.slot_names(hc.MODE_REPAIR), hc.repair_groups())
        # mode=0/3/8: show the raw field value
        for mode in (0, 3, 8):
            self.assertEqual(hc.parse_realtime(
                self._payload(mode=mode, channel_or_stage=2)).slot_text, "Field value 2")

    def test_channel_is_slot_t1_t4(self):
        for ch, name in enumerate(("T1", "T2", "T3", "T4")):
            self.assertEqual(hc.parse_realtime(
                self._payload(channel_or_stage=ch)).slot_name, name)

    def test_target_temp_masked_to_10_bits(self):
        s = hc.parse_realtime(self._payload(target_temp=1023, channel_or_stage=2, mode=2))
        self.assertEqual((s.target_temp, s.channel_or_stage, s.mode), (1023, 2, 2))

    def test_power_fields_are_watts(self):
        """Confirmed in phase G: [6] output power W, [2] supply power W, % = output/supply (matches the phone's 9%)."""
        s = hc.parse_realtime(self._payload(output_power_w=11, supply_power_w=140))
        self.assertEqual((s.output_power_w, s.supply_power_w), (11, 140))
        self.assertAlmostEqual(s.power_percent, 7.857, places=2)
        self.assertEqual(s.power_percent_text, "7.9%")
        self.assertEqual(s.power_text, "11W (7.9%)")
        self.assertEqual(s.supply_text, "140W")
        self.assertNotIn("unit unknown", s.power_text)
        # before the power supply was swapped: 6/65 = 9% (what the phone's top bar showed)
        old = hc.parse_realtime(self._payload(output_power_w=6, supply_power_w=65))
        self.assertEqual(old.power_percent_text, "9.2%")
        self.assertEqual(hc.parse_realtime(self._payload(supply_power_w=0)).power_percent, 0.0)

    def test_stop_by_channel_frame_bytes(self):
        """Default stop path = 0x05 [3] selects T4 (T4 is the hidden fourth channel, preset fixed at 0℃).

        Frame bytes AF 09 02 05 01 03 3D match the A1 JSON's "start T4" example byte for byte;
        LRC by hand = (256 - (0xAF+0x09+0x02+0x05+0x01+0x03 = 195)) & 0xFF = 0x3D.
        """
        self.assertEqual(framing.to_hex(hc.frame_stop_by_channel()),
                         "AF 09 02 05 01 03 3D")
        self.assertEqual(hc.STOP_CHANNEL, 3)
        frame = framing.parse_frame(hc.frame_stop_by_channel())
        self.assertEqual(frame.cmd, hc.CMD_SET_PREHEAT)
        self.assertEqual(frame.payload, bytes((hc.STOP_CHANNEL,)))

    def test_stop_by_channel_matches_json_example(self):
        """Matches the A1 protocol JSON's set_preheat channel=3 example (shows that 3F was a typo)."""
        self.assertEqual(hc.frame_stop_by_channel(), hc.frame_set_preheat(3))
        self.assertEqual(framing.compute_lrc(bytes.fromhex("AF0902050103")), 0x3D)

    def test_stop_by_target_is_the_backup_path(self):
        self.assertEqual(framing.to_hex(hc.frame_stop_by_target()),
                         "AF 09 02 03 03 04 00 00 3C")
        self.assertEqual(hc.frame_stop_by_target(),
                         hc.frame_set_thermostat(hc.TARGET_INDEX, 0))
        self.assertEqual(hc.STOP_TARGET_TEMP, 0)

    def test_two_stop_paths_are_distinct(self):
        self.assertNotEqual(hc.frame_stop_by_channel(), hc.frame_stop_by_target())

    def test_no_dedicated_stop_command(self):
        """No separate stop command: stopping is done with 0x05 [3] (T4) or a value via 0x03 index=4."""
        self.assertIsNone(hc.COMMAND_NAMES.get(0x0D))
        self.assertFalse(any("stop" in hc.command_name(cmd).lower() for cmd in hc.COMMAND_NAMES))

    def test_timer_is_64_base_packed(self):
        """Settled in phase N: W2 is MM:SS **packed in base 64** (64 units per minute), not seconds.

        Decisive anchors: set 25 min -> W2=1600=25x64 -> 25:00; 20 min -> 1280=20x64 -> 20:00.
        """
        cases = {1600: "25:00", 1536: "24:00", 1280: "20:00", 1229: "19:13",
                 1832: "28:40", 0x29BF: "OFF", 0x03FF: "OFF", 0: "00:00"}
        for word, text in cases.items():
            st = hc.parse_realtime(self._payload(w2=word))
            self.assertEqual(st.timer_text, text, f"W2={word}")

    def test_timer_label_follows_mode(self):
        """Same W2: reflow/heating/repair -> heating time; standby/settings/home -> sleep countdown."""
        for mode in (1, 2, 4):
            self.assertEqual(hc.parse_realtime(self._payload(mode=mode)).timer_label,
                             "Heating time", f"mode={mode}")
        for mode in (0, 3, 8):
            self.assertEqual(hc.parse_realtime(self._payload(mode=mode)).timer_label,
                             "Sleep countdown", f"mode={mode}")
        self.assertEqual(hc.parse_realtime(self._payload(mode=5)).timer_label, "Timer")

    def test_timer_value_independent_of_label(self):
        """The label changes, the conversion doesn't (user reported ±1 min or so; the formula isn't touched this round)."""
        for mode in (0, 1, 2, 3, 4, 8):
            self.assertEqual(hc.parse_realtime(
                self._payload(mode=mode, w2=1229)).timer_text, "19:13")

    def test_power_percent_from_supply(self):
        """44/45 ≈ 97% (the UI percentage bar uses the same calculation)."""
        st = hc.parse_realtime(self._payload(output_power_w=44, supply_power_w=45))
        self.assertAlmostEqual(st.power_percent, 97.78, places=2)
        self.assertEqual(st.power_percent_text, "97.8%")

    def test_ss_over_60_is_the_off_sentinel(self):
        """SS >= 60 means OFF: 0x29BF's SS=63 is judged by exactly this (the official APP does the same)."""
        self.assertEqual(hc.format_timer(0x29BF), "OFF")     # SS=63
        self.assertEqual(hc.format_timer(0x03FF), "OFF")     # MM=15, SS=63
        self.assertEqual(hc.format_timer(0x03FE), "OFF")       # SS=62 also counts as off
        self.assertEqual(hc.format_timer((15 << 6) | 60), "OFF")  # SS=60 boundary
        self.assertEqual(hc.format_timer((15 << 6) | 59), "15:59")  # largest displayable second
        # This constant now lives in proto_const.Proto; the documented value is for reference only (0x29BF comes from real-device measurement)
        self.assertEqual(Proto.TIMER_OFF_SENTINEL, 0x29BF)
        self.assertEqual(hc.TIMER_OFF_SENTINEL, Proto.TIMER_OFF_SENTINEL)
        self.assertFalse(hasattr(hc, "TIMER_MAX_SECONDS"), "7200 is no longer used as a limit")
        self.assertFalse(hasattr(hc, "TIMER_HINT"), "the \"about 1 minute extra\" hint is gone")

    def test_timer_packed_property_is_raw_w2(self):
        """The field is named timer_packed: it is a packed value, not seconds."""
        st = hc.parse_realtime(self._payload(w2=1229))
        self.assertEqual(st.timer_packed, 1229)
        self.assertEqual(st.w2, 1229)
        self.assertFalse(hasattr(st, "timer_seconds"), "should no longer be called timer_seconds")
        self.assertEqual(hc.format_timer(1229), "19:13")

    def test_official_app_64_base_split_is_the_correct_one(self):
        """Reversal (phase N): the official APP's base-64 bit fields are right; 1229 **must** show 19:13.

        The former "base 60 as seconds" implementation gave 20:29, which was wrong (off by 1 minute every 64 minutes).
        """
        st = hc.parse_realtime(self._payload(w2=1229))
        self.assertEqual(st.timer_text, "19:13")
        self.assertIn("19:13", st.summary())
        self.assertNotIn("20:29", st.summary())
        # bit-field values agree with what is displayed
        self.assertEqual((st.w2_low6, st.w2_next7), (1229 & 0x3F, (1229 >> 6) & 0x7F))
        # two exact anchors: set value = minutes x 64
        self.assertEqual(25 * 64, 1600)
        self.assertEqual(20 * 64, 1280)

    def test_w2_raw_kept_for_diagnostics(self):
        st = hc.parse_realtime(self._payload(w2=0x29BF))
        self.assertEqual(st.w2, 0x29BF)
        self.assertEqual(st.w2_text, "W2=0x29BF")
        self.assertEqual(st.w2_low6, 0x3F)          # 63 -> triggers the OFF sentinel
        self.assertEqual(st.w2_next7, 0x26)         # 38
        self.assertIn("Heating time OFF", st.summary())     # mode=2 -> the label is "Heating time"
        self.assertIn("W2=0x29BF", st.summary())


    def test_unit_always_celsius_bit_is_diagnostic(self):
        # with w2=None the word is assembled from bits, so bit14 can be tested on its own
        s = hc.parse_realtime(self._payload(w2=None, celsius=False))
        self.assertFalse(s.celsius_bit)
        self.assertEqual(s.unit, "℃")
        s2 = hc.parse_realtime(self._payload(w2=None, celsius=True))
        self.assertTrue(s2.celsius_bit)
        self.assertEqual(s2.unit, "℃")

    def test_output_state_kept_for_diagnostics(self):
        self.assertEqual(
            hc.parse_realtime(self._payload(output_state_raw=0x02)).output_state_raw, 0x02)

    def test_short_payload_returns_none(self):
        self.assertIsNone(hc.parse_realtime(b"\x00" * 10))
        self.assertIsNotNone(hc.parse_realtime(b"\x00" * 11))

    def test_summary_has_measured_fields(self):
        text = hc.parse_realtime(self._payload()).summary()
        self.assertIn("88", text)
        self.assertIn("250", text)
        self.assertIn("Heating", text)
        self.assertIn("W2=0x", text)

class TestOutputState(unittest.TestCase):
    def payload(self, **kw):
        base = dict(current_temp=25, supply_power_w=140, output_power_w=0, target_temp=0,
                    channel_or_stage=0, mode=0, w2=None,     # None: assemble w2 from the bit groups
                    celsius=False, input_voltage_raw=278,
                    output_state_raw=0x00)
        base.update(kw)
        return hc.build_realtime_payload(**base)

    def test_output_state_byte(self):
        """Output state text is normalised by the "not heating" rule (phase V).

        Measured: the device reports [5] as 0x02 even in the standby/settings screens, so the main-screen text can't rely on [5] alone:
        not heating (mode 0/3/8 or [5]==0x00) always shows "Standby"; while heating it is split by mode.
        The raw [5] is still kept in output_state_raw (the diagnostics page shows the raw value).
        """
        # mode=0 (standby): shows standby even with [5]=0x02
        self.assertEqual(hc.parse_realtime(self.payload(output_state_raw=0x02)).output_state_text,
                         "Standby")
        self.assertEqual(hc.parse_realtime(self.payload(output_state_raw=0x00)).output_state_text,
                         "Standby")
        # only while heating (mode=2) does it show heating; reflow/repair are split by mode
        self.assertEqual(hc.parse_realtime(self.payload(
            mode=hc.MODE_HEATING, output_state_raw=0x02)).output_state_text,
            "Heating running")
        self.assertEqual(hc.parse_realtime(self.payload(
            mode=hc.MODE_REFLOW, output_state_raw=0x02)).output_state_text,
            "Reflow running")
        self.assertEqual(hc.parse_realtime(self.payload(
            mode=hc.MODE_REPAIR, output_state_raw=0x02)).output_state_text,
            "Repair running")
        # the raw [5] value can still be looked up
        self.assertEqual(hc.parse_realtime(self.payload(output_state_raw=0x07)).output_state_raw,
                         0x07)

    def test_output_state_raw_kept(self):
        self.assertEqual(hc.parse_realtime(self.payload(output_state_raw=0x02)).output_state_raw,
                         0x02)

    def test_no_fan_field_is_derived_from_w2(self):
        """Phase K conclusion: the status frame has no fan information; no fan field may be derived from W2 again.

        How it was disproved: the only samples with bit13=1 were all W2=0x29BF (the "heating timeout not enabled" sentinel), whose bit 13 is set;
        in the hold/heat/recover states (0x04C5 / 0x04C3 / 0x04C1) bit13 is always 0, while the fan was definitely running.
        """
        st = hc.parse_realtime(self.payload())
        self.assertFalse(hasattr(st, "fan_on"), "there must be no derived fan_on field")
        self.assertFalse(hasattr(st, "fan_text"), "there must be no derived fan_text field")
        for word in (0x29BF, 0x04C3, 0x04C5, 0x2000):
            parsed = hc.parse_realtime(self.payload(w2=word))
            self.assertFalse(hasattr(parsed, "fan_on"))
            self.assertNotIn("fan", parsed.summary().lower())
            self.assertNotIn("fan", repr(parsed).lower())
        # bit13 set still produces no fan meaning
        with_bit13 = hc.parse_realtime(self.payload(w2=0x2000))
        without = hc.parse_realtime(self.payload(w2=0x0000))
        self.assertEqual(set(vars(with_bit13)), set(vars(without)))


class TestNameAndGuards(unittest.TestCase):
    def test_decode_name_strips_nulls(self):
        self.assertEqual(hc.decode_name(b"HP20\x00\x00\x00"), "HP20")
        self.assertEqual(hc.decode_name(b"\x00" * 20), "")

    def test_set_name_pads_to_20(self):
        frame = framing.parse_frame(hc.frame_set_name("HP20"))
        self.assertEqual(frame.payload, b"HP20" + b"\x00" * 16)
        self.assertEqual(frame.raw[4], 20)

    def test_set_name_truncates(self):
        frame = framing.parse_frame(hc.frame_set_name("A" * 30))
        self.assertEqual(len(frame.payload), hc.NAME_LEN)

    def test_set_thermostat_index_bounds(self):
        with self.assertRaises(ValueError):
            hc.frame_set_thermostat(5, 100)
        with self.assertRaises(ValueError):
            hc.frame_set_thermostat(-1, 100)

    def test_set_preheat_channel_bounds(self):
        with self.assertRaises(ValueError):
            hc.frame_set_preheat(4)

    def test_set_reflow_requires_8(self):
        with self.assertRaises(ValueError):
            hc.frame_set_reflow([1, 2, 3])


if __name__ == "__main__":
    unittest.main()