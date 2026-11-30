from __future__ import annotations

import io
import os
import tempfile
import unittest

from timesheet import main

EXAMPLE = (
    "date,name,start,end,break\n"
    "2026-03-02,Kim,09:00,18:00,60\n"
    "2026-03-02, Lee ,22:00,02:00\n"
    "2026-03-03,Kim,09:00,12:30\n"
    "2026-03-03,Kim,12:00,13:00\n"
    "2026-03-04,Lee,10:00,10:00\n"
)


class TimesheetTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def write(self, name: str, content: str) -> str:
        path = os.path.join(self.tmp.name, name)
        with open(path, "w", encoding="utf-8", newline="") as f:
            f.write(content)
        return path

    def run_cli(self, *args: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        code = main(list(args), out, err)
        return code, out.getvalue(), err.getvalue()

    def error_lines(self, err: str) -> list[int]:
        return sorted(int(ln.split()[1].rstrip(":")) for ln in err.splitlines())

    # --- spec example
    def test_example_daily(self) -> None:
        f = self.write("t.csv", EXAMPLE)
        code, out, err = self.run_cli(f)
        self.assertEqual(code, 1)
        self.assertEqual(
            out,
            "Kim\t2026-03-02\t8:00\nKim\t2026-03-03\t3:30\nKim\ttotal\t11:30\n"
            "Lee\t2026-03-02\t4:00\nLee\ttotal\t4:00\n",
        )
        self.assertEqual(self.error_lines(err), [5, 6])

    def test_example_summary(self) -> None:
        f = self.write("t.csv", EXAMPLE)
        r = self.write("r.csv", "name,rate\nKim,12000\n")
        code, out, _ = self.run_cli("--rates", r, "--format", "summary", f)
        self.assertEqual(code, 1)
        self.assertEqual(
            out,
            "Kim\t11:30\t0:00\t138000\nLee\t4:00\t0:00\t-\n*\t15:30\t0:00\t138000\n",
        )

    # --- validation
    def test_field_rules(self) -> None:
        f = self.write(
            "t.csv",
            "2026-13-01,A,09:00,10:00\n"  # 1 bad month
            "2026-01-1,A,09:00,10:00\n"  # 2 bad date
            "2026-01-01,A_b,09:00,10:00\n"  # 3 bad name
            "2026-01-01,A,24:00,10:00\n"  # 4 start 24:00
            "2026-01-01,A,09:00,24:01\n"  # 5 bad end
            "2026-01-01,A,09:00,10:00,-5\n"  # 6 bad break
            "2026-01-01,A,09:00,10:00,60\n"  # 7 break == length
            "2026-01-01,A,09:00\n"  # 8 3 fields
            "2026-01-01,A,9:00,10:00\n"  # 9 1-digit hour
            "date,x\n"  # 10 not first line
            "2026-02-31,B.c-d e,20:00,24:00,010\n"  # ok
            "2026-02-31,B.c-d e,00:00,01:00,\n"  # ok
        )
        code, out, err = self.run_cli(f)
        self.assertEqual(code, 1)
        self.assertEqual(self.error_lines(err), list(range(1, 11)))
        self.assertEqual(out, "B.c-d e\t2026-02-31\t4:50\nB.c-d e\ttotal\t4:50\n")

    def test_overlap_and_midnight(self) -> None:
        f = self.write(
            "t.csv",
            "\r\n# comment\r\n"
            "2026-01-01,A,22:00,02:00\r\n"  # 3 [1320,1560)
            "2026-01-01,A,01:00,02:00\r\n"  # 4 [60,120) ok
            "2026-01-02,A,01:00,03:00\r\n"  # 5 different date ok
            "2026-01-01,A,21:00,22:00\r\n"  # 6 touches ok
            "2026-01-01,A,21:30,23:00\r\n"  # 7 overlaps
            "2026-01-01,a,22:00,23:00\r\n",  # 8 different person
        )
        code, out, err = self.run_cli(f)
        self.assertEqual(code, 1)
        self.assertEqual(self.error_lines(err), [7])
        self.assertIn("A\t2026-01-01\t6:00\n", out)

    def test_rejected_line_not_used_for_overlap(self) -> None:
        f = self.write(
            "t.csv",
            "2026-01-01,A,09:00,12:00\n"
            "2026-01-01,A,11:00,14:00\n"  # rejected
            "2026-01-01,A,12:00,14:00\n",  # ok
        )
        code, out, err = self.run_cli(f)
        self.assertEqual(self.error_lines(err), [2])
        self.assertEqual(out, "A\t2026-01-01\t5:00\nA\ttotal\t5:00\n")

    # --- filters
    def test_filters(self) -> None:
        f = self.write(
            "t.csv",
            "2026-01-01,A,09:00,10:00\n2026-01-02,A,09:00,10:00\n"
            "2026-01-03,B,09:00,10:00\n2026-01-02,C,09:00,10:00\n",
        )
        code, out, _ = self.run_cli(
            "--person", "A", "--to", "2026-01-02", "--from", "2026-01-02",
            "--person", "A", "--person", "Z", f,
        )
        self.assertEqual(code, 0)
        self.assertEqual(out, "A\t2026-01-02\t1:00\nA\ttotal\t1:00\n")
        code, out, _ = self.run_cli("--from", "2026-02-01", "--to", "2026-01-01",
                                    "--format", "summary", f)
        self.assertEqual((code, out), (0, ""))

    # --- summary
    def test_overtime_and_pay(self) -> None:
        f = self.write(
            "t.csv",
            "2026-01-01,A,08:00,18:30,30\n"  # 600 -> ot 120
            "2026-01-02,A,09:00,09:07\n"  # 7 min
            "2026-01-01,B,09:00,10:00\n",
        )
        r = self.write("r.csv", "A,1001\nA,5\nB,0\nC,abc\nD,1,2\n")
        code, out, err = self.run_cli("--format", "summary", "--rates", r, f)
        self.assertEqual(code, 1)
        self.assertEqual(err.count("rates line"), 4)
        # day1: (480*1001*2 + 120*1001*3)//120 = 11011; day2: 7*1001*2//120 = 116
        self.assertEqual(
            out, "A\t10:07\t2:00\t11127\nB\t1:00\t0:00\t-\n*\t11:07\t2:00\t11127\n"
        )

    def test_summary_no_rates(self) -> None:
        f = self.write("t.csv", "2026-01-01,A,09:00,10:00\n")
        code, out, _ = self.run_cli("--format", "summary", f)
        self.assertEqual((code, out), (0, "A\t1:00\t0:00\t-\n*\t1:00\t0:00\t-\n"))

    def test_rates_errors_count_in_daily(self) -> None:
        f = self.write("t.csv", "2026-01-01,A,09:00,10:00\n")
        r = self.write("r.csv", "name,rate\nA,1000001\n")
        code, out, err = self.run_cli("--rates", r, f)
        self.assertEqual(code, 1)
        self.assertEqual(out, "A\t2026-01-01\t1:00\nA\ttotal\t1:00\n")
        self.assertTrue(err.startswith("rates line 2:"))

    # --- usage errors
    def test_usage_errors(self) -> None:
        f = self.write("t.csv", "2026-01-01,A,09:00,10:00\n")
        cases = [
            [],
            ["--from"],
            ["--from", "2026-1-01", f],
            ["--person", " ", "--person", "A_", f],
            ["--format", "weekly", f],
            ["--to", "2026-01-01", "--to", "2026-01-02", f],
            ["--bogus", f],
            [f, "extra"],
            [f, "--format", "summary"],
            [os.path.join(self.tmp.name, "nope.csv")],
            ["--rates", os.path.join(self.tmp.name, "nope.csv"), f],
        ]
        for args in cases:
            with self.subTest(args=args):
                code, out, err = self.run_cli(*args)
                self.assertEqual(code, 2)
                self.assertEqual(out, "")
                self.assertNotEqual(err, "")


if __name__ == "__main__":
    unittest.main()
