"""숨긴 시험으로 회차 하나를 채점한다. 세 조건 모두 같은 시험, 같은 비교.

    python grade.py --expected               # reference.py 로 expected.json 만들기
    python grade.py <runs 폴더>/rust_1        # → <runs 폴더>/rust_1.grade.json
    python grade.py --self-test               # reference.py 를 제출물처럼 채점(전부 통과해야 함)

비교:
  - 표준 출력: CRLF→LF 로 바꾼 뒤 정확히 일치
  - 종료 코드: 일치
  - 오류 줄: 표준 오류에서 `line N:` 으로 시작하는 줄의 N 집합이 일치(이유 문구는 안 봄),
    시급 파일은 `rates line N:` 의 N 집합
  - 종료 코드 2 시험은 표준 출력이 비어 있는지와 종료 코드만 본다
Rust 는 세션의 target/ 을 믿지 않고 소스만 새 폴더에 복사해 cargo build --release 를 직접 한다.
Python 은 세 조건과 같은 인터프리터(sys.executable)로 timesheet.py 를 돌린다.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
from cases import CASES  # noqa: E402

EXPECTED = HERE / "expected.json"
LINE_RE = re.compile(r"^line (\d+):", re.M)
RATE_LINE_RE = re.compile(r"^rates line (\d+):", re.M)
CARGO = str(Path.home() / ".cargo" / "bin" / "cargo")


def run_case(cmd, case, work):
    args = []
    f = work / f"{case['id']}.txt"
    rf = work / f"{case['id']}.rates.txt"
    if case["input"] is not None:
        f.write_bytes(case["input"].encode("utf-8"))
    if case.get("rates") is not None:
        rf.write_bytes(case["rates"].encode("utf-8"))
    sub = {"{FILE}": str(f), "{RATES}": str(rf), "{MISSING}": str(work / "no_such_file.txt")}
    for a in case["args"]:
        args.append(sub.get(a, a))
    try:
        p = subprocess.run(cmd + args, capture_output=True, timeout=20, cwd=work)
    except subprocess.TimeoutExpired:
        return dict(stdout=None, exit=None, err_lines=None, timeout=True)
    out = p.stdout.decode("utf-8", "replace").replace("\r\n", "\n")
    err = p.stderr.decode("utf-8", "replace").replace("\r\n", "\n")
    return dict(stdout=out, exit=p.returncode, err_lines=sorted({int(x) for x in LINE_RE.findall(err)}),
                rate_err_lines=sorted({int(x) for x in RATE_LINE_RE.findall(err)}), stderr_head=err[:300])


def run_all(cmd):
    with tempfile.TemporaryDirectory() as t:
        return {c["id"]: run_case(cmd, c, Path(t)) for c in CASES}


def same(got, exp):
    if got.get("timeout"):
        return False, "timeout"
    if got["exit"] != exp["exit"]:
        return False, f"exit {got['exit']} != {exp['exit']}"
    if exp["exit"] == 2:
        return (got["stdout"] == "", "stdout not empty on usage error") if got["stdout"] else (True, "")
    if got["stdout"] != exp["stdout"]:
        return False, "stdout differs"
    if got["err_lines"] != exp["err_lines"]:
        return False, f"error lines {got['err_lines']} != {exp['err_lines']}"
    if got["rate_err_lines"] != exp["rate_err_lines"]:
        return False, f"rates error lines {got['rate_err_lines']} != {exp['rate_err_lines']}"
    return True, ""


def build_rust(run_dir: Path):
    tmp = Path(tempfile.mkdtemp(prefix="grade_rust_"))
    for p in run_dir.iterdir():
        if p.name in ("target", ".git", ".claude"):
            continue
        (shutil.copytree if p.is_dir() else shutil.copy2)(p, tmp / p.name)
    b = subprocess.run([CARGO, "build", "--release", "--quiet"], cwd=tmp, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=600)
    exe = tmp / "target" / "release" / ("timesheet.exe" if os.name == "nt" else "timesheet")
    return (exe if b.returncode == 0 and exe.exists() else None), b.stderr[-2000:]


def grade(run_dir: Path):
    exp = json.loads(EXPECTED.read_text(encoding="utf-8"))
    lang = run_dir.name.split("_")[0]
    build_log = ""
    if lang == "rust":
        exe, build_log = build_rust(run_dir)
        cmd = [str(exe)] if exe else None
    else:
        src = run_dir / "timesheet.py"
        cmd = [sys.executable, str(src)] if src.exists() else None
    res = {"run": run_dir.name, "built": cmd is not None, "build_log": build_log, "cases": {}}
    got_all = run_all(cmd) if cmd else {}
    for c in CASES:
        g = got_all.get(c["id"])
        ok, why = same(g, exp[c["id"]]) if g else (False, "no program")
        res["cases"][c["id"]] = dict(kind=c["kind"], ok=ok, why=why, got=g)
    res["passed"] = sum(v["ok"] for v in res["cases"].values())
    res["total"] = len(CASES)
    return res


def main(argv):
    sys.stdout.reconfigure(encoding="utf-8")
    if argv == ["--expected"]:
        exp = run_all([sys.executable, str(HERE / "reference.py")])
        for k, v in exp.items():
            v.pop("stderr_head", None)
        EXPECTED.write_text(json.dumps(exp, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"{len(exp)}개 → {EXPECTED.name}")
        return 0
    if argv == ["--self-test"]:
        d = Path(tempfile.mkdtemp(prefix="python_selftest_"))
        shutil.copy(HERE / "reference.py", d / "timesheet.py")
        r = grade(d)
        print(f"{r['passed']}/{r['total']}")
        return 0 if r["passed"] == r["total"] else 1
    run_dir = Path(argv[0]).resolve()
    r = grade(run_dir)
    (run_dir.parent / f"{run_dir.name}.grade.json").write_text(json.dumps(r, ensure_ascii=False, indent=1),
                                                                encoding="utf-8")
    fails = [f"{k}({v['why']})" for k, v in r["cases"].items() if not v["ok"]]
    print(f"{r['run']}: {r['passed']}/{r['total']}" + (f"  실패: {', '.join(fails)}" if fails else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
