import unittest
from io import StringIO
from daily import summarize


def run(rows):
    out, err = StringIO(), StringIO()
    summarize(StringIO("date,value\n" + rows), out, err)
    return out.getvalue().splitlines()[1:], err.getvalue().splitlines()


class DailyTests(unittest.TestCase):
    def test_groups(self):
        rows, _ = run("2026-12-02,1\n2026-12-01,2\n2026-12-02,4\n")
        self.assertEqual(rows, ["2026-12-01,2.0,1,0,0", "2026-12-02,2.5,2,0,0"])

    def test_missing(self):
        rows, errors = run("2026-12-01,\n2026-12-01,null\n2026-12-01,6\n")
        self.assertEqual(rows, ["2026-12-01,6.0,1,2,0"])
        self.assertEqual(errors, ["invalid rows: 0"])

    def test_bad_number(self):
        rows, errors = run("2026-12-01,abc\n2026-12-01,3\n")
        self.assertEqual(rows, ["2026-12-01,3.0,1,0,1"])
        self.assertEqual(errors, ["line 2: ['2026-12-01', 'abc']: expected finite number", "invalid rows: 1"])

    def test_bad_date(self):
        rows, errors = run("2026-13-40,99\n")
        self.assertEqual(rows, [])
        self.assertEqual(errors, ["line 2: ['2026-13-40', '99']: invalid date", "invalid rows: 1"])
