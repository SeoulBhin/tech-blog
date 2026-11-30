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


class TimesheetTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, name, text):
        path = os.path.join(self.tmp.name, name)
        with open(path, "w", encoding="utf-8", newline="") as f:
            f.write(text)
        return path

    def run_cli(self, *args):
        env = dict(os.environ, PYTHONUTF8="1")
        p = subprocess.run([sys.executable, SCRIPT, *args], capture_output=True,
                           env=env)
        out = p.stdout.decode("utf-8").replace("\r\n", "\n")
        err = p.stderr.decode("utf-8").replace("\r\n", "\n")
        return p.returncode, out, err

    def error_lines(self, err):
        return sorted(int(l.split(":")[0].split()[-1]) for l in err.splitlines())

    def test_example_daily(self):
        f = self.write("in.csv", EXAMPLE)
        code, out, err = self.run_cli(f)
        self.assertEqual(code, 1)
        self.assertEqual(out, "Kim\t2026-03-02\t8:00\nKim\t2026-03-03\t3:30\n"
                              "Kim\ttotal\t11:30\nLee\t2026-03-02\t4:00\nLee\ttotal\t4:00\n")
        self.assertEqual(self.error_lines(err), [5, 6])

    def test_example_summary(self):
        f = self.write("in.csv", EXAMPLE)
        r = self.write("rates.csv", "name,rate\nKim,12000\n")
        code, out, err = self.run_cli("--rates", r, "--format", "summary", f)
        self.assertEqual(code, 1)
        self.assertEqual(out, "Kim\t11:30\t0:00\t138000\nLee\t4:00\t0:00\t-\n"
                              "*\t15:30\t0:00\t138000\n")

    def test_overtime_and_pay_floor(self):
        f = self.write("in.csv", "2026-01-01,A,08:00,18:01\n2026-01-02,A,09:00,09:01\n")
        r = self.write("r.csv", "A,7\n")
        code, out, _ = self.run_cli("--format", "summary", "--rates", r, f)
        self.assertEqual(code, 0)
        # day1: 601 min, ot 121 -> (480*7*2 + 121*7*3)//120 = (6720+2541)//120 = 77
        # day2: 1 min -> 14//120 = 0
        self.assertEqual(out, "A\t10:02\t2:01\t77\n*\t10:02\t2:01\t77\n")

    def test_filters(self):
        f = self.write("in.csv", EXAMPLE)
        code, out, _ = self.run_cli("--person", "Kim", "--from", "2026-03-03", f)
        self.assertEqual(out, "Kim\t2026-03-03\t3:30\nKim\ttotal\t3:30\n")
        code, out, _ = self.run_cli("--from", "2026-03-05", "--to", "2026-03-01", f)
        self.assertEqual(out, "")
        code, out, _ = self.run_cli("--person", "Nobody", "--format", "summary", f)
        self.assertEqual(out, "")

    def test_validation(self):
        text = (
            "2026-01-01,A,09:00,10:00\n"      # 1 ok
            "date,A,09:00,10:00\n"            # 2 header not on line 1 -> error
            "   # comment\n"                  # 3
            "\t \n"                           # 4
            "2026-13-01,A,09:00,10:00\n"      # 5 bad month
            "2026-02-30,A,09:00,10:00\n"      # 6 ok (day count not checked)
            "2026-01-02,A,24:00,10:00\n"      # 7 bad start
            "2026-01-03,A,09:00,24:00,010\n"  # 8 ok
            "2026-01-04,A,09:00,10:00,+5\n"   # 9 bad break
            "2026-01-05,A,09:00,10:00,60\n"   # 10 break == length
            "2026-01-06,A_b,09:00,10:00\n"    # 11 bad name
            "2026-01-07,A,9:00,10:00\n"       # 12 bad time
            "2026-01-08,A,09:00,10:00,,\n"    # 13 too many fields
            "2026-01-09,A,22:00,02:00\n"      # 14 ok [1320,1560)
            "2026-01-09,A,02:00,03:00\n"      # 15 ok (different interval)
            "2026-01-10,A,01:00,02:00\r\n"    # 16 ok, CRLF; no overlap with prev day
            "2026-01-09,A,21:00,22:00,\n"     # 17 ok touching, empty break
            "2026-01-09,A,23:00,23:30\n"      # 18 overlaps 14
            "2026-01-09,A,21:30,22:30\n"      # 19 overlaps
        )
        f = self.write("in.csv", text)
        code, out, err = self.run_cli(f)
        self.assertEqual(code, 1)
        self.assertEqual(self.error_lines(err), [2, 5, 7, 9, 10, 11, 12, 13, 18, 19])
        self.assertIn("A\t2026-01-09\t6:00\n", out)
        self.assertIn("A\t2026-01-03\t14:50\n", out)

    def test_rates_errors(self):
        f = self.write("in.csv", "2026-01-01,A,09:00,10:00\n")
        r = self.write("r.csv", "A,100\nA,200\nB,0\nC,1000001\nD,1,2\nname,1\n")
        code, out, err = self.run_cli("--rates", r, "--format", "summary", f)
        self.assertEqual(code, 1)
        self.assertEqual(out, "A\t1:00\t0:00\t100\n*\t1:00\t0:00\t100\n")
        # line 6 "name,1" is not on line 1, so it is a valid rate for "name"
        self.assertEqual(sorted(err.splitlines())[0].split(":")[0], "rates line 2")
        self.assertEqual(len(err.splitlines()), 4)
        self.assertTrue(all(l.startswith("rates line ") for l in err.splitlines()))
        code, out, _ = self.run_cli("--rates", r, f)
        self.assertEqual(code, 1)
        self.assertEqual(out, "A\t2026-01-01\t1:00\nA\ttotal\t1:00\n")

    def test_usage_errors(self):
        f = self.write("in.csv", EXAMPLE)
        cases = [
            [],
            ["--bogus", f],
            ["--from"],
            ["--from", "2026-1-01", f],
            ["--person", "a_b", f],
            ["--format", "weekly", f],
            ["--to", "2026-01-01", "--to", "2026-01-02", f],
            [f, "extra"],
            [os.path.join(self.tmp.name, "missing.csv")],
            ["--rates", os.path.join(self.tmp.name, "missing.csv"), f],
        ]
        for args in cases:
            code, out, err = self.run_cli(*args)
            self.assertEqual(code, 2, args)
            self.assertEqual(out, "", args)
            self.assertNotEqual(err, "", args)

    def test_person_twice_ok(self):
        f = self.write("in.csv", EXAMPLE)
        code, out, _ = self.run_cli("--person", "Lee", "--person", "Lee", f)
        self.assertEqual(out, "Lee\t2026-03-02\t4:00\nLee\ttotal\t4:00\n")


if __name__ == "__main__":
    unittest.main()
