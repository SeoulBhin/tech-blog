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


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def write(self, name: str, text: str) -> str:
        path = os.path.join(self.tmp.name, name)
        with open(path, "w", encoding="utf-8", newline="") as f:
            f.write(text)
        return path

    def call(self, *args: str) -> tuple[str, list[str], int]:
        out, err = io.StringIO(), io.StringIO()
        code = run(list(args), out, err)
        return out.getvalue(), err.getvalue().splitlines(), code

    def errlines(self, err: list[str]) -> list[str]:
        return sorted(e.split(":")[0] for e in err)


class SpecExample(Base):
    def test_daily(self) -> None:
        f = self.write("t.csv", EXAMPLE)
        out, err, code = self.call(f)
        self.assertEqual(
            out,
            "Kim\t2026-03-02\t8:00\nKim\t2026-03-03\t3:30\nKim\ttotal\t11:30\n"
            "Lee\t2026-03-02\t4:00\nLee\ttotal\t4:00\n",
        )
        self.assertEqual(self.errlines(err), ["line 5", "line 6"])
        self.assertIn("line 4", err[0] if err[0].startswith("line 5") else err[1])
        self.assertEqual(code, 1)

    def test_summary(self) -> None:
        f = self.write("t.csv", EXAMPLE)
        r = self.write("rates.csv", "name,rate\nKim,12000\n")
        out, err, code = self.call("--rates", r, "--format", "summary", f)
        self.assertEqual(
            out,
            "Kim\t11:30\t0:00\t138000\nLee\t4:00\t0:00\t-\n*\t15:30\t0:00\t138000\n",
        )
        self.assertEqual(code, 1)


class Parsing(Base):
    def test_crlf_comments_blank(self) -> None:
        f = self.write("t.csv", "# c\r\n\r\n  \t\r\n2026-01-01,A b.c-1,08:00,24:00,010\r\n")
        out, err, code = self.call(f)
        self.assertEqual(out, "A b.c-1\t2026-01-01\t15:50\nA b.c-1\ttotal\t15:50\n")
        self.assertEqual((err, code), ([], 0))

    def test_header_only_on_line_1(self) -> None:
        f = self.write("t.csv", "\ndate,name,start,end\n2026-01-01,A,08:00,09:00\n")
        _, err, code = self.call(f)
        self.assertEqual(self.errlines(err), ["line 2"])
        self.assertEqual(code, 1)

    def test_invalid_lines(self) -> None:
        bad = [
            "2026-01-01,A,08:00",
            "2026-01-01,A,08:00,09:00,0,1",
            "2026-13-01,A,08:00,09:00",
            "2026-01-32,A,08:00,09:00",
            "2026-1-01,A,08:00,09:00",
            "2026-01-01,,08:00,09:00",
            "2026-01-01,A_b,08:00,09:00",
            "2026-01-01,A,8:00,09:00",
            "2026-01-01,A,24:00,09:00",
            "2026-01-01,A,08:00,24:01",
            "2026-01-01,A,08:60,09:00",
            "2026-01-01,A,08:00,09:00,-1",
            "2026-01-01,A,08:00,09:00,1.5",
            "2026-01-01,A,08:00,09:00,1 0",
            "2026-01-01,A,08:00,09:00,60",
            "2026-01-01,A,08:00,09:00,61",
        ]
        f = self.write("t.csv", "\n".join(bad) + "\n")
        out, err, code = self.call(f)
        self.assertEqual(out, "")
        self.assertEqual(len(err), len(bad))
        self.assertEqual(code, 1)

    def test_empty_break_field_and_feb_30(self) -> None:
        f = self.write("t.csv", "2026-02-30,A,08:00,09:00,\n")
        out, err, code = self.call(f)
        self.assertEqual(out, "A\t2026-02-30\t1:00\nA\ttotal\t1:00\n")
        self.assertEqual(code, 0)


class Overlap(Base):
    def test_touching_and_cross_midnight(self) -> None:
        f = self.write(
            "t.csv",
            "2026-01-01,A,22:00,02:00\n"
            "2026-01-02,A,01:00,03:00\n"  # different date: not compared
            "2026-01-01,A,20:00,22:00\n"  # touches
            "2026-01-01,A,01:00,02:00\n"  # [60,120) vs [1320,1560): no overlap
            "2026-01-01,B,09:00,10:00\n",
        )
        _, err, code = self.call(f)
        self.assertEqual((err, code), ([], 0))

    def test_rejected_line_not_used(self) -> None:
        f = self.write(
            "t.csv",
            "2026-01-01,A,09:00,12:00\n"
            "2026-01-01,A,11:00,14:00\n"  # overlaps line 1 -> dropped
            "2026-01-01,A,13:00,15:00\n",  # would overlap line 2 only -> ok
        )
        out, err, code = self.call(f)
        self.assertEqual(self.errlines(err), ["line 2"])
        self.assertEqual(out, "A\t2026-01-01\t5:00\nA\ttotal\t5:00\n")

    def test_overlap_checked_before_filters(self) -> None:
        f = self.write("t.csv", "2026-01-01,A,09:00,12:00\n2026-01-01,A,10:00,11:00\n")
        out, err, code = self.call("--person", "B", f)
        self.assertEqual((out, code), ("", 1))


class Filters(Base):
    DATA = (
        "2026-01-01,A,09:00,10:00\n"
        "2026-01-02,A,09:00,10:00\n"
        "2026-01-03,B,09:00,10:00\n"
        "2026-01-03,a,09:00,10:00\n"
    )

    def test_range_and_person(self) -> None:
        f = self.write("t.csv", self.DATA)
        out, _, _ = self.call("--from", "2026-01-02", "--to", "2026-01-03", f)
        self.assertEqual(
            out,
            "A\t2026-01-02\t1:00\nA\ttotal\t1:00\nB\t2026-01-03\t1:00\nB\ttotal\t1:00\n"
            "a\t2026-01-03\t1:00\na\ttotal\t1:00\n",
        )
        out, _, _ = self.call("--person", "a", "--person", "a", "--person", "Z", f)
        self.assertEqual(out, "a\t2026-01-03\t1:00\na\ttotal\t1:00\n")

    def test_reversed_range_is_empty(self) -> None:
        f = self.write("t.csv", self.DATA)
        self.assertEqual(self.call("--from", "2026-02-01", "--to", "2026-01-01", f)[::2], ("", 0))

    def test_summary_empty_output(self) -> None:
        f = self.write("t.csv", self.DATA)
        self.assertEqual(self.call("--format", "summary", "--person", "Q", f)[0], "")


class Summary(Base):
    def test_overtime_and_pay(self) -> None:
        f = self.write(
            "t.csv",
            "2026-01-01,A,08:00,18:00\n"  # 600 -> 120 ot
            "2026-01-01,A,19:00,19:07\n"  # same day: 607 -> 127 ot
            "2026-01-02,A,09:00,09:01\n"  # 1 min
            "2026-01-01,B,09:00,10:00\n",
        )
        r = self.write("r.csv", "A,1001\n")
        out, err, code = self.call("--format", "summary", "--rates", r, f)
        # day1: (480*1001*2 + 127*1001*3)//120 = (960960+381381)//120 = 11186
        # day2: (1*1001*2)//120 = 16
        self.assertEqual(
            out, "A\t10:08\t2:07\t11202\nB\t1:00\t0:00\t-\n*\t11:08\t2:07\t11202\n"
        )
        self.assertEqual(code, 0)

    def test_no_rates_dash(self) -> None:
        f = self.write("t.csv", "2026-01-01,A,08:00,09:00\n")
        out, _, _ = self.call("--format", "summary", f)
        self.assertEqual(out, "A\t1:00\t0:00\t-\n*\t1:00\t0:00\t-\n")


class Rates(Base):
    def test_rate_errors(self) -> None:
        f = self.write("t.csv", "2026-01-01,A,08:00,09:00\n")
        r = self.write(
            "r.csv",
            "name,rate\nA,0120\nA,999\nB,0\nC,1000001\nD,1,2\nE,1.5\nF\n#x\nG , 1000000\n",
        )
        out, err, code = self.call("--format", "summary", "--rates", r, f)
        self.assertEqual(out, "A\t1:00\t0:00\t120\n*\t1:00\t0:00\t120\n")
        self.assertEqual(len(err), 6)
        self.assertTrue(all(e.startswith("rates line ") for e in err))
        self.assertEqual(code, 1)

    def test_rates_validated_in_daily(self) -> None:
        f = self.write("t.csv", "2026-01-01,A,08:00,09:00\n")
        r = self.write("r.csv", "A,x\n")
        out, err, code = self.call("--rates", r, f)
        self.assertEqual(out, "A\t2026-01-01\t1:00\nA\ttotal\t1:00\n")
        self.assertEqual((len(err), code), (1, 1))


class Usage(Base):
    def test_usage_errors(self) -> None:
        f = self.write("t.csv", "2026-01-01,A,08:00,09:00\n")
        missing = os.path.join(self.tmp.name, "nope.csv")
        cases = [
            [],
            [missing],
            ["--rates", missing, f],
            ["--bogus", f],
            [f, "--from"],
            ["--from"],
            ["--from", "2026-1-1", f],
            ["--person", " A", "--person", "A_", f],
            ["--person", "", f],
            ["--format", "csv", f],
            ["--from", "2026-01-01", "--from", "2026-01-01", f],
            ["--format", "daily", "--format", "daily", f],
            [f, f],
        ]
        for args in cases:
            with self.subTest(args=args):
                out, err, code = self.call(*args)
                self.assertEqual((out, code), ("", 2))
                self.assertTrue(err)

    def test_person_with_spaces_is_valid_but_untrimmed(self) -> None:
        f = self.write("t.csv", "2026-01-01,A,08:00,09:00\n")
        self.assertEqual(self.call("--person", " A", f)[::2], ("", 0))


if __name__ == "__main__":
    unittest.main()
