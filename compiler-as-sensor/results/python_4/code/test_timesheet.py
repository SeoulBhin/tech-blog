import io
import os
import tempfile
import unittest

import timesheet

EXAMPLE = (
    "date,name,start,end,break\n"
    "2026-03-02,Kim,09:00,18:00,60\n"
    "2026-03-02, Lee ,22:00,02:00\n"
    "2026-03-03,Kim,09:00,12:30\n"
    "2026-03-03,Kim,12:00,13:00\n"
    "2026-03-04,Lee,10:00,10:00\n"
)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def file(self, content, name="data.csv"):
        path = os.path.join(self.tmp.name, name)
        with open(path, "w", encoding="utf-8", newline="") as f:
            f.write(content)
        return path

    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        code = timesheet.run(list(args), out, err)
        return code, out.getvalue(), err.getvalue()

    def error_lines(self, err):
        return sorted(int(l.split(":")[0].split()[-1]) for l in err.splitlines()
                      if l.startswith("line "))


class ExampleTests(Base):
    def test_daily(self):
        code, out, err = self.run_cli(self.file(EXAMPLE))
        self.assertEqual(out, "Kim\t2026-03-02\t8:00\nKim\t2026-03-03\t3:30\n"
                              "Kim\ttotal\t11:30\nLee\t2026-03-02\t4:00\nLee\ttotal\t4:00\n")
        self.assertEqual(self.error_lines(err), [5, 6])
        self.assertEqual(code, 1)

    def test_summary(self):
        rates = self.file("name,rate\nKim,12000\n", "rates.csv")
        code, out, err = self.run_cli("--rates", rates, "--format", "summary",
                                      self.file(EXAMPLE))
        self.assertEqual(out, "Kim\t11:30\t0:00\t138000\nLee\t4:00\t0:00\t-\n"
                              "*\t15:30\t0:00\t138000\n")
        self.assertEqual(code, 1)


class ParsingTests(Base):
    def test_crlf_comments_blank(self):
        p = self.file("# c\r\n\r\n  \t\r\n2026-01-01,A,09:00,10:00\r\n")
        code, out, err = self.run_cli(p)
        self.assertEqual((code, out, err), (0, "A\t2026-01-01\t1:00\nA\ttotal\t1:00\n", ""))

    def test_header_only_first_line(self):
        p = self.file("\ndate,name,start,end\n")
        code, out, err = self.run_cli(p)
        self.assertEqual(self.error_lines(err), [2])
        self.assertEqual(code, 1)

    def test_invalid_fields(self):
        bad = [
            "2026-01-01,A,09:00",               # 3 fields
            "2026-01-01,A,09:00,10:00,0,1",     # 6 fields
            "2026-13-01,A,09:00,10:00",
            "2026-01-32,A,09:00,10:00",
            "2026-1-01,A,09:00,10:00",
            "2026-01-01,,09:00,10:00",
            "2026-01-01,A_b,09:00,10:00",
            "2026-01-01,A,9:00,10:00",
            "2026-01-01,A,24:00,10:00",
            "2026-01-01,A,09:00,24:01",
            "2026-01-01,A,09:60,10:00",
            "2026-01-01,A,09:00,10:00,-5",
            "2026-01-01,A,09:00,10:00,1.5",
            "2026-01-01,A,09:00,10:00,1 0",
            "2026-01-01,A,09:00,10:00,60",      # break == length
            "2026-01-01,A,09:00,10:00,٣",       # non-ASCII digit
        ]
        p = self.file("\n".join(bad) + "\n")
        code, out, err = self.run_cli(p)
        self.assertEqual(out, "")
        self.assertEqual(self.error_lines(err), list(range(1, len(bad) + 1)))
        self.assertEqual(code, 1)

    def test_valid_edge_values(self):
        p = self.file("2026-02-31,Mr. A-b 2,00:00,24:00,010\n"
                      "2026-02-30,X,09:00,10:00,\n")
        code, out, err = self.run_cli(p)
        self.assertEqual(code, 0, err)
        self.assertIn("Mr. A-b 2\t2026-02-31\t23:50\n", out)
        self.assertIn("X\t2026-02-30\t1:00\n", out)

    def test_overlap_rules(self):
        p = self.file(
            "2026-01-01,A,22:00,02:00\n"     # [1320,1560)
            "2026-01-01,A,01:00,01:30\n"     # [60,90) ok
            "2026-01-01,A,23:00,23:30\n"     # overlaps 1 -> error
            "2026-01-01,A,02:00,03:00\n"     # [120,180) ok
            "2026-01-02,A,01:00,02:00\n"     # different date ok
            "2026-01-01,B,22:30,23:00\n"     # other person ok
            "2026-01-03,A,09:00,09:00\n"     # error, not used
            "2026-01-03,A,08:00,10:00\n"     # ok
            "2026-01-03,A,10:00,11:00\n"     # touching ok
        )
        code, out, err = self.run_cli(p)
        self.assertEqual(self.error_lines(err), [3, 7])
        self.assertIn("A\t2026-01-01\t5:30\n", out)

    def test_discarded_overlap_not_used(self):
        p = self.file("2026-01-01,A,09:00,10:00\n"
                      "2026-01-01,A,09:30,11:00\n"
                      "2026-01-01,A,10:30,12:00\n")
        code, out, err = self.run_cli(p)
        self.assertEqual(self.error_lines(err), [2])
        self.assertIn("A\ttotal\t2:30\n", out)

    def test_case_sensitive_sort(self):
        p = self.file("2026-01-01,kim,09:00,10:00\n2026-01-01,Kim,09:00,10:00\n"
                      "2026-01-01,Lee,09:00,10:00\n")
        _, out, _ = self.run_cli(p)
        names = [l.split("\t")[0] for l in out.splitlines() if "total" in l]
        self.assertEqual(names, ["Kim", "Lee", "kim"])


class FilterTests(Base):
    def test_from_to_person(self):
        p = self.file("2026-01-01,A,09:00,10:00\n2026-01-02,A,09:00,10:00\n"
                      "2026-01-03,A,09:00,10:00\n2026-01-02,B,09:00,10:00\n")
        _, out, _ = self.run_cli("--from", "2026-01-02", "--to", "2026-01-02",
                                 "--person", "A", "--person", "A", "--person", "Z", p)
        self.assertEqual(out, "A\t2026-01-02\t1:00\nA\ttotal\t1:00\n")

    def test_reversed_range_empty(self):
        p = self.file("2026-01-01,A,09:00,10:00\n")
        code, out, err = self.run_cli("--from", "2026-02-01", "--to", "2026-01-01",
                                      "--format", "summary", p)
        self.assertEqual((code, out, err), (0, "", ""))

    def test_validation_ignores_filters(self):
        p = self.file("2026-01-01,A,09:00,10:00\n2026-05-01,B,09:00,10:00\n"
                      "2026-05-01,B,09:30,10:30\n")
        code, out, err = self.run_cli("--person", "A", p)
        self.assertEqual(self.error_lines(err), [3])
        self.assertEqual(code, 1)


class SummaryTests(Base):
    def test_overtime_and_pay(self):
        p = self.file("2026-01-01,A,08:00,18:00,30\n"   # 570 -> ot 90
                      "2026-01-02,A,09:00,10:01\n"      # 61
                      "2026-01-01,B,09:00,10:00\n")
        r = self.file("A,10001\n", "r.csv")
        code, out, _ = self.run_cli("--format", "summary", "--rates", r, p)
        day1 = (480 * 10001 * 2 + 90 * 10001 * 3) // 120
        day2 = (61 * 10001 * 2) // 120
        self.assertEqual(out, f"A\t10:31\t1:30\t{day1 + day2}\nB\t1:00\t0:00\t-\n"
                              f"*\t11:31\t1:30\t{day1 + day2}\n")
        self.assertEqual(code, 0)

    def test_no_rates(self):
        p = self.file("2026-01-01,A,09:00,10:00\n")
        _, out, _ = self.run_cli("--format", "summary", p)
        self.assertEqual(out, "A\t1:00\t0:00\t-\n*\t1:00\t0:00\t-\n")

    def test_rates_errors(self):
        r = self.file("name,rate\nA,100\nA,200\nB,0\nC,1000001\nD,1,2\nE,0050\n"
                      "F_x,10\n\n# c\nname,rate\n", "r.csv")
        p = self.file("2026-01-01,A,09:00,10:00\n2026-01-01,E,09:00,10:00\n")
        code, out, err = self.run_cli("--format", "summary", "--rates", r, p)
        bad = sorted(int(l.split(":")[0].split()[-1]) for l in err.splitlines())
        self.assertEqual(bad, [3, 4, 5, 6, 8, 11])
        self.assertIn("A\t1:00\t0:00\t100\n", out)
        self.assertIn("E\t1:00\t0:00\t50\n", out)
        self.assertEqual(code, 1)

    def test_rates_checked_in_daily(self):
        r = self.file("A,x\n", "r.csv")
        p = self.file("2026-01-01,A,09:00,10:00\n")
        code, out, err = self.run_cli("--rates", r, p)
        self.assertEqual(code, 1)
        self.assertEqual(out, "A\t2026-01-01\t1:00\nA\ttotal\t1:00\n")
        self.assertTrue(err.startswith("rates line 1:"))


class UsageTests(Base):
    def test_usage_errors(self):
        p = self.file("2026-01-01,A,09:00,10:00\n")
        cases = [
            [],
            ["--from"],
            ["--bogus", p],
            ["--from", "2026-1-01", p],
            ["--from", "2026-01-01", "--from", "2026-01-01", p],
            ["--format", "weekly", p],
            ["--format", "daily", "--format", "daily", p],
            ["--person", "", p],
            ["--person", "a,b", p],
            ["--person", "A", p, "extra"],
            [p, "--person", "A"],
            [os.path.join(self.tmp.name, "missing.csv")],
            ["--rates", os.path.join(self.tmp.name, "missing.csv"), p],
            [self.tmp.name],
        ]
        for args in cases:
            with self.subTest(args=args):
                code, out, err = self.run_cli(*args)
                self.assertEqual(code, 2)
                self.assertEqual(out, "")
                self.assertNotEqual(err, "")

    def test_person_not_stripped(self):
        p = self.file("2026-01-01,A,09:00,10:00\n")
        code, out, _ = self.run_cli("--person", " A", p)
        self.assertEqual((code, out), (0, ""))


if __name__ == "__main__":
    unittest.main()
