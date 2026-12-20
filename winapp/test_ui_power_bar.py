"""UI BUG reported by the user: in standby the output power bar got stuck instead of showing 0%.

Root cause: the bar's value came straight from `[6]/[2]` (output_power_w / supply_power_w). The real device's standby frames still report
a static 1-2 W reading (docs/hp20_extra_findings.md standby frame A: output 2 W / supply 65 W),
so in standby the bar sat at 1-3% without moving; and it only updated on status frames, keeping the last frame after a disconnect.
"""
import unittest

import hp20_commands as hc


def status(supply=140, output=11, mode=2, state=0x02, temp=35, target=250):
    return hc.parse_realtime(hc.build_realtime_payload(
        current_temp=temp, supply_power_w=supply, output_power_w=output,
        target_temp=target, channel_or_stage=3, mode=mode, w2=0x04B2,
        input_voltage_raw=200, output_state_raw=state))


class TestBarPowerPercent(unittest.TestCase):
    """Pure function: how the bar's share is calculated."""

    def test_no_status_is_zero(self):
        self.assertEqual(hc.bar_power_percent(None), 0.0)

    def test_standby_real_frame_is_zero(self):
        """Real standby frame: output 2 W / supply 65 W is a leftover value; the UI and CSV must both treat it as 0."""
        standby = status(supply=65, output=2, mode=hc.MODE_IDLE, state=0x00)
        self.assertEqual(standby.effective_power_w, 0)     # phase V: one rule everywhere
        self.assertEqual(standby.power_percent, 0.0)       # CSV power_pct also writes 0
        self.assertEqual(hc.bar_power_percent(standby), 0.0)

    def test_standby_with_big_supply_also_zero(self):
        self.assertEqual(hc.bar_power_percent(
            status(supply=140, output=2, mode=hc.MODE_IDLE, state=0x00)), 0.0)

    def test_heating_uses_output_over_supply(self):
        self.assertAlmostEqual(hc.bar_power_percent(status(supply=140, output=11)),
                               11 * 100 / 140, places=6)

    def test_holding_with_zero_output_is_zero(self):
        self.assertEqual(hc.bar_power_percent(status(supply=140, output=0)), 0.0)

    def test_zero_supply_is_zero(self):
        self.assertEqual(hc.bar_power_percent(status(supply=0, output=0)), 0.0)


def _app_or_skip(test):
    import tkinter as tk
    try:
        root = tk.Tk()
    except Exception as exc:  # noqa: BLE001
        test.skipTest(f"no display available: {exc}")
        return None, None
    import atk_hp20 as app_mod
    opts = app_mod.build_parser().parse_args(["--sim"])
    original = app_mod.should_auto_connect
    app_mod.should_auto_connect = lambda _o: False
    try:
        app = app_mod.Hp20App(root, opts)
    finally:
        app_mod.should_auto_connect = original
    root.update()
    return root, app


class TestPowerBarWidget(unittest.TestCase):
    """UI level: every status frame redraws the bar; standby goes to zero and the last frame isn't kept."""

    def setUp(self):
        self.root, self.app = _app_or_skip(self)

    def tearDown(self):
        if getattr(self, "app", None) is not None:
            try:
                self.app._on_close()
            except Exception:  # noqa: BLE001
                pass

    def bar_text(self) -> str:
        canvas = self.app.power_bar
        texts = [canvas.itemcget(item, "text") for item in canvas.find_all()
                 if canvas.type(item) == "text"]
        return texts[0] if texts else ""

    def bar_width(self) -> float:
        canvas = self.app.power_bar
        rects = [canvas.coords(item) for item in canvas.find_all()
                 if canvas.type(item) == "rectangle"]
        return rects[0][2] if rects else 0.0

    def test_standby_shows_zero_percent(self):
        self.app._on_status(status(supply=65, output=2, mode=hc.MODE_IDLE, state=0x00))
        self.root.update()
        self.assertEqual(self.bar_text(), "0%")
        self.assertEqual(self.app.power_pct_var.get(), "Output power share 0%")
        self.assertEqual(self.bar_width(), 0.0, "the bar must have no fill in standby")

    def test_every_frame_recomputed_not_carried_over(self):
        self.app._on_status(status(supply=140, output=11))          # 7.9%
        self.root.update()
        self.assertEqual(self.bar_text(), "8%")
        self.assertGreater(self.bar_width(), 0.0)
        self.app._on_status(status(supply=65, output=2, mode=hc.MODE_IDLE, state=0x00))
        self.root.update()
        self.assertEqual(self.bar_text(), "0%", "the previous frame's share must not stay")
        self.assertEqual(self.bar_width(), 0.0)
        self.app._on_status(status(supply=140, output=44, mode=2))   # 31.4%
        self.root.update()
        self.assertEqual(self.bar_text(), "31%", "back on a heating frame it must be recalculated")

    def test_link_down_resets_bar(self):
        self.app._on_status(status(supply=140, output=11))
        self.root.update()
        self.assertNotEqual(self.bar_text(), "0%")
        self.app._set_link(False, "Not connected")
        self.root.update()
        self.assertEqual(self.bar_text(), "0%")
        self.assertEqual(self.app.power_pct_var.get(), "Output power share 0%")


if __name__ == "__main__":
    unittest.main()
