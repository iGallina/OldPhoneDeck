import datetime
import pathlib
import tempfile
import unittest

from tvd.usage import UsageLedger

D = datetime.datetime


class Ledger(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = pathlib.Path(self.tmp.name) / "sub" / "usage.jsonl"
        self.l = UsageLedger(self.path)

    def test_missing_file_reads_zero(self):
        self.assertEqual(self.l.used_seconds(datetime.date(2026, 12, 9), "a"), 0)

    def test_append_and_read_back_per_child_and_day(self):
        self.l.add(D(2026, 12, 9, 15, 0), 15, ["a"])
        self.l.add(D(2026, 12, 9, 15, 0, 15), 15, ["a", "b"])
        self.l.add(D(2026, 12, 10, 15, 0), 99, ["a"])
        day = datetime.date(2026, 12, 9)
        self.assertEqual(self.l.used_seconds(day, "a"), 30)
        self.assertEqual(self.l.used_seconds(day, "b"), 15)
        self.assertEqual(self.l.used_seconds(day, "c"), 0)

    def test_block_window_filters_by_time(self):
        self.l.add(D(2026, 12, 9, 9, 0), 10, ["a"])
        self.l.add(D(2026, 12, 9, 15, 0), 20, ["a"])
        day = datetime.date(2026, 12, 9)
        self.assertEqual(self.l.used_seconds(day, "a", datetime.time(14), datetime.time(20)), 20)

    def test_partial_trailing_line_is_survived(self):
        self.l.add(D(2026, 12, 9, 15, 0), 15, ["a"])
        with open(str(self.path), "ab") as f:
            f.write(b'{"at": "2026-12-09T15:0')  # crash mid-write, no newline
        self.l.add(D(2026, 12, 9, 15, 1), 15, ["a"])
        self.assertEqual(self.l.used_seconds(datetime.date(2026, 12, 9), "a"), 30)


if __name__ == "__main__":
    unittest.main()
