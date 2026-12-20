"""S2 request/reply timing: a late reply must never stand in for the current request.

Protocol frames have no sequence number; the only pairing key is the 1-byte cmd. Before the fix `_drop_inbox(cmd)` ran
**before** the write, and `_await_response` ended with an unconditional `return self._take(cmd)`: after the previous request
timed out, its late reply landed in the inbox after this write and was returned as "this reply". With 0.125s polling and
the real device's 0.7-1.5s delayed replies, the UI always showed the previous temperature (data systematically one step behind).
"""
import time
import unittest

import framing
import hp20_commands as hc
from hp20_device import Hp20Device
from transport import Transport


class ScriptedTransport(Transport):
    """Delivers scripted replies by write call number, reproducing the "late reply" timing exactly."""

    def __init__(self) -> None:
        super().__init__()
        self.script: list[list[bytes]] = []    # frames delivered after the Nth write
        self.writes: list[bytes] = []
        self._connected = True

    @property
    def is_connected(self) -> bool:
        return self._connected

    async def write(self, data: bytes) -> None:
        self.writes.append(bytes(data))
        for frame in (self.script.pop(0) if self.script else []):
            cb = self.on_data
            if cb is not None:
                cb(frame)

    async def scan(self, timeout: float = 1.0):
        return []

    async def connect(self, target=None, timeout: float = 5.0) -> None:
        self._connected = True

    async def disconnect(self) -> None:
        self._connected = False


def presets_frame(values) -> bytes:
    return hc.response_frame(hc.CMD_GET_THERMOSTAT, hc.pack_u16(list(values)))


class PairingCase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.transport = ScriptedTransport()
        self.device = Hp20Device(self.transport, timeout=0.12, tick=0.005,
                                 write_gap=0.0, poll_interval=30.0)
        self.device.transport.on_data = self.device._on_data     # skip open(), test the transaction only
        self.logs: list[str] = []
        self.device.on_system = self.logs.append

    async def asyncTearDown(self):
        await self.device.close()


class TestLateReplyIsDiscarded(PairingCase):
    async def test_late_reply_does_not_stand_in_for_current_request(self):
        """The reply to the previous (timed-out) request arrives after this write: it must be dropped and this request's real reply returned."""
        self.transport.script = [
            [],                                     # ① request A: deliberately no reply -> timeout
            [presets_frame([111, 222, 333, 444]),   # ② request B: A's late reply lands first
             presets_frame([10, 20, 30, 40])],      #    then B's own reply lands
        ]
        self.assertIsNone(await self.device.read_presets(), "the first one should time out")
        self.assertEqual(self.device.stats.timeouts, 1)
        second = await self.device.read_presets()
        self.assertEqual(second, [10, 20, 30, 40],
                         "a late reply was taken as this result; the data would always be one step behind")
        self.assertEqual(self.device.stats.stale_replies, 1)
        self.assertTrue(any("late reply" in line for line in self.logs))

    async def test_credit_is_one_shot_and_self_heals(self):
        """The debt covers one frame only: after dropping the late reply, the next request is back to normal at once."""
        self.transport.script = [
            [],
            [presets_frame([111, 222, 333, 444]), presets_frame([10, 20, 30, 40])],
            [presets_frame([70, 80, 90, 100])],
        ]
        self.assertIsNone(await self.device.read_presets())
        self.assertEqual(await self.device.read_presets(), [10, 20, 30, 40])
        self.assertEqual(await self.device.read_presets(), [70, 80, 90, 100])
        self.assertEqual(self.device.stats.stale_replies, 1)

    async def test_expired_credit_does_not_eat_genuine_reply(self):
        """When the debt expires (that reply was probably really lost), this request's real reply must not be eaten."""
        self.device._stale[hc.CMD_GET_THERMOSTAT] = time.monotonic() - 1.0
        self.transport.script = [[presets_frame([10, 20, 30, 40])]]
        self.assertEqual(await self.device.read_presets(), [10, 20, 30, 40])
        self.assertEqual(self.device.stats.stale_replies, 0)
        self.assertNotIn(hc.CMD_GET_THERMOSTAT, self.device._stale)


class TestNormalPairingUnchanged(PairingCase):
    async def test_reply_delivered_during_write_is_accepted(self):
        """The simulated device replies inside write(); such a legitimate reply must be accepted."""
        self.transport.script = [[presets_frame([200, 250, 300, 350])]]
        self.assertEqual(await self.device.read_presets(), [200, 250, 300, 350])
        self.assertEqual(self.device.stats.stale_replies, 0)

    async def test_stale_leftover_before_write_is_cleaned(self):
        """Stale frames with the same cmd already in the inbox before the write must still be cleared."""
        self.device._on_data(presets_frame([9, 9, 9, 9]))
        self.transport.script = [[presets_frame([10, 20, 30, 40])]]
        self.assertEqual(await self.device.read_presets(), [10, 20, 30, 40])

    async def test_pairing_by_cmd_survives_foreign_header(self):
        """Real-device replies have device header FF FF; pairing compares only cmd (existing behaviour must not regress)."""
        self.transport.script = [[hc.response_frame(hc.CMD_GET_THERMOSTAT,
                                                    hc.pack_u16([1, 2, 3, 4]),
                                                    dev_id=0xFF, family=0xFF)]]
        self.assertEqual(await self.device.read_presets(), [1, 2, 3, 4])


if __name__ == "__main__":
    unittest.main()
