import unittest

from arch_journal_assessment_evidence import console_lines, native_observer


class SerialObserverTests(unittest.TestCase):
    def test_observed_escape_prefix_preserves_order_and_payload(self):
        marker = "SUPRA_ARCH_AUTO_ASSESS=persist:active:0:0:clean"
        raw = "before\r\n\x1b[K" + marker + "\r\nafter\n"
        lines = console_lines(raw)
        self.assertEqual(lines, ["before", marker, "after"])
        self.assertEqual(native_observer(lines), "persist:active:0:0:clean")

    def test_missing_duplicate_and_non_marker_prefix_fail(self):
        marker = "SUPRA_ARCH_AUTO_ASSESS=trial:active:0:123:good"
        for raw in ("unrelated", marker + "\n\x1b[K" + marker,
                    "unrelated " + marker, "\x1b[31m" + marker,
                    "\x1b[K unrelated " + marker):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                native_observer(console_lines(raw))

    def test_embedded_escape_not_removed(self):
        marker = "SUPRA_ARCH_AUTO_ASSESS=trial:active:0:\x1b[K123:good"
        self.assertEqual(console_lines(marker), [marker])
        self.assertNotEqual(native_observer(console_lines(marker)),
                            "trial:active:0:123:good")
