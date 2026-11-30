from __future__ import annotations

import io
import os
import tempfile
import unittest

from timesheet import run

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

    def write(self, name: str, text: str) -> str:
        path = os.path.join(self.tmp.name, name)
        with open(path, "w", encoding="utf-8", newline="") as fh:
            fh.write(text)
        return path

    def call(self, *args: str) -> tuple[int, str, list[str]]:
        out, err = io.StringIO(), io.StringIO()
        code = run(list(args), out, err)
        return code, out.getvalue(), err.getvalue().splitlines()

    def lines_with_prefix(self, err: list[str], prefix: str) -> list[str]:
        return sorted(e.split(":")[0] for e in err if e.startswith(prefix))

    def test_example_daily(self) -> None:
        f = self.write("w.csv", EXAMPLE)
        code, out, err = self.call(f)
        self.assertEqual(code, 1)
        self.assertEqual(
            out,
            "Kim\t2026-03-02\t8:00\nKim\t2026-03-03\t3:30\nKim\ttotal\t11:30\n"
            "Lee\t2026-03-02\t4:00\nLee\ttotal\t4:00\n",
        )
        self.assertEqual(self.lines_with_prefix(err, "line"), ["line 5", "line 6"])

    def test_example_summary(self) -> None:
        f = self.write("w.csv", EXAMPLE)
        r = self.write("rates.csv", "name,rate\nKim,12000\n")
        code, out, err = self.call("--rates", r, "--format", "summary", f)
        self.assertEqual(code, 1)
        self.assertEqual(
            out,
            "Kim\t11:30\t0:00\t138000\nLee\t4:00\t0:00\t-\n*\t15:30\t0:00\t138000\n",
        )

    def test_overtime_and_pay_floor(self) -> None:
        f = self.write("w.csv", "2026-01-01,A,08:00,18:01\n2026-01-01,a,09:00,10:00\n")
        r = self.write("r.csv", "A,1001\n")
        code, out, _ = self.call("--format", "summary", "--rates", r, f)
        self.assertEqual(code, 0)
        # A: 601 min, overtime 121. pay = (480*1001*2 + 121*1001*3)//120
        pay = (480 * 1001 * 2 + 121 * 1001 * 3) // 120
        self.assertEqual(
            out,
            f"A\t10:01\t2:01\t{pay}\na\t1:00\t0:00\t-\n*\t11:01\t2:01\t{pay}\n",
        )

    def test_summary_without_rates(self) -> None:
        f = self.write("w.csv", "2026-01-01,A,08:00,09:00\n")
        _, out, _ = self.call("--format", "summary", f)
        self.assertEqual(out, "A\t1:00\t0:00\t-\n*\t1:00\t0:00\t-\n")

    def test_validation_errors(self) -> None:
        text = (
            "\n"                                   # 1 blank
            "  # comment\n"                        # 2
            "date,name,start,end\n"                # 3 not header -> error
            "2026-13-01,A,09:00,10:00\n"           # 4 bad month
            "2026-01-01,A_b,09:00,10:00\n"         # 5 bad name
            "2026-01-01,A,24:00,10:00\n"           # 6 bad start
            "2026-01-01,A,09:00,24:01\n"           # 7 bad end
            "2026-01-01,A,09:00,10:00,+5\n"        # 8 bad break
            "2026-01-01,A,09:00,10:00,60\n"        # 9 break == length
            "2026-01-01,A,09:00\n"                 # 10 fields
            "2026-01-01,A,9:00,10:00\n"            # 11 time format
            "2026-01-01,A,22:00,24:00,010\r\n"     # 12 ok 1:50
            "2026-01-01,A,09:00,10:00,\n"          # 13 ok 1:00 (empty break)
        )
        f = self.write("w.csv", text)
        code, out, err = self.call(f)
        self.assertEqual(code, 1)
        self.assertEqual(out, "A\t2026-01-01\t2:50\nA\ttotal\t2:50\n")
        nums = sorted(int(e.split(":")[0].split()[1]) for e in err)
        self.assertEqual(nums, [3, 4, 5, 6, 7, 8, 9, 10, 11])

    def test_overlap_rules(self) -> None:
        text = (
            "2026-01-01,A,22:00,02:00\n"   # 1 [1320,1560)
            "2026-01-01,A,23:00,23:30\n"   # 2 overlaps 1
            "2026-01-02,A,01:00,03:00\n"   # 3 different date -> ok
            "2026-01-01,A,20:00,22:00\n"   # 4 touches -> ok
            "2026-01-01,A,21:00,21:30\n"   # 5 overlaps 4
            "2026-01-01,B,23:00,23:30\n"   # 6 other person ok
            "2026-01-01,A,10:00,12:00\n"   # 7 ok
            "2026-01-01,A,11:00,13:00\n"   # 8 overlaps 7 -> dropped
            "2026-01-01,A,12:30,13:00\n"   # 9 ok (8 dropped)
        )
        f = self.write("w.csv", text)
        code, out, err = self.call("--person", "A", f)
        self.assertEqual(code, 1)
        self.assertEqual(sorted(e.split(":")[0] for e in err), ["line 2", "line 5", "line 8"])
        self.assertEqual(
            out, "A\t2026-01-01\t8:30\nA\t2026-01-02\t2:00\nA\ttotal\t10:30\n"
        )

    def test_filters(self) -> None:
        text = (
            "2026-01-01,A,09:00,10:00\n"
            "2026-01-02,B,09:00,10:00\n"
            "2026-01-03,a,09:00,10:00\n"
        )
        f = self.write("w.csv", text)
        _, out, _ = self.call("--from", "2026-01-02", "--to", "2026-01-03", f)
        self.assertEqual(out, "B\t2026-01-02\t1:00\nB\ttotal\t1:00\na\t2026-01-03\t1:00\na\ttotal\t1:00\n")
        _, out, _ = self.call("--person", "A", "--person", "A", "--person", "Zed", f)
        self.assertEqual(out, "A\t2026-01-01\t1:00\nA\ttotal\t1:00\n")
        code, out, _ = self.call("--from", "2026-02-01", "--to", "2026-01-01", f)
        self.assertEqual((code, out), (0, ""))
        code, out, _ = self.call("--format", "summary", "--person", "Nobody", f)
        self.assertEqual((code, out), (0, ""))

    def test_rates_errors(self) -> None:
        f = self.write("w.csv", "2026-01-01,A,09:00,10:00\n")
        r = self.write(
            "r.csv",
            "name,rate\nA,120\nA,999\nB,0\nC,1000001\nD,1,2\nE,1.5\nF,0001\n",
        )
        code, out, err = self.call("--rates", r, "--format", "summary", f)
        self.assertEqual(code, 1)
        self.assertEqual(out, "A\t1:00\t0:00\t120\n*\t1:00\t0:00\t120\n")
        self.assertEqual(
            sorted(e.split(":")[0] for e in err),
            ["rates line 3", "rates line 4", "rates line 5", "rates line 6", "rates line 7"],
        )
        code, out, _ = self.call("--rates", r, f)
        self.assertEqual((code, out), (1, "A\t2026-01-01\t1:00\nA\ttotal\t1:00\n"))

    def test_usage_errors(self) -> None:
        f = self.write("w.csv", "2026-01-01,A,09:00,10:00\n")
        missing = os.path.join(self.tmp.name, "nope.csv")
        cases: list[list[str]] = [
            [],
            [missing],
            ["--rates", missing, f],
            ["--bogus", f],
            ["--from"],
            ["--from", "2026-1-01", f],
            ["--person", "a_b", f],
            ["--person", "", f],
            ["--format", "csv", f],
            ["--from", "2026-01-01", "--from", "2026-01-01", f],
            ["--format", "daily", "--format", "daily", f],
            [f, "extra"],
            [f, "--from", "2026-01-01"],
        ]
        for args in cases:
            with self.subTest(args=args):
                code, out, err = self.call(*args)
                self.assertEqual(code, 2)
                self.assertEqual(out, "")
                self.assertTrue(err)


if __name__ == "__main__":
    unittest.main()
