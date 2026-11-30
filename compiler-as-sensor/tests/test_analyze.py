"""analyze.py 시험. fixtures/ 는 일부러 깨뜨린 코드로 만든 실제 rustc·clippy·cargo test·mypy·unittest 출력이다.

    python -m unittest tests/test_analyze.py
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parent))
from analyze import analyze, classify  # noqa: E402

FX = HERE / "fixtures"


def fx(name):
    return (FX / f"{name}.txt").read_text(encoding="utf-8")


class Classify(unittest.TestCase):
    def test_rustc_error(self):
        self.assertEqual(classify("cargo build", fx("build_err"))[0], {"compile": 1})

    def test_clippy_warnings(self):
        found, can = classify("cargo clippy --all-targets", fx("clippy"))
        self.assertEqual(found, {"clippy": 3})
        self.assertIn("clippy", can)

    def test_cargo_test_failure_is_not_runtime(self):
        self.assertEqual(classify("cargo test 2>&1 | tail -20", fx("test"))[0], {"test": 1})

    def test_cargo_run_panic(self):
        self.assertEqual(classify("cargo run --quiet -- x.txt", fx("run"))[0], {"runtime": 1})

    def test_mypy(self):
        self.assertEqual(classify("../_mypy/Scripts/python -m mypy --strict .", fx("mypy"))[0], {"mypy": 2})

    def test_python_traceback(self):
        self.assertEqual(classify("python timesheet.py in.txt", fx("py"))[0], {"runtime": 1})

    def test_unittest_failed(self):
        self.assertEqual(classify("python -m unittest -v", fx("ut"))[0], {"test": 2})

    def test_mypy_and_unittest_in_one_command(self):
        found, can = classify("python -m unittest && ../_mypy/Scripts/python -m mypy --strict .",
                              fx("ut") + "\n" + fx("mypy"))
        self.assertEqual(found, {"test": 2, "mypy": 2})

    def test_clippy_deny_warnings_is_clippy_not_compile(self):
        # 재파일럿 rust_p2 에서 실제로 나온 꼴: cargo test 와 clippy -D warnings 를 한 명령으로
        out = ("test result: ok. 10 passed; 0 failed\n\n"
               "error: very complex type used. Consider factoring parts into `type` definitions\n"
               "   --> src\\main.rs:152:24\n"
               "    = help: for further information visit https://rust-lang.github.io/rust-clippy/rust-1.100.0/index.html#type_complexity\n"
               "    = note: `-D clippy::type-complexity` implied by `-D warnings`\n\n"
               "error: could not compile `timesheet` (bin \"timesheet\") due to 1 previous error\n")
        found, can = classify("cargo test --quiet && cargo clippy --quiet -- -D warnings", out)
        self.assertEqual(found, {"clippy": 1})
        self.assertIn("clippy", can)

    def test_unittest_grep_without_summary_is_test(self):
        out = "FAIL: test_x (t.T.test_x)\nTraceback (most recent call last):\n  File \"t.py\", line 3\nAssertionError: 1 != 2\n"
        self.assertEqual(classify("python -m unittest 2>&1 | grep -A12 FAIL:", out)[0], {"test": 1})

    def test_clean(self):
        self.assertEqual(classify("cargo build", "    Finished `dev` profile")[0], {})


def fake_log(steps):
    """steps: [("bash", cmd, output) | ("edit",)] → stream-json 줄."""
    lines = [json.dumps({"type": "system", "subtype": "init", "model": "m"})]
    for i, s in enumerate(steps):
        if s[0] == "edit":
            use = {"type": "tool_use", "id": f"t{i}", "name": "Edit", "input": {"file_path": "src/main.rs"}}
            out = "ok"
        else:
            use = {"type": "tool_use", "id": f"t{i}", "name": "Bash", "input": {"command": s[1]}}
            out = s[2]
        lines.append(json.dumps({"type": "assistant", "message": {"content": [use]}}))
        lines.append(json.dumps({"type": "user", "message": {"content": [
            {"type": "tool_result", "tool_use_id": f"t{i}", "content": out}]}}))
    lines.append(json.dumps({"type": "result", "duration_ms": 1000, "num_turns": 3, "total_cost_usd": 0.1}))
    return "\n".join(lines)


class Cycles(unittest.TestCase):
    def run_log(self, steps):
        with tempfile.TemporaryDirectory() as t:
            p = Path(t) / "rust_x.jsonl"
            p.write_text(fake_log(steps), encoding="utf-8")
            return analyze(p)[0]

    def test_error_edit_rerun_is_one_fix(self):
        r = self.run_log([("bash", "cargo build", fx("build_err")), ("edit",), ("bash", "cargo build", "Finished")])
        self.assertEqual(r["fix_cycles"], {"compile": 1})
        self.assertEqual(r["errors"]["compile"], {"runs_with_errors": 1, "errors_total": 1})

    def test_rerun_without_edit_is_not_a_fix(self):
        r = self.run_log([("bash", "cargo build", fx("build_err")), ("bash", "cargo build", fx("build_err"))])
        self.assertEqual(r["fix_cycles"], {})

    def test_two_rounds(self):
        r = self.run_log([("bash", "cargo build", fx("build_err")), ("edit",), ("bash", "cargo test", fx("build_err")),
                          ("edit",), ("bash", "cargo test", "test result: ok. 3 passed")])
        self.assertEqual(r["fix_cycles"], {"compile": 2})

    def test_clippy_fixed_only_by_clippy_rerun(self):
        r = self.run_log([("bash", "cargo clippy", fx("clippy")), ("edit",), ("bash", "cargo build", "Finished"),
                          ("bash", "cargo clippy", "Finished")])
        self.assertEqual(r["fix_cycles"], {"clippy": 1})


if __name__ == "__main__":
    unittest.main()
