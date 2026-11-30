from __future__ import annotations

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
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def write(self, name: str, text: str) -> str:
        path = os.path.join(self.tmp.name, name)
        with open(path, "w", encoding="utf-8", newline="") as f:
            f.write(text)
        return path

    def run_cli(self, *args: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        code = timesheet.run(list(args), out, err)
        return code, out.getvalue(), err.getvalue()

    def error_lines(self, err: str) -> list[int]:
        return sorted(int(ln.split(":")[0].split()[-1]) for ln in err.splitlines())


class ExampleTests(Base):
    def test_daily(self) -> None:
        f = self.write("in.csv", EXAMPLE)
        code, out, err = self.run_cli(f)
        self.assertEqual(code, 1)
        self.assertEqual(
            out,
            "Kim\t2026-03-02\t8:00\nKim\t2026-03-03\t3:30\nKim\ttotal\t11:30\n"
            "Lee\t2026-03-02\t4:00\nLee\ttotal\t4:00\n",
        )
        self.assertEqual(self.error_lines(err), [5, 6])
        self.assertIn("line 5: overlaps line 4", err)

    def test_summary(self) -> None:
        f = self.write("in.csv", EXAMPLE)
        r = self.write("rates.csv", "name,rate\nKim,12000\n")
        code, out, _ = self.run_cli("--rates", r, "--format", "summary", f)
        self.assertEqual(code, 1)
        self.assertEqual(
            out,
            "Kim\t11:30\t0:00\t138000\nLee\t4:00\t0:00\t-\n*\t15:30\t0:00\t138000\n",
        )


class ParsingTests(Base):
    def check_errors(self, text: str, expected: list[int]) -> str:
        f = self.write("in.csv", text)
        code, out, err = self.run_cli(f)
        self.assertEqual(self.error_lines(err), expected)
        self.assertEqual(code, 1 if expected else 0)
        return out

    def test_crlf_blank_comment(self) -> None:
        out = self.check_errors(
            "\r\n  # note\r\n\t\r\n2026-01-01,A,09:00,10:00\r\n", []
        )
        self.assertEqual(out, "A\t2026-01-01\t1:00\nA\ttotal\t1:00\n")

    def test_header_only_on_first_line(self) -> None:
        self.check_errors("2026-01-01,A,09:00,10:00\ndate,name,start,end\n", [2])
        self.check_errors("  date,x\n2026-01-01,A,09:00,10:00\n", [])

    def test_invalid_fields(self) -> None:
        bad = [
            "2026-01-01,A,09:00",
            "2026-01-01,A,09:00,10:00,0,1",
            "2026-13-01,A,09:00,10:00",
            "2026-01-32,A,09:00,10:00",
            "2026-1-01,A,09:00,10:00",
            "2026-01-01,,09:00,10:00",
            "2026-01-01,K_m,09:00,10:00",
            "2026-01-01,A,9:00,10:00",
            "2026-01-01,A,24:00,10:00",
            "2026-01-01,A,09:60,10:00",
            "2026-01-01,A,09:00,24:01",
            "2026-01-01,A,09:00,10:00,-1",
            "2026-01-01,A,09:00,10:00,1.0",
            "2026-01-01,A,09:00,10:00,1 0",
            "2026-01-01,A,09:00,10:00,60",
            "2026-01-01,A,09:00,10:00,61",
            "2026-01-01,A,09:00,09:00",
            "2026-01-01,A,09:00,10:00,１",
        ]
        self.check_errors("\n".join(bad) + "\n", list(range(1, len(bad) + 1)))

    def test_valid_edge_cases(self) -> None:
        out = self.check_errors(
            "2026-02-31,a b.c-D,00:00,24:00,010\n"
            "2026-02-30,B,23:00,00:30,\n",
            [],
        )
        self.assertEqual(
            out,
            "B\t2026-02-30\t1:30\nB\ttotal\t1:30\n"
            "a b.c-D\t2026-02-31\t23:50\na b.c-D\ttotal\t23:50\n",
        )

    def test_overlap_rules(self) -> None:
        self.check_errors(
            "2026-01-01,A,09:00,12:00\n"
            "2026-01-01,A,12:00,13:00\n"  # touching: ok
            "2026-01-01,A,11:59,12:01\n"  # overlaps -> dropped
            "2026-01-01,A,11:00,11:30\n"  # overlaps line 1
            "2026-01-01,B,09:00,12:00\n"  # other person
            "2026-01-01,A,22:00,02:00\n"
            "2026-01-02,A,00:00,03:00\n"  # different date
            "2026-01-01,A,23:00,23:30\n",  # inside overnight
            [3, 4, 8],
        )

    def test_dropped_line_not_used_for_overlap(self) -> None:
        self.check_errors(
            "2026-01-01,A,09:00,12:00\n"
            "2026-01-01,A,11:00,14:00\n"
            "2026-01-01,A,13:00,15:00\n",
            [2],
        )

    def test_name_case_sensitive_and_sorted(self) -> None:
        out = self.check_errors(
            "2026-01-01,kim,09:00,10:00\n2026-01-01,Kim,09:00,10:00\n", []
        )
        self.assertTrue(out.startswith("Kim\t"))

    def test_bom(self) -> None:
        self.check_errors("﻿date,name\n2026-01-01,A,09:00,10:00\n", [])


class FilterTests(Base):
    DATA = (
        "2026-01-01,A,09:00,10:00\n"
        "2026-01-02,A,09:00,11:00\n"
        "2026-01-03,B,09:00,12:00\n"
        "2026-01-03,A,09:00,09:30\n"
    )

    def test_from_to(self) -> None:
        f = self.write("in.csv", self.DATA)
        code, out, _ = self.run_cli("--to", "2026-01-02", "--from", "2026-01-02", f)
        self.assertEqual(code, 0)
        self.assertEqual(out, "A\t2026-01-02\t2:00\nA\ttotal\t2:00\n")

    def test_person(self) -> None:
        f = self.write("in.csv", self.DATA)
        _, out, _ = self.run_cli("--person", "B", "--person", "B", "--person", "Z", f)
        self.assertEqual(out, "B\t2026-01-03\t3:00\nB\ttotal\t3:00\n")

    def test_empty_range(self) -> None:
        f = self.write("in.csv", self.DATA)
        code, out, _ = self.run_cli("--from", "2026-02-01", "--to", "2026-01-01", f)
        self.assertEqual((code, out), (0, ""))
        code, out, _ = self.run_cli("--format", "summary", "--person", "Z", f)
        self.assertEqual((code, out), (0, ""))

    def test_validation_ignores_filters(self) -> None:
        f = self.write("in.csv", "2026-01-01,A,09:00,10:00\n2026-05-05,B,x,y\n")
        code, out, err = self.run_cli("--person", "A", f)
        self.assertEqual(code, 1)
        self.assertIn("line 2:", err)
        self.assertEqual(out, "A\t2026-01-01\t1:00\nA\ttotal\t1:00\n")


class SummaryTests(Base):
    def test_overtime_and_pay(self) -> None:
        f = self.write(
            "in.csv",
            "2026-01-01,A,08:00,18:00\n"  # 600 min -> 120 ot
            "2026-01-01,A,20:00,20:07\n"  # +7 -> 607, ot 127
            "2026-01-02,A,09:00,10:01\n"  # 61
            "2026-01-01,B,09:00,10:00\n",
        )
        r = self.write("r.csv", "A,1001\n")
        code, out, _ = self.run_cli("--format", "summary", "--rates", r, f)
        self.assertEqual(code, 0)
        day1 = (480 * 1001 * 2 + 127 * 1001 * 3) // 120
        day2 = (61 * 1001 * 2) // 120
        pay = day1 + day2
        self.assertEqual(
            out,
            f"A\t11:08\t2:07\t{pay}\nB\t1:00\t0:00\t-\n*\t12:08\t2:07\t{pay}\n",
        )

    def test_no_rates(self) -> None:
        f = self.write("in.csv", "2026-01-01,A,09:00,10:00\n")
        _, out, _ = self.run_cli("--format", "summary", f)
        self.assertEqual(out, "A\t1:00\t0:00\t-\n*\t1:00\t0:00\t-\n")

    def test_rates_errors(self) -> None:
        f = self.write("in.csv", "2026-01-01,A,09:00,10:00\n")
        r = self.write(
            "r.csv",
            "name,rate\n"
            "A,0100\n"
            "A,200\n"  # duplicate
            "B,0\n"
            "C,1000001\n"
            "D,1.5\n"
            "E,1,2\n"
            "F_,10\n"
            "# c\n"
            "\n"
            "name,rate\n"  # not first line -> bad rate
            "G,1000000\n",
        )
        code, out, err = self.run_cli("--format", "summary", "--rates", r, f)
        self.assertEqual(code, 1)
        lines = sorted(int(ln.split(":")[0].split()[-1]) for ln in err.splitlines())
        self.assertEqual(lines, [3, 4, 5, 6, 7, 8, 11])
        self.assertTrue(all(ln.startswith("rates line ") for ln in err.splitlines()))
        self.assertEqual(out, "A\t1:00\t0:00\t100\n*\t1:00\t0:00\t100\n")

    def test_rates_checked_in_daily(self) -> None:
        f = self.write("in.csv", "2026-01-01,A,09:00,10:00\n")
        r = self.write("r.csv", "A,x\n")
        code, out, _ = self.run_cli("--rates", r, f)
        self.assertEqual(code, 1)
        self.assertEqual(out, "A\t2026-01-01\t1:00\nA\ttotal\t1:00\n")


class UsageTests(Base):
    def assert_usage(self, *args: str) -> None:
        code, out, err = self.run_cli(*args)
        self.assertEqual(code, 2, args)
        self.assertEqual(out, "")
        self.assertNotEqual(err, "")

    def test_usage_errors(self) -> None:
        f = self.write("in.csv", "2026-01-01,A,09:00,10:00\n")
        missing = os.path.join(self.tmp.name, "nope.csv")
        self.assert_usage()
        self.assert_usage(missing)
        self.assert_usage("--rates", missing, f)
        self.assert_usage("--bogus", f)
        self.assert_usage(f, "--from")
        self.assert_usage("--from")
        self.assert_usage("--from", "2026-1-1", f)
        self.assert_usage("--to", "2026-13-01", f)
        self.assert_usage("--person", "a_b", f)
        self.assert_usage("--person", "", f)
        self.assert_usage("--format", "csv", f)
        self.assert_usage("--format", "daily", "--format", "daily", f)
        self.assert_usage("--from", "2026-01-01", "--from", "2026-01-01", f)
        self.assert_usage(f, "extra")
        self.assert_usage(f, "--person", "A")

    def test_person_not_trimmed(self) -> None:
        f = self.write("in.csv", "2026-01-01,A,09:00,10:00\n")
        code, out, _ = self.run_cli("--person", " A", f)
        self.assertEqual((code, out), (0, ""))


if __name__ == "__main__":
    unittest.main()
