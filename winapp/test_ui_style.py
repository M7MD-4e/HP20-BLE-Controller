"""Pure-constant assertions on UI colours and text (phase G: the power line became cyan so it isn't confused with the red temperature line)."""
import unittest

import atk_hp20 as app_mod
import chart


class TestChartColors(unittest.TestCase):
    def test_power_line_differs_from_temperature(self):
        self.assertNotEqual(app_mod.COLOR_POWER, app_mod.COLOR_TEMP)

    def test_power_line_is_cyan(self):
        self.assertEqual(app_mod.COLOR_POWER.lower(), "#00bcd4")

    def test_temperature_line_stays_red(self):
        self.assertEqual(app_mod.COLOR_TEMP.lower(), "#c0392b")

    def test_legend_texts_differ(self):
        labels = {key for key, _ in
                  chart.readout_rows(chart.Sample(0, 40, 250, 5, 0x29BF, 2))}
        self.assertIn("Current temp", labels)
        self.assertIn("Current power", labels)


class TestLinkButtons(unittest.TestCase):
    """Phase L bug: after disconnecting, the "Connect" button must be usable again, or the user is locked out."""

    def test_after_disconnect_connect_is_enabled(self):
        connect, disconnect = app_mod.link_button_states(connected=False)
        self.assertEqual(connect, "normal")
        self.assertEqual(disconnect, "disabled")

    def test_after_scan_done_connect_is_enabled(self):
        connect, _ = app_mod.link_button_states(connected=False, connecting=False)
        self.assertEqual(connect, "normal")

    def test_while_connecting_connect_stays_clickable(self):
        """Connecting to the wrong device must not lock the user out (user feedback: could only wait 45s): the button becomes "Cancel connect"."""
        connect, disconnect = app_mod.link_button_states(connected=False,
                                                         connecting=True)
        self.assertEqual(connect, "normal")
        self.assertEqual(disconnect, "disabled")
        self.assertEqual(app_mod.connect_button_text(True), "Cancel connect")
        self.assertEqual(app_mod.connect_button_text(False), "Connect")
        # once connected it must no longer show "Cancel connect"
        self.assertEqual(app_mod.connect_button_text(True, connected=True), "Connect")

    def test_when_connected_disconnect_is_enabled(self):
        connect, disconnect = app_mod.link_button_states(connected=True)
        self.assertEqual(connect, "disabled")
        self.assertEqual(disconnect, "normal")

    def test_connected_beats_connecting(self):
        """When connected, a leftover connecting flag must not disable Disconnect."""
        connect, disconnect = app_mod.link_button_states(connected=True,
                                                         connecting=True)
        self.assertEqual(connect, "disabled")
        self.assertEqual(disconnect, "normal")


class TestModeWording(unittest.TestCase):
    def test_power_row_shows_watts(self):
        rows = dict(chart.readout_rows(chart.Sample(0, 40, 250, 11, 0x29BF, 2)))
        self.assertEqual(rows["Current power"], "11 W")
        self.assertNotIn("unit unknown", rows["Current power"])


if __name__ == "__main__":
    unittest.main()
