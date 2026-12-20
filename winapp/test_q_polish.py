"""Phase Q: the user's 6 polish requests (axes from 0 / input validation / diagnostics panel / cancellable connect / CSV headers)."""
import asyncio
import time
import unittest

import chart
import hp20_commands as hc
import logs
from connection import (EVT_CANCELLED, ConnectEvent, ConnectionManager,
                        STATE_CONNECTED, STATE_IDLE)
from hp20_device import Hp20Device
from test_device import FakeTransport


def sample(temp=50, target=60, power=8):
    return chart.Sample(ts=0.0, temp=temp, target=target, power=power,
                        w2=1280, mode=2, timer="20:00", mode_text="Heating",
                        timer_label="Heating time")


# ----------------------------------------------------------------- 1 axes start at 0
class TestAxisStartsAtZero(unittest.TestCase):
    def test_local_range_still_starts_at_zero(self):
        """What the user reported: with data only between 44 and 56, the axis zoomed into 44-56."""
        axis = chart.dual_axis([sample(44), sample(50), sample(56, target=56)])
        self.assertEqual(axis.temp_lo, 0.0)
        self.assertEqual(axis.power_lo, 0.0)
        self.assertGreaterEqual(axis.temp_hi, 56.0)

    def test_upper_bound_still_adaptive(self):
        small = chart.dual_axis([sample(60, target=60)])
        big = chart.dual_axis([sample(260, target=300)])
        self.assertEqual(small.temp_lo, 0.0)
        self.assertEqual(big.temp_lo, 0.0)
        self.assertLess(small.temp_hi, big.temp_hi)
        self.assertGreaterEqual(big.temp_hi, 300.0)

    def test_empty_samples(self):
        axis = chart.dual_axis([])
        self.assertEqual((axis.temp_lo, axis.power_lo), (0.0, 0.0))

    def test_power_axis_from_zero(self):
        axis = chart.dual_axis([sample(power=45)])
        self.assertEqual(axis.power_lo, 0.0)
        self.assertGreaterEqual(axis.power_max, 45)


# ----------------------------------------------------------------- 2 temperature validation
class TestClampOrRejectTemp(unittest.TestCase):
    def test_valid_range(self):
        import atk_hp20 as app_mod
        for text, value in (("40", 40), ("350", 350), ("60", 60), (" 60 ", 60),
                            ("40.4", 40), ("250.0", 250)):
            ok, got, msg = app_mod.clamp_or_reject_temp(text)
            self.assertTrue(ok, text)
            self.assertEqual(got, value, text)
            self.assertEqual(msg, "")

    def test_out_of_range_and_garbage(self):
        import atk_hp20 as app_mod
        for text in ("39", "351", "-1", "0", "abc", "", "  ", "nan", "inf"):
            ok, got, msg = app_mod.clamp_or_reject_temp(text)
            self.assertFalse(ok, text)
            self.assertIsNone(got, text)
            self.assertIn("between 40 and 350", msg, text)


# ----------------------------------------------------------------- 3 field validation
class TestFieldLimits(unittest.TestCase):
    SPECS = ((hc.REFLOW_FIELDS, [150, 120, 180, 90, 260, 60, 80, 300]),
             (hc.REPAIR_FIELDS, [100, 120, 80, 120, 80, 120, 260, 120]))

    def test_every_field_boundaries(self):
        """Each field: lo-1 rejected / lo accepted / hi accepted / hi+1 rejected (other fields take valid values)."""
        for fields, valid in self.SPECS:
            for i, name in enumerate(fields):
                lo, hi, unit = hc.FIELD_LIMITS[name]
                for value, want in ((lo - 1, False), (lo, True),
                                    (hi, True), (hi + 1, False)):
                    values = list(valid)
                    values[i] = value
                    ok, msg = hc.validate_fields(values, fields)
                    self.assertEqual(ok, want, f"{name}={value} {msg}")
                    if not want:
                        self.assertIn(hc.field_label(name), msg)
                        self.assertIn(f"between {lo:g} and {hi:g}{unit}", msg)

    def test_wrong_length_rejected(self):
        self.assertFalse(hc.validate_fields([1, 2, 3], hc.REFLOW_FIELDS)[0])

    def test_range_text_for_labels(self):
        self.assertEqual(hc.field_range_text("preheat_temp"), "Preheat temp 120–180℃")
        self.assertEqual(hc.field_range_text("cool_time"), "Cooling time 300–480s")


# ----------------------------------------------------------------- 6 CSV headers
class TestChineseCsvHeader(unittest.TestCase):
    EXPECTED = ("Time", "ISO time", "Current temp (℃)", "Target temp (℃)", "Output power (W)", "Supply power (W)",
                "Power share (%)", "Input voltage (0.1V)", "Mode", "Mode name", "Channel", "Output state",
                "W2 raw", "Timer")

    def test_header_is_chinese_and_ordered(self):
        self.assertEqual(logs.csv_header(), self.EXPECTED)
        self.assertEqual(logs.compact_header(), ("Time", "V(℃)", "A(W)"))
        self.assertEqual(len(logs.csv_header()), 14)

    def test_column_order_unchanged(self):
        """Only the header text changes: the values written for one frame line up with the old header one for one."""
        import csv as _csv
        import os
        import tempfile
        path = os.path.join(tempfile.mkdtemp(), "full.csv")
        rec = logs.CsvRecorder(path)
        st = hc.parse_realtime(hc.build_realtime_payload(
            current_temp=50, supply_power_w=45, output_power_w=44, target_temp=60,
            channel_or_stage=0, mode=2, w2=1229, input_voltage_raw=271,
            output_state_raw=0x02))
        rec.record(st)
        rec.close()
        with open(path, encoding="utf-8-sig", newline="") as fh:
            rows = list(_csv.reader(fh))
        self.assertEqual(tuple(rows[0]), self.EXPECTED)
        row = dict(zip(rows[0], rows[1]))
        self.assertEqual(row["Current temp (℃)"], "50")
        self.assertEqual(row["Target temp (℃)"], "60")
        self.assertEqual(row["Output power (W)"], "44")
        self.assertEqual(row["Supply power (W)"], "45")
        self.assertEqual(row["Power share (%)"], "97.8")
        self.assertEqual(row["Input voltage (0.1V)"], "271")
        self.assertEqual(row["Mode"], "2")
        self.assertEqual(row["Mode name"], "Heating")
        self.assertEqual(row["Channel"], "0")
        self.assertEqual(row["Output state"], "Heating running")
        self.assertEqual(row["W2 raw"], "1229")
        self.assertEqual(row["Timer"], "19:13")


# ----------------------------------------------------------------- 5 cancel connect
class HangingTransport(FakeTransport):
    """Stage ② (direct connect) hangs forever: simulates "connected to the wrong device, can only wait 45s"."""

    def __init__(self) -> None:
        super().__init__()
        self.hang = True
        self.disconnect_calls = 0
        self.closed = 0

    async def find_by_address(self, address, timeout=10.0):
        return None                    # ① cache miss -> go to ②

    async def connect_direct(self, address, timeout=20.0):
        if self.hang:
            await asyncio.Event().wait()      # never returns
        await self.connect()

    async def disconnect(self):
        self.disconnect_calls += 1
        await super().disconnect()


class TestCancelConnect(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.transport = HangingTransport()
        self.device = Hp20Device(self.transport, timeout=0.2, tick=0.005,
                                 write_gap=0.0, poll_interval=30.0, handshake_delay=0.0)
        self.logs: list[str] = []
        self.device.on_system = self.logs.append
        self.manager = ConnectionManager(self.transport, self.device,
                                        address="AA:BB:CC:DD:EE:FF",
                                        scan_timeout=0.01, max_retries=1,
                                        total_budget=45.0)
        self.events = []
        self.manager.on_event = self.events.append

    async def asyncTearDown(self):
        self.manager.cancel()
        await self.device.close()

    async def test_cancel_interrupts_hanging_stage(self):
        task = asyncio.ensure_future(self.manager.connect())
        await asyncio.sleep(0.08)                 # let it enter ② and hang
        self.assertEqual(self.manager.state, "connecting")
        self.manager.cancel()
        ok = await asyncio.wait_for(task, timeout=1.0)     # must finish within 1s
        self.assertFalse(ok)
        self.assertEqual(self.manager.state, STATE_IDLE)
        self.assertGreaterEqual(self.transport.disconnect_calls, 1, "cancelling must release the BLE client")
        self.assertTrue(any(e.kind == EVT_CANCELLED for e in self.events))
        cancel_msg = [e for e in self.events if e.kind == EVT_CANCELLED][-1].detail
        self.assertIn("Cancelled connection", cancel_msg)
        self.assertIn("took", cancel_msg)

    async def test_cancel_does_not_trigger_auto_reconnect(self):
        task = asyncio.ensure_future(self.manager.connect())
        await asyncio.sleep(0.08)
        self.manager.cancel()
        await asyncio.wait_for(task, timeout=1.0)
        self.assertTrue(self.manager._closing, "auto-reconnect must be suppressed after cancelling")
        names = [t.get_name() for t in asyncio.all_tasks()]
        self.assertFalse([n for n in names if "reconnect" in n], names)
        self.assertFalse([e for e in self.events if e.kind.startswith("reconnect")],
                         f"cancelling must not produce reconnect events: {[e.kind for e in self.events]}")

    async def test_can_reconnect_immediately_after_cancel(self):
        task = asyncio.ensure_future(self.manager.connect())
        await asyncio.sleep(0.08)
        self.manager.cancel()
        await asyncio.wait_for(task, timeout=1.0)
        self.transport.hang = False
        started = time.monotonic()
        self.assertTrue(await asyncio.wait_for(self.manager.connect(), timeout=2.0),
                        "after cancelling it must be possible to connect again immediately (no 45s budget wait)")
        self.assertLess(time.monotonic() - started, 2.0)
        self.assertEqual(self.manager.state, STATE_CONNECTED)


def _app_or_skip(test):
    import tkinter as tk
    import atk_hp20 as app_mod
    try:
        root = tk.Tk()
    except Exception as exc:  # noqa: BLE001
        test.skipTest(f"no display available: {exc}")
        return None, None
    opts = app_mod.build_parser().parse_args(["--sim"])
    original = app_mod.should_auto_connect
    app_mod.should_auto_connect = lambda _o: False
    try:
        app = app_mod.Hp20App(root, opts)
    finally:
        app_mod.should_auto_connect = original
    root.update()
    return root, app


class GuiCase(unittest.TestCase):
    def setUp(self):
        self.root, self.app = _app_or_skip(self)
        self.app_mod = __import__("atk_hp20")

    def tearDown(self):
        if getattr(self, "app", None) is not None:
            try:
                self.app._on_close()
            except Exception:  # noqa: BLE001
                pass

    def capture_submit(self):
        calls = []
        self.app._submit = lambda fn, *a, **k: calls.append((getattr(fn, "__name__", fn), a))
        return calls


class TestTemperatureInputInGui(GuiCase):
    def test_invalid_reverts_and_does_not_send(self):
        calls = self.capture_submit()
        self.app.target_var.set("-1")            # user tested: -1 used to be sent as 655
        self.app._on_set_target()
        self.assertEqual(calls, [], "an invalid temperature must not send a frame")
        self.assertEqual(self.app.target_var.get(), "60", "must revert to the last valid value")
        self.assertIn("between 40 and 350", self.app.tip_var.get())

    def test_valid_remembers_and_sends(self):
        calls = self.capture_submit()
        self.app.target_var.set("250")
        self.app._on_set_target()
        self.assertEqual(calls[0][1][1], 250)
        self.app.target_var.set("abc")           # reverts to the valid value just entered
        self.app._on_set_target()
        self.assertEqual(self.app.target_var.get(), "250")
        self.assertEqual(len(calls), 1)

    def test_preset_range_enforced(self):
        calls = self.capture_submit()
        self.app.preset_vars[0].set("500")
        self.app._on_write_preset(0)
        self.assertEqual(calls, [])
        self.assertEqual(self.app.preset_vars[0].get(), "--")
        self.assertIn("between 40 and 350", self.app.tip_var.get())

    def test_preset_out_of_low_bound(self):
        calls = self.capture_submit()
        self.app.preset_vars[1].set("39")
        self.app._on_write_preset(1)
        self.assertEqual(calls, [])


class TestFieldValidationInGui(GuiCase):
    def test_reflow_whole_command_blocked(self):
        calls = self.capture_submit()
        valid = [150, 120, 180, 90, 260, 60, 80, 300]
        for var, value in zip(self.app.reflow_vars, valid):
            var.set(str(value))
        self.app._on_write_reflow()
        self.assertEqual(len(calls), 1, "all valid -> must send")
        calls.clear()
        self.app.reflow_vars[6].set("40")        # cooling temp 50-80℃
        self.app._on_write_reflow()
        self.assertEqual(calls, [], "one field out of range -> nothing is sent")
        self.assertIn("Cooling temp", self.app.tip_var.get())
        self.assertIn("between 50 and 80℃", self.app.tip_var.get())

    def test_repair_whole_command_blocked(self):
        calls = self.capture_submit()
        valid = [100, 120, 80, 120, 80, 120, 260, 120]
        for var, value in zip(self.app.repair_vars, valid):
            var.set(str(value))
        self.app._on_write_repair()
        self.assertEqual(len(calls), 1)
        calls.clear()
        self.app.repair_vars[7].set("301")       # reballing time 10-300s
        self.app._on_write_repair()
        self.assertEqual(calls, [])
        self.assertIn("Reballing time", self.app.tip_var.get())

    def test_labels_show_ranges(self):
        texts = []

        def walk(widget):
            try:
                t = widget.cget("text")
                if t:
                    texts.append(str(t))
            except Exception:  # noqa: BLE001
                pass
            for child in widget.winfo_children():
                walk(child)

        walk(self.app.notebook)
        joined = " ".join(texts)
        for expected in ("Preheat temp 120–180℃", "Cooling time 300–480s",
                         "Debond temp 60–150℃", "Reballing time 10–300s"):
            self.assertIn(expected, joined)


class TestConnectButtonCancel(GuiCase):
    def test_connecting_shows_cancel_and_is_clickable(self):
        self.app._connecting = True
        self.app._refresh_buttons()
        self.assertEqual(self.app.connect_btn.cget("text"), "Cancel connect")
        self.assertEqual(str(self.app.connect_btn.cget("state")), "normal")
        self.app._connecting = False
        self.app._refresh_buttons()
        self.assertEqual(self.app.connect_btn.cget("text"), "Connect")

    def test_click_while_connecting_requests_cancel_on_io_thread(self):
        queued = []
        self.app.runner.call_soon = lambda fn, *a: queued.append((fn, a))
        self.app._connecting = True
        self.app._on_connect()
        self.assertEqual(len(queued), 1, "a click while connecting = cancel; it must not start another connect")
        self.assertEqual(queued[0][0], self.app.conn.cancel)

    def test_cancelled_event_restores_ui(self):
        self.app._connecting = True
        self.app._refresh_buttons()
        self.app._on_conn_event(ConnectEvent(time.time(), "cancelled",
                                            "Cancelled connection (took 0.4s)"))
        self.assertFalse(self.app._connecting)
        self.assertEqual(self.app.connect_btn.cget("text"), "Connect")
        self.assertEqual(str(self.app.connect_btn.cget("state")), "normal")
        self.assertIn("Cancelled connection", self.app.tip_var.get())


if __name__ == "__main__":
    unittest.main()
