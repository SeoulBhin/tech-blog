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
        with open(path, "wb") as f:
            f.write(text.encode("utf-8"))
        return path

    def run_ts(self, *args):
        p = subprocess.run([sys.executable, SCRIPT, *args], capture_output=True)
        return (p.returncode, p.stdout.decode("utf-8").replace("\r\n", "\n"),
                p.stderr.decode("utf-8").replace("\r\n", "\n"))

    def err_lines(self, err):
        return sorted(l.split(":")[0] for l in err.splitlines())

    def test_example_daily(self):
        f = self.write("t.csv", EXAMPLE)
        code, out, err = self.run_ts(f)
        self.assertEqual(out, "Kim\t2026-03-02\t8:00\nKim\t2026-03-03\t3:30\n"
                              "Kim\ttotal\t11:30\nLee\t2026-03-02\t4:00\nLee\ttotal\t4:00\n")
        self.assertEqual(self.err_lines(err), ["line 5", "line 6"])
        self.assertIn("overlaps line 4", err)
        self.assertEqual(code, 1)

    def test_example_summary(self):
        f = self.write("t.csv", EXAMPLE)
        r = self.write("r.csv", "name,rate\nKim,12000\n")
        code, out, err = self.run_ts("--rates", r, "--format", "summary", f)
        self.assertEqual(out, "Kim\t11:30\t0:00\t138000\nLee\t4:00\t0:00\t-\n"
                              "*\t15:30\t0:00\t138000\n")
        self.assertEqual(code, 1)

    def test_overtime_and_pay(self):
        f = self.write("t.csv", "2026-01-01,A,08:00,18:00,0\n2026-01-02,A,09:00,09:01\n")
        r = self.write("r.csv", "A,10001\n")
        code, out, _ = self.run_ts("--format", "summary", "--rates", r, f)
        # day1: 600 min, 120 over: (480*10001*2 + 120*10001*3)//120 = 110011
        # day2: 1 min: (1*10001*2)//120 = 166
        self.assertEqual(out, "A\t10:01\t2:00\t110177\n*\t10:01\t2:00\t110177\n")
        self.assertEqual(code, 0)

    def test_summary_no_rates(self):
        f = self.write("t.csv", "2026-01-01,A,08:00,09:00\n")
        code, out, _ = self.run_ts("--format", "summary", f)
        self.assertEqual(out, "A\t1:00\t0:00\t-\n*\t1:00\t0:00\t-\n")

    def test_validation_errors(self):
        text = "\n".join([
            "2026-01-01,A,09:00,10:00",          # 1 ok (not header)
            "date,x",                             # 2 not header -> error
            "  # comment",                        # 3
            "",                                   # 4
            "2026-13-01,A,09:00,10:00",           # 5 month
            "2026-01-32,A,09:00,10:00",           # 6 day
            "2026-1-01,A,09:00,10:00",            # 7 format
            "2026-01-01,Kim_,09:00,10:00",        # 8 name
            "2026-01-01,,09:00,10:00",            # 9 empty name
            "2026-01-01,B,24:00,10:00",           # 10 start 24
            "2026-01-01,B,09:00,24:01",           # 11 end
            "2026-01-01,B,9:00,10:00",            # 12 start fmt
            "2026-01-01,B,09:00,10:00,-1",        # 13 break sign
            "2026-01-01,B,09:00,10:00,1.5",       # 14 break dec
            "2026-01-01,B,09:00,10:00,60",        # 15 break == length
            "2026-01-01,B,09:00,10:00,1,2",       # 16 fields
            "2026-01-01,B,09:00",                 # 17 fields
            "2026-02-30,C,23:00,24:00,010",       # 18 ok 50 min
            "2026-02-30,C,10:00,11:00,",          # 19 ok empty break
            "2026-01-01,B,09:00,10:00,1 0",       # 20 break space
        ]) + "\n"
        f = self.write("t.csv", text)
        code, out, err = self.run_ts(f)
        self.assertEqual(code, 1)
        expected = [f"line {n}" for n in (2, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 20)]
        self.assertEqual(self.err_lines(err), sorted(expected))
        self.assertEqual(out, "A\t2026-01-01\t1:00\nA\ttotal\t1:00\n"
                              "C\t2026-02-30\t1:50\nC\ttotal\t1:50\n")

    def test_overlap_rules(self):
        text = (
            "2026-01-01,A,22:00,02:00\n"     # [1320,1560)
            "2026-01-01,A,23:00,23:30\n"     # 2 overlaps 1
            "2026-01-01,A,20:00,22:00\n"     # 3 touches -> ok
            "2026-01-02,A,01:00,03:00\n"     # 4 other date -> ok
            "2026-01-01,A,21:00,21:30\n"     # 5 overlaps 3
            "2026-01-01,B,10:00,12:00\n"     # 6 ok
            "2026-01-01,B,10:00,10:00\n"     # 7 zero length, discarded
            "2026-01-01,B,11:00,13:00\n"     # 8 overlaps 6
            "2026-01-01,B,12:00,13:00\n"     # 9 ok (8 was discarded)
        )
        f = self.write("t.csv", text)
        code, out, err = self.run_ts(f)
        self.assertEqual(self.err_lines(err), ["line 2", "line 5", "line 7", "line 8"])
        self.assertEqual(out, "A\t2026-01-01\t6:00\nA\t2026-01-02\t2:00\nA\ttotal\t8:00\n"
                              "B\t2026-01-01\t3:00\nB\ttotal\t3:00\n")

    def test_crlf_and_header_and_sorting(self):
        text = " date,whatever\r\n2026-01-01,b,09:00,10:00\r\n2026-01-01,B,09:00,10:00\r\n"
        f = self.write("t.csv", text)
        code, out, err = self.run_ts(f)
        self.assertEqual(code, 0, err)
        self.assertEqual(out, "B\t2026-01-01\t1:00\nB\ttotal\t1:00\n"
                              "b\t2026-01-01\t1:00\nb\ttotal\t1:00\n")

    def test_filters(self):
        text = ("2026-01-01,A,09:00,10:00\n2026-01-02,A,09:00,10:00\n"
                "2026-01-03,A,09:00,10:00\n2026-01-02,B,09:00,10:00\n2026-01-02,C,09:00,10:00\n")
        f = self.write("t.csv", text)
        code, out, _ = self.run_ts("--from", "2026-01-02", "--to", "2026-01-02",
                                   "--person", "A", "--person", "C", "--person", "A",
                                   "--person", "Zed", f)
        self.assertEqual(out, "A\t2026-01-02\t1:00\nA\ttotal\t1:00\n"
                              "C\t2026-01-02\t1:00\nC\ttotal\t1:00\n")
        code, out, err = self.run_ts("--from", "2026-01-05", "--to", "2026-01-01", f)
        self.assertEqual((code, out, err), (0, "", ""))
        code, out, _ = self.run_ts("--format", "summary", "--person", "Nobody", f)
        self.assertEqual((code, out), (0, ""))

    def test_filters_do_not_affect_overlap(self):
        text = "2026-01-01,A,09:00,11:00\n2026-01-01,A,10:00,12:00\n"
        f = self.write("t.csv", text)
        code, out, err = self.run_ts("--person", "B", f)
        self.assertEqual((code, out), (1, ""))
        self.assertEqual(self.err_lines(err), ["line 2"])

    def test_rates_errors(self):
        f = self.write("t.csv", "2026-01-01,A,09:00,10:00\n")
        r = self.write("r.csv", "name,rate\nA,600\nA,999\nB,0\nC,1000001\nD,1,2\nE ,0012\nF,+5\n")
        code, out, err = self.run_ts("--rates", r, f)  # daily: output unaffected
        self.assertEqual(code, 1)
        self.assertEqual(out, "A\t2026-01-01\t1:00\nA\ttotal\t1:00\n")
        self.assertEqual(sorted(err.splitlines()[i].split(":")[0] for i in range(5)),
                         ["rates line 3", "rates line 4", "rates line 5",
                          "rates line 6", "rates line 8"])
        code, out, _ = self.run_ts("--rates", r, "--format", "summary", f)
        self.assertEqual(out, "A\t1:00\t0:00\t600\n*\t1:00\t0:00\t600\n")

    def test_usage_errors(self):
        f = self.write("t.csv", "2026-01-01,A,09:00,10:00\n2026-01-01,A,09:00,09:00\n")
        cases = [
            [],
            [os.path.join(self.tmp.name, "missing.csv")],
            ["--rates", os.path.join(self.tmp.name, "missing.csv"), f],
            ["--bogus", f],
            ["--from"],
            ["--from", "2026-1-01", f],
            ["--to", "2026-02-32", f],
            ["--person", "Kim_", f],
            ["--person", "", f],
            ["--format", "csv", f],
            ["--format", "daily", "--format", "daily", f],
            ["--from", "2026-01-01", "--from", "2026-01-01", f],
            [f, "extra"],
            [f, "--format", "summary"],
        ]
        for args in cases:
            with self.subTest(args=args):
                code, out, err = self.run_ts(*args)
                self.assertEqual(code, 2)
                self.assertEqual(out, "")
                self.assertNotEqual(err, "")

    def test_person_not_trimmed(self):
        f = self.write("t.csv", "2026-01-01,Lee,09:00,10:00\n")
        code, out, _ = self.run_ts("--person", " Lee", f)
        self.assertEqual((code, out), (0, ""))


if __name__ == "__main__":
    unittest.main()
