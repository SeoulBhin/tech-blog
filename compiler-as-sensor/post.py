"""세션이 끝난 최종 코드에 사후 검사를 돌린다. 세 조건 같은 기준.

    python post.py <runs 폴더>/python_3      → <runs 폴더>/python_3.post.json

  python·mypy 조건: timesheet.py 에 mypy --strict(오류 수, 오류 코드별) 와 mypy --check-untyped-defs(표기 없이도 보이는 오류)
  rust 조건: 소스만 새 폴더에 복사해 cargo clippy(경고 수, 린트별)
  공통: 본 코드 줄 수(loc), 세션이 쓴 시험 코드 줄 수(test_loc)
mypy 는 runs 폴더의 _mypy venv 를 쓴다.
"""
import json
import re
import shutil
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

CARGO = str(Path.home() / ".cargo" / "bin" / "cargo")


def loc(paths):
    return sum(len([l for l in p.read_text(encoding="utf-8", errors="replace").splitlines() if l.strip()]) for p in paths)


def mypy(runs: Path, d: Path, *flags):
    py = runs / "_mypy" / "Scripts" / "python.exe"
    p = subprocess.run([str(py), "-m", "mypy", *flags, "--no-incremental", "timesheet.py"], cwd=d,
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    codes = Counter(re.findall(r"error: .*\[([\w-]+)\]$", p.stdout, re.M))
    lines = [l for l in p.stdout.splitlines() if ": error:" in l]
    return sum(codes.values()), dict(codes), lines


def main(path):
    sys.stdout.reconfigure(encoding="utf-8")
    d = Path(path).resolve()
    runs, cond = d.parent, d.name.split("_")[0]
    r: dict[str, object] = {"run": d.name}
    if cond in ("python", "mypy"):
        main_py = [d / "timesheet.py"] if (d / "timesheet.py").exists() else []
        tests = [p for p in d.glob("*.py") if p.name != "timesheet.py"]
        r["loc"], r["test_loc"] = loc(main_py), loc(tests)
        if main_py:
            r["mypy_strict"], r["mypy_strict_codes"], _ = mypy(runs, d, "--strict")
            r["mypy_untyped"], r["mypy_untyped_codes"], r["mypy_untyped_lines"] = mypy(runs, d, "--check-untyped-defs")
    else:
        r["loc"] = loc(list((d / "src").rglob("*.rs")))
        r["test_loc"] = loc(list((d / "tests").rglob("*.rs"))) if (d / "tests").exists() else 0
        tmp = Path(tempfile.mkdtemp(prefix="post_rust_"))
        for p in d.iterdir():
            if p.name not in ("target", ".git", ".claude"):
                (shutil.copytree if p.is_dir() else shutil.copy2)(p, tmp / p.name)
        p = subprocess.run([CARGO, "clippy", "--all-targets", "--quiet"], cwd=tmp, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=600)
        names = Counter(a or b for a, b in re.findall(r"#\[warn\(clippy::([\w_]+)\)\]|help: for further information visit .*#([\w_]+)", p.stderr))
        r["clippy"] = len(re.findall(r"^warning: (?!`)", p.stderr, re.M)) - len(re.findall(r"^warning: .*generated \d+ warning", p.stderr, re.M))
        r["clippy_lints"] = dict(names)
        r["clippy_ok"] = p.returncode == 0
        # #[test] 개수(src 안 단위 시험 포함)
        r["rust_tests"] = sum(f.read_text(encoding="utf-8", errors="replace").count("#[test]") for f in d.rglob("*.rs")
                              if "target" not in f.parts)
    if cond != "rust":
        r["py_tests"] = sum(len(re.findall(r"^\s*def test_", p.read_text(encoding="utf-8", errors="replace"), re.M))
                            for p in d.glob("*.py"))
    (runs / f"{d.name}.post.json").write_text(json.dumps(r, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in r.items() if not k.endswith("_lines")}, ensure_ascii=False))


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    main(sys.argv[1])
