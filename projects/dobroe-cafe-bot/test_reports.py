import unittest
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from reports import normalize, read_reports, record


class ReportsTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.file = Path(tmp.name) / "reports.xlsx"
        self.when = datetime(2026, 1, 1, 8)
        self.worker = dict(first_name="Тест", middle_name="", last_name="Демо",
                           phone_number="0" * 10, kindergarten_number="01")

    def write(self, **kw):
        return record(self.file, self.worker, 12, 9, now=self.when, **kw)

    def test_formats(self):
        self.assertEqual(normalize("8" + "0" * 10), normalize("+7" + "0" * 10))
        with self.assertRaises(ValueError):
            normalize("123")

    def test_duplicate(self):
        self.write()
        with self.assertRaises(ValueError):
            self.write()
        self.assertEqual(len(read_reports(self.file)), 1)

    def test_edit(self):
        self.write()
        record(self.file, self.worker, 7, 0, update=True, now=self.when)
        saved = read_reports(self.file)
        self.assertEqual(len(saved), 1)
        self.assertEqual(saved.iloc[0].yasli_count, 7)
        self.assertEqual(saved.iloc[0].kindergarten_number, "01")

    def test_edit_missing(self):
        with self.assertRaises(ValueError):
            self.write(update=True)
        self.assertFalse(self.file.exists())

    def test_dates(self):
        self.write()
        self.when += timedelta(days=1)
        self.write()
        self.assertEqual(len(read_reports(self.file)), 2)

    def test_limits(self):
        for value in (True, 1.5, 1001, -1):
            with self.assertRaises(ValueError):
                record(self.file, self.worker, value, 0)

    def test_formula(self):
        self.worker['last_name'] = '=2+2'
        with self.assertRaises(ValueError):
            self.write()


if __name__ == "__main__":
    unittest.main()
