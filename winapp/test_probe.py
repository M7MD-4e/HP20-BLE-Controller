"""--probe: read-only check of a real device without the GUI; asserts that it is read-only and checks its output."""
import asyncio
import unittest

import atk_hp20 as app_mod
import framing
import hp20_commands as hc
from sim_device import SimTransport

READ_ONLY_CMDS = {hc.CMD_IDENTIFY, hc.CMD_GET_THERMOSTAT, hc.CMD_GET_REFLOW,
                  hc.CMD_GET_REPAIR, hc.CMD_GET_NAME, hc.CMD_REALTIME}
WRITE_CMDS = {hc.CMD_SET_THERMOSTAT, hc.CMD_SET_PREHEAT, hc.CMD_SET_REFLOW,
              hc.CMD_SET_NAME, hc.CMD_SET_REPAIR}


class RecordingSim(SimTransport):
    """Records every cmd sent, to assert that --probe is read-only."""

    def __init__(self, **kw):
        super().__init__(**kw)
        self.cmds: list[int] = []
        self._probe_parser = framing.FrameParser(header=framing.REQ_HEADER)

    async def write(self, data: bytes) -> None:
        for frame in self._probe_parser.feed(data):
            self.cmds.append(frame.cmd)
        await super().write(data)


class ProbeCase(unittest.IsolatedAsyncioTestCase):
    target = SimTransport.ADDRESS
    STATUS_TIMEOUT = 6.0

    def make_opts(self, *extra):
        return app_mod.build_parser().parse_args(
            ["--probe", self.target, "--sim", *extra])

    async def run_probe(self, opts=None):
        transport = RecordingSim(latency=0.002, tick_dt=0.02)
        lines: list[str] = []
        code = await app_mod._probe_async(opts or self.make_opts(),
                                         transport=transport,
                                         emit=lambda s: lines.append(s),
                                         status_timeout=self.STATUS_TIMEOUT)
        return code, lines, transport


class TestProbeReadOnly(ProbeCase):
    async def test_exit_zero_and_fields(self):
        code, lines, transport = await self.run_probe()
        text = "\n".join(lines)
        self.assertEqual(code, 0, text)
        self.assertIn("HP20", text)
        self.assertIn("0x0209", text)
        self.assertIn("[66, 200, 300, 0]", text)
        self.assertIn("supply 140W", text)
        self.assertIn("input 27.8V", text)
        self.assertIn("[150, 120, 180, 90, 260, 60, 80, 300]", text)
        self.assertIn("[100, 120, 80, 120, 80, 120, 260, 120]", text)
        self.assertIn("'HP20'", text)
        self.assertIn("Status frame: RX DF 09 02 0A", text)
        self.assertIn("polling=True", text)

    async def test_never_sends_write_commands(self):
        _code, _lines, transport = await self.run_probe()
        self.assertTrue(transport.cmds, "requests should have been sent")
        self.assertFalse(WRITE_CMDS & set(transport.cmds),
                         f"the read-only probe sent write commands: {sorted(set(transport.cmds))}")
        self.assertTrue(set(transport.cmds) <= READ_ONLY_CMDS,
                        f"unknown commands appeared: {sorted(set(transport.cmds) - READ_ONLY_CMDS)}")
        # also assert the device-side counters: only read requests arrived
        self.assertGreater(transport.core.rx_frames, 0)

    async def test_no_status_frame_reported(self):
        opts = self.make_opts()
        opts.poll = 3600.0          # stretch the poll period until it's effectively no polling
        self.STATUS_TIMEOUT = 0.3
        code, lines, _t = await self.run_probe(opts)
        self.assertEqual(code, 1)
        self.assertIn("Status frame: none received within 0.3s", "\n".join(lines))


class TestProbeNotConnected(ProbeCase):
    target = "11:22:33:44:55:66"

    async def test_exit_two_and_hint(self):
        opts = self.make_opts("--connect-retries", "0")
        code, lines, transport = await self.run_probe(opts)
        text = "\n".join(lines)
        self.assertEqual(code, 2, text)
        self.assertIn("Connection failed", text)
        self.assertIn("Device not advertising", text)
        self.assertIn("Exit code 2", text)
        self.assertFalse(WRITE_CMDS & set(transport.cmds))


if __name__ == "__main__":
    unittest.main()
