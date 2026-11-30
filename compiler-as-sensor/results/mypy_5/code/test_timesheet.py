"""timesheet.py 테스트 — 실제 프로세스로 실행해 표준 출력·오류·종료 코드를 본다."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE / "timesheet.py"

SAMPLE = (
    "date,name,start,end,break\n"
    "2026-03-02,Kim,09:00,18:00,60\n"
    "2026-03-02, Lee ,22:00,02:00\n"
    "2026-03-03,Kim,09:00,12:30\n"
    "2026-03-03,Kim,12:00,13:00\n"
    "2026-03-04,Lee,10:00,10:00\n"
)


class Result:
    def __init__(self, code: int, out: str, err: str) -> None:
        self.code = code
        self.out = out.replace("\r\n", "\n")
        self.err = err.replace("\r\n", "\n")

    def err_lines(self) -> list[str]:
        return [ln.split(":")[0] for ln in self.err.splitlines()]


class TimesheetTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def write(self, name: str, text: str) -> str:
        path = self.dir / name
        path.write_bytes(text.encode("utf-8"))
        return str(path)

    def run_ts(self, *args: str) -> Result:
        env = dict(os.environ, PYTHONUTF8="1")
        p = subprocess.run(
            [sys.executable, str(SCRIPT), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
        )
        return Result(p.returncode, p.stdout, p.stderr)

    # ---------------------------------------------------------- 스펙의 예

    def test_spec_example_daily(self) -> None:
        r = self.run_ts(self.write("w.csv", SAMPLE))
        self.assertEqual(
            r.out,
            "Kim\t2026-03-02\t8:00\nKim\t2026-03-03\t3:30\nKim\ttotal\t11:30\n"
            "Lee\t2026-03-02\t4:00\nLee\ttotal\t4:00\n",
        )
        self.assertEqual(sorted(r.err_lines()), ["line 5", "line 6"])
        self.assertEqual(r.code, 1)

    def test_spec_example_summary(self) -> None:
        f = self.write("w.csv", SAMPLE)
        rates = self.write("r.csv", "name,rate\nKim,12000\n")
        r = self.run_ts("--rates", rates, "--format", "summary", f)
        self.assertEqual(
            r.out,
            "Kim\t11:30\t0:00\t138000\nLee\t4:00\t0:00\t-\n*\t15:30\t0:00\t138000\n",
        )
        self.assertEqual(r.code, 1)

    # ---------------------------------------------------------- 입력 규칙

    def test_clean_file_exit_0_and_crlf(self) -> None:
        f = self.write("w.csv", "# c\r\n\r\n  \t\r\n2026-01-05,A b-c.,08:00,24:00,010\r\n")
        r = self.run_ts(f)
        self.assertEqual(r.out, "A b-c.\t2026-01-05\t15:50\nA b-c.\ttotal\t15:50\n")
        self.assertEqual(r.err, "")
        self.assertEqual(r.code, 0)

    def test_header_only_on_first_line(self) -> None:
        f = self.write("w.csv", "\ndate,name,start,end\n2026-01-01,K,01:00,02:00\n")
        r = self.run_ts(f)
        self.assertEqual(r.err_lines(), ["line 2"])
        self.assertEqual(r.out, "K\t2026-01-01\t1:00\nK\ttotal\t1:00\n")

    def test_invalid_lines(self) -> None:
        bad = [
            "2026-13-01,K,01:00,02:00",  # month
            "2026-01-32,K,01:00,02:00",  # day
            "2026-1-01,K,01:00,02:00",  # date format
            "2026-01-01,,01:00,02:00",  # empty name
            "2026-01-01,K_,01:00,02:00",  # bad char
            "2026-01-01,K,1:00,02:00",  # time format
            "2026-01-01,K,24:00,02:00",  # start 24:00
            "2026-01-01,K,01:00,24:01",  # end
            "2026-01-01,K,01:00,02:60",  # minutes
            "2026-01-01,K,01:00,02:00,-1",  # break sign
            "2026-01-01,K,01:00,02:00,1.5",  # break decimal
            "2026-01-01,K,01:00,02:00,1 0",  # inner space
            "2026-01-01,K,01:00,02:00,60",  # break == length
            "2026-01-01,K,01:00",  # 3 fields
            "2026-01-01,K,01:00,02:00,0,0",  # 6 fields
            "2026-01-01,K,01:00,01:00",  # zero length
            "2026-01-01,K,０１:00,02:00",  # fullwidth digits
        ]
        f = self.write("w.csv", "\n".join(bad) + "\n")
        r = self.run_ts(f)
        self.assertEqual(r.out, "")
        self.assertEqual(r.err_lines(), [f"line {i}" for i in range(1, len(bad) + 1)])
        self.assertEqual(r.code, 1)

    def test_empty_break_field(self) -> None:
        f = self.write("w.csv", "2026-01-01,K,01:00,02:00,\n")
        r = self.run_ts(f)
        self.assertEqual(r.code, 0)
        self.assertIn("K\ttotal\t1:00", r.out)

    def test_overlap_rules(self) -> None:
        text = (
            "2026-01-01,K,22:00,02:00\n"  # [1320,1560)
            "2026-01-01,K,23:00,23:30\n"  # overlaps line 1
            "2026-01-02,K,01:00,03:00\n"  # different date -> ok
            "2026-01-01,K,10:00,12:00\n"
            "2026-01-01,K,12:00,13:00\n"  # touches -> ok
            "2026-01-01,k,10:00,12:00\n"  # different person -> ok
            "2026-01-03,K,10:00,10:00\n"  # error, discarded
            "2026-01-03,K,09:00,11:00\n"  # discarded line not compared
        )
        r = self.run_ts(self.write("w.csv", text))
        self.assertEqual(r.err_lines(), ["line 2", "line 7"])
        self.assertIn("K\t2026-01-01\t7:00", r.out)
        self.assertIn("K\t2026-01-03\t2:00", r.out)
        self.assertIn("k\t2026-01-01\t2:00", r.out)

    def test_overlap_discarded_line_not_used(self) -> None:
        text = (
            "2026-01-01,K,10:00,12:00\n"
            "2026-01-01,K,11:00,14:00\n"  # overlaps 1, discarded
            "2026-01-01,K,13:00,14:00\n"  # would overlap 2 only -> ok
        )
        r = self.run_ts(self.write("w.csv", text))
        self.assertEqual(r.err_lines(), ["line 2"])
        self.assertEqual(r.out, "K\t2026-01-01\t3:00\nK\ttotal\t3:00\n")

    # ---------------------------------------------------------- 필터

    def test_filters_after_validation(self) -> None:
        text = (
            "2026-01-01,A,10:00,12:00\n"
            "2026-01-02,A,10:00,12:00\n"
            "2026-01-03,B,10:00,12:00\n"
            "2026-01-01,A,11:00,12:00\n"  # overlap with filtered-out-agnostic check
        )
        f = self.write("w.csv", text)
        r = self.run_ts("--from", "2026-01-02", "--person", "A", "--person", "A", f)
        self.assertEqual(r.out, "A\t2026-01-02\t2:00\nA\ttotal\t2:00\n")
        self.assertEqual(r.err_lines(), ["line 4"])
        r = self.run_ts("--to", "2026-01-01", "--person", "Z", f)
        self.assertEqual(r.out, "")
        r = self.run_ts("--from", "2026-02-01", "--to", "2026-01-01", f)
        self.assertEqual((r.out, r.code), ("", 1))

    def test_name_sort_order(self) -> None:
        text = "2026-01-01,b,10:00,11:00\n2026-01-01,B,10:00,11:00\n2026-01-01,a,10:00,11:00\n"
        r = self.run_ts(self.write("w.csv", text))
        names = [ln.split("\t")[0] for ln in r.out.splitlines() if "total" in ln]
        self.assertEqual(names, ["B", "a", "b"])

    # ---------------------------------------------------------- summary

    def test_summary_overtime_and_pay(self) -> None:
        text = (
            "2026-01-01,K,08:00,18:00\n"  # 600 -> ot 120
            "2026-01-02,K,09:00,09:01\n"  # 1 min
            "2026-01-01,L,08:00,09:00\n"
        )
        f = self.write("w.csv", text)
        rates = self.write("r.csv", "K,1001\nL,abc\n")
        r = self.run_ts("--format", "summary", "--rates", rates, f)
        # day1: (480*1001*2 + 120*1001*3)//120 = 11011 ; day2: (1*1001*2)//120 = 16
        self.assertEqual(
            r.out,
            "K\t10:01\t2:00\t11027\nL\t1:00\t0:00\t-\n*\t11:01\t2:00\t11027\n",
        )
        self.assertEqual(r.err_lines(), ["rates line 2"])
        self.assertEqual(r.code, 1)

    def test_summary_without_rates(self) -> None:
        f = self.write("w.csv", "2026-01-01,K,08:00,09:00\n")
        r = self.run_ts("--format", "summary", f)
        self.assertEqual(r.out, "K\t1:00\t0:00\t-\n*\t1:00\t0:00\t-\n")
        self.assertEqual(r.code, 0)

    def test_rates_validation(self) -> None:
        rates = self.write(
            "r.csv",
            "name,rate\nK,0\nK,1000001\nK,01000\nK,5\nK\nK,1,2\nK_,5\n#x\n",
        )
        f = self.write("w.csv", "2026-01-01,K,08:00,09:00\n")
        r = self.run_ts("--rates", rates, "--format", "summary", f)
        self.assertEqual(
            sorted(r.err_lines()),
            sorted(f"rates line {n}" for n in (2, 3, 5, 6, 7, 8)),
        )
        self.assertIn("K\t1:00\t0:00\t1000\n", r.out)
        r = self.run_ts("--rates", rates, f)  # daily still validates rates
        self.assertEqual(r.code, 1)
        self.assertEqual(r.out, "K\t2026-01-01\t1:00\nK\ttotal\t1:00\n")

    def test_empty_output_summary(self) -> None:
        r = self.run_ts("--format", "summary", self.write("w.csv", "# nothing\n"))
        self.assertEqual((r.out, r.code), ("", 0))

    # ---------------------------------------------------------- 사용법 오류

    def test_usage_errors(self) -> None:
        f = self.write("w.csv", SAMPLE)
        cases: list[list[str]] = [
            [],
            ["--bogus", f],
            ["--from"],
            ["--from", "2026-1-1", f],
            ["--from", " 2026-01-01", f],
            ["--person", "a_b", f],
            ["--person", "", f],
            ["--format", "csv", f],
            ["--from", "2026-01-01", "--from", "2026-01-02", f],
            ["--format", "daily", "--format", "daily", f],
            [f, "extra"],
            [f, "--format", "daily"],
            [str(self.dir / "missing.csv")],
            ["--rates", str(self.dir / "missing.csv"), f],
            [str(self.dir)],
        ]
        for args in cases:
            with self.subTest(args=args):
                r = self.run_ts(*args)
                self.assertEqual(r.code, 2)
                self.assertEqual(r.out, "")
                self.assertNotEqual(r.err, "")


if __name__ == "__main__":
    unittest.main()
