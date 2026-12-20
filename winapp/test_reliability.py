"""Last batch of reliability / long-run fixes (lead-approved list #4 #6 #7 #8 #9 #10 + minimal S3).

Item by item:
  #4  `_append_diag` grew without limit -> trimmed at 2000 lines
  #6  TX count moved after write() succeeds (a failed write no longer counts a frame)
  #7  `AsyncRunner.stop()` cancels unfinished tasks + is_alive check + safe to call twice
  #8  `CsvRecorder.record` swallows disk-write errors on the spot and warns only once
  #9  the CSV drop-down uses an internal key; display text (once `startswith("简洁")`) no longer drives the logic
  #10 `notebook.select(6)` -> named constant TAB_DIAG
  S3  a `FrameLogger.log` disk-write failure doesn't spread to the event pump
"""
import asyncio
import os
import tempfile
import unittest

import hp20_commands as hc
import logs
import transport as transport_mod
from hp20_device import Hp20Device
from test_device import FakeTransport


def _status():
    return hc.parse_realtime(hc.build_realtime_payload(
        current_temp=50, supply_power_w=45, output_power_w=44, target_temp=60,
        channel_or_stage=0, mode=2, w2=1280, input_voltage_raw=271, output_state_raw=0x02))


class BoomWriter:
    """Stand-in where every writerow blows up (simulates a full disk / invalid handle)."""

    def __init__(self) -> None:
        self.calls = 0

    def writerow(self, _row) -> None:
        self.calls += 1
        raise OSError("disk full (simulated)")


class TestCsvRecordSwallowsDiskError(unittest.TestCase):
    """#8: CSV is a side recording; a disk-write failure must not interrupt sampling or drag the UI down through the event pump."""

    def setUp(self):
        self.path = os.path.join(tempfile.mkdtemp(prefix="hp20_csv_"), "x.csv")
        self.rec = logs.CsvRecorder(self.path)
        self.msgs: list[str] = []
        self.rec.on_error = self.msgs.append

    def tearDown(self):
        try:
            self.rec.close()
        except Exception:  # noqa: BLE001
            pass

    def test_boom_writer_does_not_raise_and_reports_once(self):
        self.rec._writer = BoomWriter()
        for _ in range(3):
            self.rec.record(_status())            # must not raise
        self.assertEqual(self.rec.write_errors, 3)
        self.assertEqual(len(self.msgs), 1, "warn only once, don't flood every frame")
        self.assertIn("Failed to write CSV to disk", self.msgs[0])
        self.assertEqual(self.rec.rows, 0, "a failed write must not count a row")

    def test_closed_file_does_not_raise(self):
        self.rec._fh.close()
        self.rec.record(_status())
        self.assertEqual(self.rec.write_errors, 1)
        self.assertEqual(len(self.msgs), 1)

    def test_compact_recorder_too(self):
        rec = logs.CompactCsvRecorder(self.path + ".compact.csv")
        msgs: list[str] = []
        rec.on_error = msgs.append
        rec._writer = BoomWriter()
        try:
            rec.record(_status())
            rec.record(_status())
        finally:
            try:
                rec.close()
            except Exception:  # noqa: BLE001
                pass
        self.assertEqual((rec.write_errors, len(msgs)), (2, 1))


class TestFrameLoggerSwallowsDiskError(unittest.TestCase):
    """S3: `_log_sys`/`_append_raw` call logger.log on the main thread; a write failure must not propagate back into the event pump."""

    def setUp(self):
        self.path = os.path.join(tempfile.mkdtemp(prefix="hp20_log_"), "f.log")
        self.lg = logs.FrameLogger(self.path)
        self.msgs: list[str] = []
        self.lg.on_error = self.msgs.append

    def tearDown(self):
        self.lg.close()

    def test_closed_file_keeps_logging_in_memory(self):
        self.lg._fh.close()
        for i in range(3):
            rec = self.lg.log("TX", f"frame{i}")     # must not raise
            self.assertEqual(rec.direction, "TX")
        self.assertEqual(len(self.lg.records), 3, "the in-memory ring buffer still works")
        self.assertEqual(self.lg.write_errors, 3)
        self.assertEqual(len(self.msgs), 1)
        self.assertIn("Failed to write frame log to disk", self.msgs[0])

    def test_save_still_works_after_failure(self):
        self.lg._fh.close()
        self.lg.log("SYS", "can still save a copy after a disk-write failure")
        out = os.path.join(os.path.dirname(self.path), "saved.log")
        self.assertEqual(self.lg.save(out), 1)


class TestTxCounterAfterSuccessfulWrite(unittest.TestCase):
    """#6: a failed write must not count a TX frame (otherwise the TX/RX stats, the only evidence, would lie)."""

    class FailingWriteTransport(FakeTransport):
        def __init__(self) -> None:
            super().__init__()
            self.fail_write = 0

        async def write(self, data: bytes) -> None:
            if self.fail_write > 0:
                self.fail_write -= 1
                raise transport_mod.TransportError("write failed (simulated)")
            await super().write(data)

    async def _make(self):
        tr = self.FailingWriteTransport()
        dev = Hp20Device(tr, timeout=0.2, tick=0.005, write_gap=0.0, poll_interval=30.0)
        await tr.connect()
        tr.on_data = dev._on_data      # no open() (don't want polling to start), but replies must arrive
        return tr, dev

    def test_write_failure_does_not_count_tx(self):
        async def run():
            tr, dev = await self._make()
            try:
                before = dev.stats.tx_frames
                tr.fail_write = 1
                with self.assertRaises(transport_mod.TransportError):
                    await dev.set_preheat(0)
                self.assertEqual(dev.stats.tx_frames, before, "a failed write still counted a TX frame")
                self.assertTrue(await dev.set_preheat(0))
                self.assertEqual(dev.stats.tx_frames, before + 1, "TX is counted only when the write succeeds")
            finally:
                await dev.close()

        asyncio.run(run())


class TestAsyncRunnerStop(unittest.TestCase):
    """#7: after closing the window the IO thread must not hang; unfinished tasks are cancelled; repeated stop is safe."""

    async def _forever(self) -> None:
        await asyncio.sleep(3600)

    def test_stop_ends_thread_and_is_idempotent(self):
        runner = transport_mod.AsyncRunner()
        runner.start()
        thread = runner._thread
        self.assertIsNotNone(thread)
        self.assertTrue(thread.is_alive())

        fut = runner.submit(self._forever)
        runner.stop(timeout=5.0)

        self.assertFalse(thread.is_alive(), "the IO thread must not still be alive after stop()")
        self.assertIsNone(runner._thread)
        self.assertTrue(fut.cancelled() or fut.done(), "unfinished tasks should be cancelled/finished")

        runner.stop()               # safe to call again
        runner.stop()
        with self.assertRaises(RuntimeError):
            runner.submit(self._forever)     # nothing can be submitted after stopping

    def test_stop_without_start_is_safe(self):
        transport_mod.AsyncRunner().stop()


class TestAppendDiagTrimmed(unittest.TestCase):
    """#4: the diagnostics box must not grow forever on long runs (only _append_text used to trim; it didn't)."""

    def setUp(self):
        import tkinter as tk
        import atk_hp20 as app_mod
        try:
            root = tk.Tk()
        except Exception as exc:  # noqa: BLE001
            self.skipTest(f"no display available: {exc}")
        opts = app_mod.build_parser().parse_args(["--sim"])
        original = app_mod.should_auto_connect
        app_mod.should_auto_connect = lambda _o: False
        try:
            self.app = app_mod.Hp20App(root, opts)
        finally:
            app_mod.should_auto_connect = original
        root.update()
        self.app_mod = app_mod

    def tearDown(self):
        if getattr(self, "app", None) is not None:
            try:
                self.app._on_close()
            except Exception:  # noqa: BLE001
                pass

    def _lines(self, widget) -> int:
        return int(widget.index("end-1c").split(".")[0])

    def test_3000_lines_trimmed_to_limit(self):
        for i in range(3000):
            self.app._append_diag(f"event {i}")
        self.assertLessEqual(self._lines(self.app.diag_text), self.app_mod.TEXT_MAX_LINES,
                             "the diagnostics box wasn't trimmed past its limit")
        self.assertIn("event 2999", self.app.diag_text.get("1.0", "end"), "the newest line must still be there")

    def test_raw_text_uses_same_limit(self):
        for i in range(2500):
            self.app._append_text(f"frame {i}")
        self.assertLessEqual(self._lines(self.app.raw_text), self.app_mod.TEXT_MAX_LINES)
        self.assertIn("frame 2499", self.app.raw_text.get("1.0", "end"))


class TestCsvKindUsesInternalKey(unittest.TestCase):
    """#9: change the drop-down text and the logic must still follow the internal key (no more startswith("Compact"))."""

    def setUp(self):
        import tkinter as tk
        import atk_hp20 as app_mod
        try:
            root = tk.Tk()
        except Exception as exc:  # noqa: BLE001
            self.skipTest(f"no display available: {exc}")
        opts = app_mod.build_parser().parse_args(["--sim"])
        original = app_mod.should_auto_connect
        app_mod.should_auto_connect = lambda _o: False
        try:
            self.app = app_mod.Hp20App(root, opts)
        finally:
            app_mod.should_auto_connect = original
        root.update()
        self.app_mod = app_mod
        self.tmp = tempfile.mkdtemp(prefix="hp20_kind_")

    def tearDown(self):
        if getattr(self, "app", None) is not None:
            try:
                self.app._on_close()
            except Exception:  # noqa: BLE001
                pass

    def test_default_labels_unchanged(self):
        self.assertEqual(tuple(self.app.csv_kind_box.cget("values")),
                         self.app_mod.csv_kind_labels())
        self.assertEqual(self.app.csv_kind_box.current(), 0)
        self.assertEqual(self.app._csv_kind_key(), "full")

    def test_text_change_does_not_change_logic(self):
        box = self.app.csv_kind_box
        box.configure(values=("A something else entirely", "B no mention of compact"))
        box.current(1)                    # text is now "B no mention of compact", no longer "Compact"
        self.assertEqual(self.app.csv_kind_box.get(), "B no mention of compact")
        self.assertEqual(self.app._csv_kind_key(), "compact")

    def test_toggle_creates_compact_recorder_from_index(self):
        box = self.app.csv_kind_box
        box.configure(values=("x", "y"))
        box.current(1)                              # index 1 = compact
        self.app.opts.csv = os.path.join(self.tmp, "kind.csv")
        self.app._toggle_csv()
        try:
            self.assertEqual(type(self.app.csv).__name__, "CompactCsvRecorder")
        finally:
            self.app._toggle_csv()


class TestDiagTabConstant(unittest.TestCase):
    """#10: `notebook.select(6)` replaced by a named constant."""

    def test_constant_and_selection(self):
        import tkinter as tk
        import atk_hp20 as app_mod
        self.assertEqual(app_mod.TAB_DIAG, 6)
        try:
            root = tk.Tk()
        except Exception as exc:  # noqa: BLE001
            self.skipTest(f"no display available: {exc}")
        opts = app_mod.build_parser().parse_args(["--sim"])
        original = app_mod.should_auto_connect
        app_mod.should_auto_connect = lambda _o: False
        try:
            app = app_mod.Hp20App(root, opts)
        finally:
            app_mod.should_auto_connect = original
        try:
            root.update()
            app._show_hint("Look here if you can't connect")
            self.assertEqual(app.notebook.index("current"), app_mod.TAB_DIAG)
        finally:
            try:
                app._on_close()
            except Exception:  # noqa: BLE001
                pass


if __name__ == "__main__":
    unittest.main()
