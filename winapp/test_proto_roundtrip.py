"""Phase 3 acceptance: "encoding" and "decoding" of each protocol layout must share one implementation (round-trip tests).

The 0x03 [index]+i16le layout used to have 3 implementations (the unused frame_* in hp20_commands,
hand-built in hp20_device, hand-unpacked struct in sim_device); change one but not the others and you get "right frame, wrong parse",
while the simulator still fooled the tests. Now encoding only goes through hc.frame_* and decoding only through hc.parse_set_thermostat /
hc.unpack_* / hc.parse_realtime; the round-trip tests below pin them together.
"""
import unittest

import framing
import hp20_commands as hc
from sim_device import Hp20SimCore


class TestThermostatLayoutRoundTrip(unittest.TestCase):
    """0x03 = [index] + i16le: whatever frame_set_thermostat encodes must parse back."""

    def test_round_trip_all_indices_and_temps(self):
        for index in range(5):                      # 0..3 = T1..T4, 4 = T5 target
            for temp in (-20, -1, 0, 60, 180, 250, 300):
                payload = framing.parse_frame(hc.frame_set_thermostat(index, temp)).payload
                self.assertEqual(hc.parse_set_thermostat(payload), (index, temp),
                                 f"index={index} temp={temp}")

    def test_short_payload_returns_none(self):
        self.assertIsNone(hc.parse_set_thermostat(b""))
        self.assertIsNone(hc.parse_set_thermostat(b"\x04"))
        self.assertIsNone(hc.parse_set_thermostat(b"\x04\x00"))

    def test_sim_decodes_thermostat_with_same_layout(self):
        """The simulated device must use the same decoder: after 0x03 index=4 its t5 must follow."""
        core = Hp20SimCore()
        core.handle(framing.parse_frame(hc.frame_set_thermostat(hc.TARGET_INDEX, 120)))
        self.assertEqual(core.t5, 120)
        core.handle(framing.parse_frame(hc.frame_set_thermostat(1, 200)))
        self.assertEqual(core.presets[1], 200)


class TestSimStatusPayloadRoundTrip(unittest.TestCase):
    """Frames built by sim with hc.build_realtime_payload must decode unchanged with hc.parse_realtime."""

    def test_status_payload_parses_back(self):
        core = Hp20SimCore()
        core.temp = 61.4
        core.heating = True
        core.goal = 60.0
        core.channel = 1
        core.mode = hc.MODE_HEATING
        core.output_power_w = 45
        core.timer_left = 1229.0
        payload = core.status_payload()
        self.assertEqual(len(payload), 11, "the status frame payload must be 11 bytes")
        st = hc.parse_realtime(payload)
        self.assertIsNotNone(st)
        self.assertEqual(st.current_temp, 61)
        self.assertEqual(st.target_temp, 60)
        self.assertEqual(st.channel_or_stage, 1)
        self.assertEqual(st.mode, hc.MODE_HEATING)
        self.assertEqual(st.mode_name, "Heating")
        self.assertEqual(st.output_power_w, 45)
        self.assertEqual(st.supply_power_w, core.SUPPLY_POWER_W)
        self.assertEqual(st.input_voltage_raw, core.INPUT_VOLTAGE_RAW)
        self.assertEqual(st.w2, 1229)
        self.assertEqual(st.timer_text, "19:13")

    def test_idle_status_uses_timer_sentinel(self):
        """With the timer off, the protocol sentinel is used (single source: Proto.TIMER_OFF_SENTINEL)."""
        core = Hp20SimCore()
        core.heating = False
        core.timer_left = None
        st = hc.parse_realtime(core.status_payload())
        self.assertEqual(st.w2, hc.TIMER_OFF_SENTINEL)
        self.assertEqual(st.timer_text, "OFF")
        self.assertEqual(st.mode, hc.MODE_IDLE)

    def test_sim_8x_u16_payloads_use_protocol_packers(self):
        """The 8×u16 of 0x06/0x0B reuse hc.pack_u16/unpack_u16: what goes in must come back out."""
        core = Hp20SimCore()
        curve = [150, 120, 180, 90, 260, 60, 80, 300]
        core.handle(framing.parse_frame(hc.frame_set_reflow(curve)))
        self.assertEqual(core.reflow, curve)
        self.assertEqual(hc.unpack_u16(hc.pack_u16(curve), 8), curve)


class TestProtoIsSingleSource(unittest.TestCase):
    """Constants live in one place only: every other module's values must equal the definitions in Proto."""

    def test_framing_derives_from_proto(self):
        import framing
        from proto_const import Proto
        self.assertEqual(framing.REQ_HEADER, Proto.REQ_HEADER)
        self.assertEqual(framing.RESP_HEADER, Proto.RESP_HEADER)
        self.assertEqual(framing.MIN_FRAME_LEN, Proto.MIN_FRAME_LEN)
        self.assertEqual(framing.MAX_PAYLOAD, Proto.MAX_PAYLOAD)

    def test_hp20_commands_derives_from_proto(self):
        from proto_const import Proto
        self.assertEqual(hc.DEV_ID, Proto.DEV_ID)
        self.assertEqual(hc.FAMILY, Proto.FAMILY)
        self.assertEqual(hc.DEV_HEADER, Proto.DEV_HEADER)
        self.assertEqual(hc.IDENT_PAYLOAD, Proto.IDENT_PAYLOAD)
        self.assertEqual(hc.ACK_MIN_PAYLOAD, Proto.ACK_MIN_PAYLOAD)
        self.assertEqual(hc.PROTOCOL_TIMEOUT_S, Proto.PROTOCOL_TIMEOUT_S)
        self.assertEqual(hc.RESPONSE_TIMEOUT_S, Proto.RESPONSE_TIMEOUT_S)
        self.assertEqual(hc.POLL_INTERVAL_S, Proto.POLL_INTERVAL_S)
        self.assertEqual(hc.TIMEOUT_TICK_S, Proto.TIMEOUT_TICK_S)
        self.assertEqual(hc.WRITE_GAP_S, Proto.WRITE_GAP_S)
        self.assertEqual(hc.POST_CONNECT_DELAY_S, Proto.POST_CONNECT_DELAY_S)
        self.assertEqual(hc.RECONNECT_BACKOFF_S, Proto.RECONNECT_BACKOFF_S)
        self.assertEqual(hc.RECONNECT_MAX_ATTEMPTS, Proto.RECONNECT_MAX_ATTEMPTS)
        self.assertEqual(hc.NAME_LEN, Proto.NAME_LEN)
        self.assertEqual(hc.TIMER_OFF_SENTINEL, Proto.TIMER_OFF_SENTINEL)

    def test_sim_sentinel_is_not_a_second_copy(self):
        from sim_device import Hp20SimCore
        self.assertEqual(Hp20SimCore.W2_RAW, hc.TIMER_OFF_SENTINEL)


if __name__ == "__main__":
    unittest.main()
