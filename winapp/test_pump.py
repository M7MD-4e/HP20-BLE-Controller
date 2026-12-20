"""P0-A event pump: an exception in any handler must not freeze the UI forever (silent failure).

Before the fix: `_handle_event` wasn't inside a try, and "reschedule itself" was the last line of the loop, so any handler
raising (future already cancelled, widget destroyed, logger write failed…) left `_pump_job` as None forever;
Tk reports nothing, so the window is still there, the buttons still lit, and the data never moves again.
"""
import contextlib
import io
import unittest

import atk_hp20 as app_mod


def _app_or_skip(test):
    """Needs to be able to create a Tk window; skipped without a display."""
    import tkinter as tk
    try:
        root = tk.Tk()
    except Exception as exc:  # noqa: BLE001
        test.skipTest(f"no display available: {exc}")
        return None, None
    opts = app_mod.build_parser().parse_args(["--sim"])
    original = app_mod.should_auto_connect
    app_mod.should_auto_connect = lambda _opts: False     # don't auto-connect in tests
    try:
        app = app_mod.Hp20App(root, opts)
    finally:
        app_mod.should_auto_connect = original
    root.update()
    return root, app


class TestPumpSurvivesHandlerError(unittest.TestCase):
    def setUp(self):
        self.root, self.app = _app_or_skip(self)

    def tearDown(self):
        if getattr(self, "app", None) is not None:
            try:
                self.app._on_close()
            except Exception:  # noqa: BLE001
                pass

    def _cancel_pending(self) -> None:
        """Cancel the already-scheduled tick first, so only one new job remains after a _pump round (otherwise Tk errors spill out after destroy)."""
        job, self.app._pump_job = self.app._pump_job, None
        if job is not None:
            try:
                self.app.root.after_cancel(job)
            except Exception:  # noqa: BLE001
                pass

    def _pump_capturing_stderr(self) -> str:
        self._cancel_pending()
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.app._pump()
        return err.getvalue()

    def test_pump_reschedules_before_handling(self):
        """Core assertion: after a handler raises, `_pump_job` must already be rescheduled."""
        self.app.events.put(("status", None))       # -> _on_status(None) always raises AttributeError
        stderr = self._pump_capturing_stderr()
        self.assertIsNotNone(self.app._pump_job, "the event pump didn't reschedule; the UI would freeze forever")
        self.assertIn("AttributeError", stderr, "the exception must be printed, not silently swallowed")

    def test_later_events_still_processed(self):
        """One failing event doesn't take others down: later events in the same round must still be handled."""
        self.app.events.put(("status", None))
        self.app.events.put(("sys", "marker-1"))
        self.app.events.put(("status", None))
        self.app.events.put(("sys", "marker-2"))
        self._pump_capturing_stderr()
        self.assertEqual(self.app.tip_var.get(), "marker-2")
        self.assertEqual(self.app.events.qsize(), 0, "the queue should be pumped empty")

    def test_next_pass_still_runs(self):
        """The next tick consumes new events as usual (simulates re-entry after the after() timer fires)."""
        self.app.events.put(("status", None))
        self._pump_capturing_stderr()
        self.app.events.put(("sys", "second tick"))
        self._pump_capturing_stderr()
        self.assertEqual(self.app.tip_var.get(), "second tick")
        self.assertIsNotNone(self.app._pump_job)

    def test_chart_redraw_error_keeps_pump_alive(self):
        """An exception while redrawing the chart must not stop it either (rescheduling already happened before it)."""
        original = self.app._redraw_chart

        def boom() -> None:
            raise RuntimeError("simulated redraw failure")

        self._cancel_pending()
        self.app._redraw_chart = boom
        self.app._chart_dirty = True
        try:
            with self.assertRaises(RuntimeError):
                self.app._pump()
        finally:
            self.app._redraw_chart = original
        self.assertIsNotNone(self.app._pump_job, "the event pump must still reschedule after a redraw exception")
        self.assertFalse(self.app._chart_dirty)


if __name__ == "__main__":
    unittest.main()
