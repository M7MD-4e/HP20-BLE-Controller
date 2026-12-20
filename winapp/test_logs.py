"""CSV encoding / headers / compact format (including the Excel mojibake regression)."""
import csv
import os
import tempfile
import time
import unittest

import hp20_commands as hc
import i18n
import logs


def status(temp=50, power=44, supply=45, w2=1229, mode=2, target=60):
    return hc.parse_realtime(hc.build_realtime_payload(
        current_temp=temp, supply_power_w=supply, output_power_w=power,
        target_temp=target, channel_or_stage=0, mode=mode, w2=w2,
        input_voltage_raw=271, output_state_raw=0x02))


class TestEncoding(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def test_full_csv_has_utf8_bom(self):
        """Excel reads BOM-less UTF-8 as GBK and garbles it -> utf-8-sig is required."""
        path = os.path.join(self.dir, "full.csv")
        rec = logs.CsvRecorder(path)
        rec.record(status())
        rec.close()
        with open(path, "rb") as fh:
            self.assertEqual(fh.read(3), b"\xef\xbb\xbf")

    def test_compact_csv_has_utf8_bom(self):
        path = os.path.join(self.dir, "compact.csv")
        rec = logs.CompactCsvRecorder(path)
        rec.record(status())
        rec.close()
        with open(path, "rb") as fh:
            self.assertEqual(fh.read(3), b"\xef\xbb\xbf")

    def test_chinese_decodes_after_stripping_bom(self):
        path = os.path.join(self.dir, "full.csv")
        rec = logs.CsvRecorder(path)
        i18n.set_lang("zh")          # Chinese text exercises the non-ASCII path the BOM protects
        try:
            rec.record(status(mode=4))
        finally:
            i18n.set_lang("en")
        rec.close()
        text = open(path, encoding="utf-8-sig").read()
        self.assertIn("维修", text)          # zh mode name "Repair"


class TestFullCsv(unittest.TestCase):
    def test_header_and_row(self):
        path = os.path.join(tempfile.mkdtemp(), "full.csv")
        rec = logs.CsvRecorder(path)
        rec.record(status())
        self.assertEqual(rec.close(), 1)
        with open(path, encoding="utf-8-sig", newline="") as fh:
            rows = list(csv.reader(fh))
        self.assertEqual(tuple(rows[0]), logs.csv_header())
        self.assertEqual(len(rows), 2)
        self.assertEqual(len(rows[1]), len(logs.csv_header()))
        row = dict(zip(rows[0], rows[1]))
        # Header text is translated (en default, zh with --lang zh); column order and values are unchanged
        self.assertEqual(row["Current temp (℃)"], "50")
        self.assertEqual(row["Output power (W)"], "44")
        self.assertEqual(row["Supply power (W)"], "45")
        self.assertEqual(row["Power share (%)"], "97.8")
        self.assertEqual(row["Timer"], "19:13")     # 1229 -> base 64 -> 19:13
        self.assertEqual(row["Output state"], "Heating running")

    def test_no_fan_column(self):
        self.assertNotIn("fan_on", logs.csv_header())
        self.assertFalse(any("fan" in c.lower() for c in logs.csv_header()))


class TestCompactCsv(unittest.TestCase):
    def test_header_matches_phone_app(self):
        self.assertEqual(logs.compact_header(), ("Time", "V(℃)", "A(W)"))

    def test_row_format(self):
        path = os.path.join(tempfile.mkdtemp(), "compact.csv")
        rec = logs.CompactCsvRecorder(path)
        rec.record(status(temp=50, power=0))
        rec.close()
        text = open(path, encoding="utf-8-sig").read().splitlines()
        self.assertEqual(text[0], "Time,V(℃),A(W)")
        stamp, temp, power = text[1].split(",")
        self.assertRegex(stamp, r"^\d{2}:\d{2}:\d{2}:\d{3}$")
        self.assertEqual(temp, "50.0")
        self.assertEqual(power, "0")

    def test_elapsed_time_advances_from_open(self):
        path = os.path.join(tempfile.mkdtemp(), "compact.csv")
        rec = logs.CompactCsvRecorder(path)
        rec.record(status())
        time.sleep(1.1)
        rec.record(status())
        rec.close()
        lines = open(path, encoding="utf-8-sig").read().splitlines()[1:]
        first = int(lines[0].split(",")[0].split(":")[2])
        second = int(lines[1].split(",")[0].split(":")[2])
        self.assertGreaterEqual(second - first, 1)


class TestMakeRecorder(unittest.TestCase):
    def test_kind_selection(self):
        self.assertIsInstance(logs.make_recorder("compact", os.path.join(
            tempfile.mkdtemp(), "a.csv")), logs.CompactCsvRecorder)
        self.assertIsInstance(logs.make_recorder("full", os.path.join(
            tempfile.mkdtemp(), "b.csv")), logs.CsvRecorder)


class TestElapsedText(unittest.TestCase):
    def test_formats(self):
        self.assertEqual(logs._elapsed_text(0), "00:00:00:000")
        self.assertEqual(logs._elapsed_text(1.021), "00:00:01:021")
        self.assertEqual(logs._elapsed_text(3661.5), "01:01:01:500")


if __name__ == "__main__":
    unittest.main()
