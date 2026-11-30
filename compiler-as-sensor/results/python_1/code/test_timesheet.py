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
RATES = "name,rate\nKim,12000\n"


class TimesheetTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, name, content):
        path = os.path.join(self.tmp.name, name)
        with open(path, "w", encoding="utf-8", newline="") as f:
            f.write(content)
        return path

    def run_cli(self, *args):
        p = subprocess.run([sys.executable, SCRIPT, *args], capture_output=True)
        out = p.stdout.decode("utf-8").replace("\r\n", "\n")
        err = p.stderr.decode("utf-8").replace("\r\n", "\n")
        return p.returncode, out, err

    def err_lines(self, err):
        return sorted(l.split(":")[0] for l in err.splitlines())

    # ---- spec example
    def test_example_daily(self):
        f = self.write("t.csv", EXAMPLE)
        code, out, err = self.run_cli(f)
        self.assertEqual(out, "Kim\t2026-03-02\t8:00\nKim\t2026-03-03\t3:30\n"
                              "Kim\ttotal\t11:30\nLee\t2026-03-02\t4:00\nLee\ttotal\t4:00\n")
        self.assertEqual(self.err_lines(err), ["line 5", "line 6"])
        self.assertEqual(code, 1)

    def test_example_summary(self):
        f = self.write("t.csv", EXAMPLE)
        r = self.write("r.csv", RATES)
        code, out, err = self.run_cli("--rates", r, "--format", "summary", f)
        self.assertEqual(out, "Kim\t11:30\t0:00\t138000\nLee\t4:00\t0:00\t-\n"
                              "*\t15:30\t0:00\t138000\n")
        self.assertEqual(code, 1)

    # ---- input rules
    def test_crlf_comments_blank_and_clean_exit(self):
        f = self.write("t.csv", "# c\r\n\r\n  \t\r\n2026-01-05,A b.-1,08:00,24:00,010\r\n")
        code, out, err = self.run_cli(f)
        self.assertEqual(out, "A b.-1\t2026-01-05\t15:50\nA b.-1\ttotal\t15:50\n")
        self.assertEqual((code, err), (0, ""))

    def test_header_only_on_first_line(self):
        f = self.write("t.csv", "\ndate,name,start,end\n")
        code, out, err = self.run_cli(f)
        self.assertEqual(self.err_lines(err), ["line 2"])
        self.assertEqual((code, out), (1, ""))

    def test_invalid_fields(self):
        bad = [
            "2026-13-01,A,09:00,10:00",
            "2026-01-32,A,09:00,10:00",
            "2026-1-01,A,09:00,10:00",
            "2026-01-01,,09:00,10:00",
            "2026-01-01,A_b,09:00,10:00",
            "2026-01-01,A,24:00,10:00",
            "2026-01-01,A,9:00,10:00",
            "2026-01-01,A,09:00,24:01",
            "2026-01-01,A,09:00,10:60",
            "2026-01-01,A,09:00,10:00,-1",
            "2026-01-01,A,09:00,10:00,1.5",
            "2026-01-01,A,09:00,10:00,60",
            "2026-01-01,A,09:00,10:00,1 0",
            "2026-01-01,A,09:00",
            "2026-01-01,A,09:00,10:00,0,x",
        ]
        f = self.write("t.csv", "\n".join(bad) + "\n")
        code, out, err = self.run_cli(f)
        self.assertEqual(len(err.splitlines()), len(bad))
        self.assertEqual((code, out), (1, ""))

    def test_empty_break_field(self):
        f = self.write("t.csv", "2026-01-01,A,09:00,10:00,\n")
        self.assertEqual(self.run_cli(f)[:2], (0, "A\t2026-01-01\t1:00\nA\ttotal\t1:00\n"))

    def test_overlap_rules(self):
        f = self.write("t.csv",
                       "2026-01-01,A,22:00,02:00\n"   # [1320,1560)
                       "2026-01-01,A,23:00,23:30\n"   # overlaps line 1
                       "2026-01-01,A,20:00,22:00\n"   # touches
                       "2026-01-02,A,01:00,03:00\n"   # different date
                       "2026-01-01,B,23:00,23:30\n"   # different person
                       "2026-01-01,a,23:00,23:30\n")  # case-sensitive
        code, out, err = self.run_cli(f)
        self.assertEqual(self.err_lines(err), ["line 2"])
        self.assertIn("A\t2026-01-01\t6:00\n", out)
        self.assertEqual(code, 1)

    def test_rejected_line_not_used_for_overlap(self):
        f = self.write("t.csv",
                       "2026-01-01,A,09:00,12:00\n"
                       "2026-01-01,A,11:00,14:00\n"  # rejected
                       "2026-01-01,A,13:00,15:00\n")  # ok: only vs line 1
        code, out, err = self.run_cli(f)
        self.assertEqual(self.err_lines(err), ["line 2"])
        self.assertIn("A\ttotal\t5:00", out)

    # ---- filters
    def test_filters(self):
        f = self.write("t.csv",
                       "2026-01-01,A,09:00,10:00\n2026-01-02,A,09:00,10:00\n"
                       "2026-01-03,A,09:00,10:00\n2026-01-02,B,09:00,10:00\n"
                       "2026-01-02,C,09:00,10:00\n")
        code, out, _ = self.run_cli("--from", "2026-01-02", "--to", "2026-01-02",
                                    "--person", "A", "--person", "B", "--person", "A",
                                    "--person", "Zed", f)
        self.assertEqual(out, "A\t2026-01-02\t1:00\nA\ttotal\t1:00\n"
                              "B\t2026-01-02\t1:00\nB\ttotal\t1:00\n")
        self.assertEqual(self.run_cli("--from", "2026-02-01", "--to", "2026-01-01", f)[:2],
                         (0, ""))

    def test_sort_order(self):
        f = self.write("t.csv", "2026-01-02,b,09:00,10:00\n2026-01-01,b,09:00,10:00\n"
                                "2026-01-01,B,09:00,10:00\n")
        _, out, _ = self.run_cli(f)
        self.assertEqual(out, "B\t2026-01-01\t1:00\nB\ttotal\t1:00\n"
                              "b\t2026-01-01\t1:00\nb\t2026-01-02\t1:00\nb\ttotal\t2:00\n")

    # ---- summary / rates
    def test_overtime_and_pay(self):
        f = self.write("t.csv",
                       "2026-01-01,A,08:00,18:00,30\n"   # 570 -> 90 OT
                       "2026-01-01,A,19:00,19:07\n"      # +7 -> 577, 97 OT
                       "2026-01-02,A,09:00,10:01\n")     # 61
        r = self.write("r.csv", "A,10001\n")
        _, out, _ = self.run_cli("--format", "summary", "--rates", r, f)
        day1 = (480 * 10001 * 2 + 97 * 10001 * 3) // 120
        day2 = (61 * 10001 * 2) // 120
        self.assertEqual(out, f"A\t10:38\t1:37\t{day1 + day2}\n*\t10:38\t1:37\t{day1 + day2}\n")

    def test_summary_without_rates(self):
        f = self.write("t.csv", "2026-01-01,A,09:00,10:00\n")
        self.assertEqual(self.run_cli("--format", "summary", f)[:2],
                         (0, "A\t1:00\t0:00\t-\n*\t1:00\t0:00\t-\n"))

    def test_rates_errors(self):
        f = self.write("t.csv", "2026-01-01,A,09:00,10:00\n")
        r = self.write("r.csv", "A,100\nA,200\nB,0\nC,1000001\nD,1,2\nE,+5\nname,1\nF,0005\n")
        code, out, err = self.run_cli("--format", "summary", "--rates", r, f)
        # line 7 "name,1" 은 첫 줄이 아니므로 머리글이 아니라 정상 레코드
        self.assertEqual(self.err_lines(err),
                         ["rates line 2", "rates line 3", "rates line 4",
                          "rates line 5", "rates line 6"])
        self.assertEqual(out, "A\t1:00\t0:00\t100\n*\t1:00\t0:00\t100\n")
        self.assertEqual(code, 1)
        code, out, err = self.run_cli("--rates", r, f)  # daily still validates
        self.assertEqual((code, out), (1, "A\t2026-01-01\t1:00\nA\ttotal\t1:00\n"))

    # ---- usage errors
    def test_usage_errors(self):
        f = self.write("t.csv", "2026-01-01,A,09:00,10:00\n")
        cases = [
            [],
            [os.path.join(self.tmp.name, "nope.csv")],
            ["--rates", os.path.join(self.tmp.name, "nope.csv"), f],
            ["--bogus", f],
            [f, "--from"],
            ["--from"],
            ["--from", "2026-1-01", f],
            ["--person", " Kim\t", f],
            ["--person", "", f],
            ["--format", "csv", f],
            ["--from", "2026-01-01", "--from", "2026-01-01", f],
            [f, "extra"],
        ]
        for args in cases:
            with self.subTest(args=args):
                code, out, err = self.run_cli(*args)
                self.assertEqual((code, out), (2, ""))
                self.assertNotEqual(err, "")


if __name__ == "__main__":
    unittest.main()
