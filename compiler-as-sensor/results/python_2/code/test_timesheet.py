import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "timesheet.py")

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

    def write(self, name, text, newline="\n"):
        path = os.path.join(self.tmp.name, name)
        with open(path, "w", encoding="utf-8", newline=newline) as f:
            f.write(text)
        return path

    def run_ts(self, *args):
        env = dict(os.environ, PYTHONUTF8="1")
        p = subprocess.run([sys.executable, SCRIPT, *args], capture_output=True, env=env)
        return (p.returncode, p.stdout.decode("utf-8").replace("\r\n", "\n"),
                p.stderr.decode("utf-8").replace("\r\n", "\n"))

    def err_lines(self, stderr):
        return sorted(l.split(":")[0] for l in stderr.splitlines())


class SpecExample(Base):
    def test_daily(self):
        f = self.write("in.csv", EXAMPLE)
        code, out, err = self.run_ts(f)
        self.assertEqual(code, 1)
        self.assertEqual(out, "Kim\t2026-03-02\t8:00\nKim\t2026-03-03\t3:30\nKim\ttotal\t11:30\n"
                              "Lee\t2026-03-02\t4:00\nLee\ttotal\t4:00\n")
        self.assertEqual(self.err_lines(err), ["line 5", "line 6"])

    def test_summary(self):
        f = self.write("in.csv", EXAMPLE)
        r = self.write("rates.csv", "name,rate\nKim,12000\n")
        code, out, err = self.run_ts("--rates", r, "--format", "summary", f)
        self.assertEqual(code, 1)
        self.assertEqual(out, "Kim\t11:30\t0:00\t138000\nLee\t4:00\t0:00\t-\n*\t15:30\t0:00\t138000\n")

    def test_crlf(self):
        f = self.write("in.csv", EXAMPLE, newline="\r\n")
        code, out, _ = self.run_ts(f)
        self.assertEqual(code, 1)
        self.assertIn("Kim\ttotal\t11:30\n", out)


class Validation(Base):
    def check_bad(self, line):
        f = self.write("in.csv", "2026-01-01,A,09:00,10:00\n" + line + "\n")
        code, out, err = self.run_ts(f)
        self.assertEqual(code, 1, line)
        self.assertEqual(self.err_lines(err), ["line 2"], line)
        self.assertEqual(out, "A\t2026-01-01\t1:00\nA\ttotal\t1:00\n")

    def test_bad_lines(self):
        for line in [
            "2026-01-01,B,09:00",                 # 3 fields
            "2026-01-01,B,09:00,10:00,0,0",       # 6 fields
            "2026-13-01,B,09:00,10:00",
            "2026-01-32,B,09:00,10:00",
            "2026-1-01,B,09:00,10:00",
            "date,name,start,end",                # header not on line 1
            "2026-01-01,B_x,09:00,10:00",
            "2026-01-01,,09:00,10:00",
            "2026-01-01,B,9:00,10:00",
            "2026-01-01,B,24:00,10:00",
            "2026-01-01,B,09:00,24:01",
            "2026-01-01,B,09:60,10:00",
            "2026-01-01,B,09:00,10:00,-5",
            "2026-01-01,B,09:00,10:00,1.5",
            "2026-01-01,B,09:00,10:00,1 0",
            "2026-01-01,B,09:00,10:00,60",       # break == length
            "2026-01-01,B,09:00,09:00",
            "2026-01-01,A,09:30,11:00",           # overlap
        ]:
            with self.subTest(line=line):
                self.check_bad(line)

    def test_good_edges(self):
        f = self.write("in.csv", (
            "  # comment\n\n \t\n"
            "2026-02-30,Ab 1.-,00:00,24:00,010\n"
            "2026-01-01,B,22:00,02:00,\n"
            "2026-01-01,B,02:00,03:00\n"     # 같은 날짜 [120,180) vs [1320,1560) — 안 겹침
            "2026-01-02,B,00:00,01:00\n"     # 다른 날짜는 비교 안 함
            "2026-01-01,B,21:00,22:00\n"     # 딱 맞닿음
        ))
        code, out, err = self.run_ts(f)
        self.assertEqual(err, "")
        self.assertEqual(code, 0)
        self.assertEqual(out, "Ab 1.-\t2026-02-30\t23:50\nAb 1.-\ttotal\t23:50\n"
                              "B\t2026-01-01\t6:00\nB\t2026-01-02\t1:00\nB\ttotal\t7:00\n")

    def test_rejected_line_not_used_for_overlap(self):
        f = self.write("in.csv", "2026-01-01,A,09:00,12:00\n2026-01-01,A,11:00,14:00\n"
                                 "2026-01-01,A,12:00,13:00\n")
        code, out, err = self.run_ts(f)
        self.assertEqual(code, 1)
        self.assertEqual(self.err_lines(err), ["line 2"])
        self.assertIn("A\ttotal\t4:00", out)


class Filters(Base):
    DATA = ("2026-01-01,kim,09:00,10:00\n2026-01-02,Kim,09:00,10:00\n"
            "2026-01-03,Kim,09:00,11:00\n2026-01-01,Zed,09:00,10:00\n")

    def test_order_and_filters(self):
        f = self.write("in.csv", self.DATA)
        code, out, _ = self.run_ts(f)
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith("Kim\t"))
        self.assertIn("Zed\ttotal", out.split("kim")[0])
        code, out, _ = self.run_ts("--to", "2026-01-02", "--from", "2026-01-02",
                                   "--person", "Kim", "--person", "Kim", "--person", "Nobody", f)
        self.assertEqual(out, "Kim\t2026-01-02\t1:00\nKim\ttotal\t1:00\n")

    def test_empty_output(self):
        f = self.write("in.csv", self.DATA)
        for args in (["--from", "2026-02-01", "--to", "2026-01-01"], ["--person", "X"]):
            for fmt in ("daily", "summary"):
                code, out, _ = self.run_ts(*args, "--format", fmt, f)
                self.assertEqual((code, out), (0, ""))


class Summary(Base):
    def test_overtime_and_pay(self):
        f = self.write("in.csv", "2026-01-01,A,08:00,18:00,30\n2026-01-01,A,19:00,19:07\n"
                                 "2026-01-02,A,09:00,10:00\n2026-01-01,B,09:00,10:00\n")
        r = self.write("r.csv", "A,0007\nA,9999\nB,abc\nC,0\nC,1000001\n x ,5,6\n")
        code, out, err = self.run_ts("--rates", r, "--format", "summary", f)
        self.assertEqual(code, 1)
        # A: 01-01 577분(ot 97) -> (480*7*2 + 97*7*3)//120 = 8757//120 = 72; 01-02 60분 -> 7
        self.assertEqual(out, "A\t10:37\t1:37\t79\nB\t1:00\t0:00\t-\n*\t11:37\t1:37\t79\n")
        self.assertEqual(sorted(err.splitlines())[0][:12], "rates line 2")
        self.assertEqual(len(err.splitlines()), 5)

    def test_no_rates_and_daily_validates_rates(self):
        f = self.write("in.csv", "2026-01-01,A,09:00,10:00\n")
        code, out, _ = self.run_ts("--format", "summary", f)
        self.assertEqual((code, out), (0, "A\t1:00\t0:00\t-\n*\t1:00\t0:00\t-\n"))
        r = self.write("r.csv", "name,rate\nA,x\n")
        code, out, err = self.run_ts("--rates", r, f)
        self.assertEqual(code, 1)
        self.assertEqual(out, "A\t2026-01-01\t1:00\nA\ttotal\t1:00\n")
        self.assertTrue(err.startswith("rates line 2:"))


class Usage(Base):
    def test_usage_errors(self):
        f = self.write("in.csv", "2026-01-01,A,09:00,10:00\n")
        cases = [
            [], ["--bogus", f], ["--from"], ["--from", "2026-1-1", f],
            ["--person", "A_", f], ["--person", "", f],
            ["--format", "csv", f], ["--from", "2026-01-01", "--from", "2026-01-02", f],
            ["--rates", f, "--rates", f, f], [f, "extra"], [f, "--format", "daily"],
            [os.path.join(self.tmp.name, "missing.csv")],
            ["--rates", os.path.join(self.tmp.name, "missing.csv"), f],
        ]
        for args in cases:
            with self.subTest(args=args):
                code, out, err = self.run_ts(*args)
                self.assertEqual(code, 2)
                self.assertEqual(out, "")
                self.assertNotEqual(err, "")


if __name__ == "__main__":
    unittest.main()
