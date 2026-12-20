"""P0-B BLE client leak: failures must roll back, and shutdown must go through one path.

Before the fix: in `_open_client`, an exception in connect / characteristic picking / start_notify was never rolled back;
`disconnect()` only set _client to None (no stop_notify, notify/write characteristics not cleared);
`_on_disconnected()` cleared nothing. On the real device: with RECONNECT_MAX_ATTEMPTS=4, every failed backoff reconnect
created a new BleakClient over the old one, leaving GATT handles in the Windows BLE stack:
"the first connect works, then it gets harder and harder to connect, until the app is restarted".
"""
import unittest
from unittest import mock

import transport as transport_mod
from transport import BleTransport, TransportError
from test_transport import REAL_HP20, FakeClient as _CharOnlyClient, FakeServices


class FakeBleakClient:
    """Scriptable BleakClient stand-in: records the order of connect/stop_notify/disconnect."""

    instances: list["FakeBleakClient"] = []
    fail_connect = False
    fail_notify = False
    chars = REAL_HP20

    def __init__(self, target, disconnected_callback=None, timeout=None):
        self.target = target
        self.disconnected_callback = disconnected_callback
        self.timeout = timeout
        self.services = FakeServices(list(self.chars))
        self.connected = False
        self.ever_connected = False
        self.disconnect_calls = 0
        self.calls: list[str] = []
        FakeBleakClient.instances.append(self)

    @property
    def is_connected(self) -> bool:
        return self.connected

    async def connect(self) -> None:
        self.calls.append("connect")
        if FakeBleakClient.fail_connect:
            raise RuntimeError("connect failed (simulated)")
        self.connected = True
        self.ever_connected = True

    async def start_notify(self, char, handler) -> None:
        self.calls.append("start_notify")
        if FakeBleakClient.fail_notify:
            raise RuntimeError("start_notify failed (simulated)")

    async def stop_notify(self, char) -> None:
        self.calls.append("stop_notify")

    async def disconnect(self) -> None:
        self.calls.append("disconnect")
        self.disconnect_calls += 1
        self.connected = False


class BleCase(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        FakeBleakClient.instances = []
        FakeBleakClient.fail_connect = False
        FakeBleakClient.fail_notify = False
        self.transport = BleTransport()
        self.logs: list[str] = []
        self.transport.on_system = self.logs.append
        self._patch = mock.patch.object(transport_mod, "BleakClient", FakeBleakClient)
        self._patch.start()

    def tearDown(self):
        self._patch.stop()

    def assertRefsCleared(self):
        self.assertIsNone(self.transport._client, "_client not cleared")
        self.assertIsNone(self.transport._notify_char, "_notify_char not cleared")
        self.assertIsNone(self.transport._write_char, "_write_char not cleared")
        self.assertEqual(self.transport.char_summary, [], "characteristic table not cleared")

    def leaked(self) -> list[FakeBleakClient]:
        """Truly leaked clients: connected at some point but never disconnected."""
        return [c for c in FakeBleakClient.instances
                if c.ever_connected and c.disconnect_calls == 0]


class TestCleanup(BleCase):
    async def test_cleanup_stops_notify_then_disconnects(self):
        await self.transport.connect("AA:BB:CC:DD:EE:FF", timeout=1.0)
        client = FakeBleakClient.instances[-1]
        self.assertTrue(client.connected)
        await self.transport.disconnect()
        self.assertEqual([c for c in client.calls if c in ("stop_notify", "disconnect")],
                         ["stop_notify", "disconnect"], "notifications must be stopped before disconnecting")
        self.assertRefsCleared()
        self.assertEqual(self.leaked(), [])

    async def test_cleanup_is_idempotent(self):
        await self.transport.disconnect()          # does nothing when there is no client
        self.assertRefsCleared()
        await self.transport.connect("AA:BB:CC:DD:EE:FF", timeout=1.0)
        await self.transport.disconnect()
        await self.transport.disconnect()          # a second call must not raise
        self.assertRefsCleared()

    async def test_on_disconnected_clears_refs(self):
        await self.transport.connect("AA:BB:CC:DD:EE:FF", timeout=1.0)
        self.assertIsNotNone(self.transport._notify_char)
        reasons: list[str] = []
        self.transport.on_disconnect = reasons.append
        FakeBleakClient.instances[-1].disconnected_callback(FakeBleakClient.instances[-1])
        self.assertRefsCleared()
        self.assertEqual(reasons, ["Link lost"])
        self.assertFalse(self.transport.is_connected)


class TestOpenClientRollback(BleCase):
    async def test_start_notify_failure_rolls_back(self):
        FakeBleakClient.fail_notify = True
        with self.assertRaises(RuntimeError):
            await self.transport.connect("AA:BB:CC:DD:EE:FF", timeout=1.0)
        client = FakeBleakClient.instances[-1]
        self.assertIn("stop_notify", client.calls, "subscribed notifications must be stopped first")
        self.assertEqual(client.disconnect_calls, 1, "a connected link must be disconnected")
        self.assertRefsCleared()
        self.assertEqual(self.leaked(), [])

    async def test_resolve_chars_failure_rolls_back(self):
        FakeBleakClient.chars = [REAL_HP20[2]]      # only a write characteristic, no notify
        try:
            with self.assertRaises(TransportError):
                await self.transport.connect("AA:BB:CC:DD:EE:FF", timeout=1.0)
        finally:
            FakeBleakClient.chars = REAL_HP20
        client = FakeBleakClient.instances[-1]
        self.assertEqual(client.disconnect_calls, 1)
        self.assertRefsCleared()
        self.assertEqual(self.leaked(), [])

    async def test_connect_failure_leaves_refs_empty(self):
        FakeBleakClient.fail_connect = True
        with self.assertRaises(RuntimeError):
            await self.transport.connect("AA:BB:CC:DD:EE:FF", timeout=1.0)
        self.assertRefsCleared()
        self.assertEqual(self.leaked(), [])
        self.assertFalse(self.transport.is_connected)

    async def test_four_failures_do_not_accumulate_clients(self):
        """4 failures in a row (the real backoff reconnect count) must not leave any live client behind."""
        FakeBleakClient.fail_notify = True
        for _ in range(4):
            with self.assertRaises(RuntimeError):
                await self.transport.connect("AA:BB:CC:DD:EE:FF", timeout=1.0)
            self.assertRefsCleared()
        self.assertEqual(len(FakeBleakClient.instances), 4)
        self.assertEqual(self.leaked(), [], "a client still not disconnected after failures = leak")
        self.assertTrue(all(c.disconnect_calls == 1 for c in FakeBleakClient.instances))

    async def test_reopen_after_failure_succeeds(self):
        FakeBleakClient.fail_notify = True
        with self.assertRaises(RuntimeError):
            await self.transport.connect("AA:BB:CC:DD:EE:FF", timeout=1.0)
        FakeBleakClient.fail_notify = False
        await self.transport.connect("AA:BB:CC:DD:EE:FF", timeout=1.0)
        self.assertTrue(self.transport.is_connected)
        failed = FakeBleakClient.instances[0]
        self.assertEqual(failed.disconnect_calls, 1, "the failed attempt must be rolled back")
        await self.transport.disconnect()
        self.assertEqual(self.leaked(), [], "no client may remain after disconnecting")


if __name__ == "__main__":
    unittest.main()
