"""Translations table: every key has both languages with matching placeholders, English is CJK-free, --lang works."""
import os
import re
import string
import subprocess
import sys
import unittest

import i18n
from i18n import DEFAULT_LANG, LANGS, STRINGS, get_lang, set_lang, t

HERE = os.path.dirname(os.path.abspath(__file__))
CJK = re.compile(r"[\u3000-\u303f\u4e00-\u9fff\uff00-\uffef]")


def placeholders(text: str) -> set[str]:
    return {name for _, name, _, _ in string.Formatter().parse(text) if name}


class TestTable(unittest.TestCase):
    def test_every_key_has_every_language(self):
        for key, entry in STRINGS.items():
            self.assertEqual(set(entry), set(LANGS), key)
            for lang in LANGS:
                self.assertIsInstance(entry[lang], str, f"{key}/{lang}")

    def test_placeholders_match_across_languages(self):
        for key, entry in STRINGS.items():
            self.assertEqual(placeholders(entry["en"]), placeholders(entry["zh"]), key)

    def test_english_has_no_chinese(self):
        for key, entry in STRINGS.items():
            self.assertIsNone(CJK.search(entry["en"]), f"{key}: {entry['en']!r}")

    def test_unknown_key_raises(self):
        with self.assertRaises(KeyError):
            t("no.such.key")


class TestSwitching(unittest.TestCase):
    def tearDown(self):
        set_lang(DEFAULT_LANG)

    def test_default_is_english(self):
        self.assertEqual(DEFAULT_LANG, "en")
        self.assertEqual(get_lang(), "en")
        self.assertEqual(t("top.connect"), "Connect")

    def test_switch_to_chinese_and_back(self):
        set_lang("zh")
        self.assertEqual(t("top.connect"), "连接")
        set_lang("en")
        self.assertEqual(t("top.connect"), "Connect")

    def test_unknown_language_rejected(self):
        with self.assertRaises(ValueError):
            set_lang("fr")

    def test_lazy_helpers_follow_language(self):
        import hp20_commands as hc
        import logs
        set_lang("zh")
        self.assertEqual(logs.compact_header()[0], "时间")
        self.assertEqual(hc.mode_name(hc.MODE_HEATING), "加热")
        set_lang("en")
        self.assertEqual(logs.compact_header()[0], "Time")
        self.assertEqual(hc.mode_name(hc.MODE_HEATING), "Heating")


class TestSourceIsTranslated(unittest.TestCase):
    """No Chinese left in the app's .py files outside the translations table (comments and code alike)."""

    ALLOWED = {
        # documents what the old code did; quoting the original Chinese label is the point of the comment
        ("test_reliability.py", 'startswith("简洁")'),
        # asserts the Chinese text survives the BOM when --lang zh is active
        ("test_logs.py", '"维修"'),
        # packaged exe file name from packaging/hp20.spec
        ("test_logs_dir.py", "HP20上位机.exe"),
    }

    def test_no_chinese_outside_i18n(self):
        offenders = []
        for name in sorted(os.listdir(HERE)):
            if not name.endswith(".py") or name in ("i18n.py", "test_i18n.py"):
                continue
            with open(os.path.join(HERE, name), encoding="utf-8") as fh:
                for number, line in enumerate(fh, 1):
                    if CJK.search(line) and not any(name == f and part in line for f, part in self.ALLOWED):
                        offenders.append(f"{name}:{number}: {line.strip()}")
        self.assertEqual(offenders, [], "\n".join(offenders))


class TestCommandLine(unittest.TestCase):
    def run_help(self, *args):
        return subprocess.run([sys.executable, os.path.join(HERE, "atk_hp20.py"), *args, "--help"],
                              capture_output=True, text=True, encoding="utf-8", timeout=60)

    def test_help_defaults_to_english(self):
        out = self.run_help()
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("--lang {en,zh}", out.stdout)
        self.assertIsNone(CJK.search(out.stdout), out.stdout)

    def test_lang_zh_switches_help(self):
        out = self.run_help("--lang", "zh")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("使用进程内模拟设备", out.stdout)


if __name__ == "__main__":
    unittest.main()
