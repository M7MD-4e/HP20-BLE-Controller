"""P0-C false connect success: failed identification / identified as non-HP20 must not count as CONNECTED.

Three places before the fix: `device.open()` returned normally when identification failed (so the layer above showed green); once `_blocked`
was set, neither open() nor close() reset it (connect to the wrong device once, then the real one "shows identified, but every command is silently dropped");
with no address or name it connected straight to `found[0]`, i.e. whichever BLE device had the strongest RSSI.
"""
import unittest

import hp20_commands as hc
from connection import (STATE_CONNECTED, STATE_FAILED, EVT_CONNECT_OK,
                        ConnectionManager, pick_unique_candidate)
from hp20_device import Hp20Device
from test_device import FakeTransport
from transport import ScanResult

EL15 = bytes((0x07, 0x03))          # device header 0x0307 -> not HP20
HP20 = bytes((hc.DEV_ID, hc.FAMILY))


class TestPickUniqueCandidate(unittest.TestCase):
    """Pure function: with no address/name only a "single candidate" is accepted."""

    def make(self, n):
        return [ScanResult(f"AA:BB:CC:DD:EE:{i:02X}", f"dev{i}", -40 - i, "ble")
                for i in range(n)]

    def test_no_candidate(self):
        self.assertIsNone(pick_unique_candidate([]))
        self.assertIsNone(pick_unique_candidate(None))

    def test_exactly_one_candidate_is_unambiguous(self):
        found = self.make(1)
        self.assertIs(pick_unique_candidate(found), found[0])

    def test_multiple_candidates_are_not_auto_picked(self):
        """It used to return found[0] (the strongest-RSSI device of any kind): that's how the wrong device got connected."""
        self.assertIsNone(pick_unique_candidate(self.make(2)))
        self.assertIsNone(pick_unique_candidate(self.make(5)))


class DeviceOpenCase(unittest.IsolatedAsyncioTestCase):
    identify_payload = HP20

    async def asyncSetUp(self):
        self.transport = FakeTransport()
        self.transport.identify_payload = self.identify_payload
        self.device = Hp20Device(self.transport, timeout=0.3, tick=0.005,
                                 write_gap=0.0, poll_interval=30.0, handshake_delay=0.0)
        self.logs: list[str] = []
        self.device.on_system = self.logs.append
        await self.transport.connect()

    async def asyncTearDown(self):
        await self.device.close()


class TestOpenReturnsVerdict(DeviceOpenCase):
    async def test_hp20_opens_true(self):
        self.assertTrue(await self.device.open())
        self.assertTrue(self.device.polling)

    async def test_not_hp20_opens_false(self):
        self.transport.identify_payload = EL15
        self.assertFalse(await self.device.open(), "a non-HP20 must not return success")
        self.assertEqual(self.device.open_failure, "not_hp20")
        self.assertFalse(self.device.polling, "polling must not start without a successful identification")

    async def test_no_reply_opens_false(self):
        self.transport.drop[hc.CMD_IDENTIFY] = 1
        self.assertFalse(await self.device.open(), "no identify reply must not return success")
        self.assertEqual(self.device.open_failure, "no_reply")
        self.assertFalse(self.device.identified)


class TestBlockedReset(DeviceOpenCase):
    async def test_wrong_device_then_real_device_recovers(self):
        """Wrong device first (EL15), then the right one (HP20): _blocked must reset and commands must really go out."""
        self.transport.identify_payload = EL15
        self.assertFalse(await self.device.open())
        self.assertTrue(self.device._blocked, "non-HP20 should stop sending commands")
        await self.device.close()

        self.transport.identify_payload = HP20
        self.assertTrue(await self.device.open(), "switching back to the real device must identify successfully again")
        self.assertFalse(self.device._blocked, "_blocked not reset -> commands would be silently dropped")
        self.assertIsNotNone(await self.device.read_presets(), "after the reset commands must go out")


class ManagerCase(unittest.IsolatedAsyncioTestCase):
    max_retries = 0

    async def asyncSetUp(self):
        self.transport = FakeTransport()
        self.device = Hp20Device(self.transport, timeout=0.3, tick=0.005, write_gap=0.0,
                                 poll_interval=30.0, handshake_delay=0.0)
        self.logs: list[str] = []
        self.device.on_system = self.logs.append
        self.manager = ConnectionManager(self.transport, self.device, scan_timeout=0.01,
                                        max_retries=self.max_retries, backoff=(0.01,))
        self.events = []
        self.manager.on_event = self.events.append

    async def asyncTearDown(self):
        self.manager.cancel()
        await self.device.close()

    def kinds(self):
        return [e.kind for e in self.events]


class TestConnectVerdict(ManagerCase):
    async def test_identify_no_reply_is_not_connected(self):
        # max_retries has a lower bound of 1 (first try + 1 retry), so every identify attempt must get no reply
        self.transport.drop[hc.CMD_IDENTIFY] = 9
        self.assertFalse(await self.manager.connect(), "no identify reply must count as a failed connect")
        self.assertEqual(self.manager.state, STATE_FAILED)
        self.assertNotIn(EVT_CONNECT_OK, self.kinds(), "no green-light event may be sent")
        self.assertTrue(any("not identified as an HP20" in e.detail for e in self.events))

    async def test_non_hp20_is_not_connected(self):
        self.transport.identify_payload = EL15
        self.assertFalse(await self.manager.connect(), "a non-HP20 must count as a failed connect")
        self.assertEqual(self.manager.state, STATE_FAILED)
        self.assertNotIn(EVT_CONNECT_OK, self.kinds())
        self.assertTrue(any("not identified as an HP20" in e.detail for e in self.events))

    async def test_recovers_after_wrong_device(self):
        """Wrong device first, then the right one: the second must succeed and commands must go out (_blocked reset)."""
        self.transport.identify_payload = EL15
        self.assertFalse(await self.manager.connect())
        self.transport.identify_payload = HP20
        self.assertTrue(await self.manager.connect())
        self.assertEqual(self.manager.state, STATE_CONNECTED)
        self.assertFalse(self.device._blocked)
        self.assertIsNotNone(await self.device.read_presets())
        self.assertTrue(self.device.polling)


class TestNoBlindConnect(ManagerCase):
    async def test_two_candidates_are_not_auto_connected(self):
        """Two devices found and no address/name given: don't connect, let the user choose."""
        self.transport.scan_results_override = [
            ScanResult("AA:BB:CC:DD:EE:01", "HP20-A", -40, "ble"),
            ScanResult("AA:BB:CC:DD:EE:02", "HP20-B", -70, "ble"),
        ]
        self.assertFalse(await self.manager.connect())
        self.assertEqual(self.transport.connect_calls, 0, "must not connect blindly to either one")
        self.assertEqual(self.manager.state, STATE_FAILED)

    async def test_single_candidate_still_connects(self):
        """A single candidate (simulated device / only one advertiser) still auto-connects: --sim --smoke relies on it."""
        self.transport.scan_results_override = [
            ScanResult("AA:BB:CC:DD:EE:01", "HP20-A", -40, "ble")]
        self.assertTrue(await self.manager.connect())
        self.assertEqual(self.manager.state, STATE_CONNECTED)


if __name__ == "__main__":
    unittest.main()
