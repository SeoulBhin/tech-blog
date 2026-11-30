"""같은 모델·같은 요청 한 줄로 세 조건(rust / python / mypy)의 새 claude -p 세션을 띄운다.

    python run.py rust 1 <runs 폴더>         # rust 조건 1회차
    python run.py mypy 3 <runs 폴더> --dry   # 폴더만 만들고 세션은 안 띄움

조건끼리 다른 건 실행 폴더의 CLAUDE.md 한 파일뿐이다(task/CLAUDE.<조건>.md). SPEC.md 와 요청 문장은 같다.
  rust    Rust(표준 라이브러리만), cargo build/run/test/clippy
  python  Python 3.13(표준 라이브러리만), python·unittest. 타입 검사기 없음
  mypy    python 조건 + ../_mypy/Scripts/python -m mypy --strict .
runs 폴더는 블로그 폴더 밖에 둔다(상위 CLAUDE.md 가 세션에 실리지 않게). mypy 조건을 쓰려면
runs 폴더에 _mypy venv 가 있어야 한다:  python -m venv <runs>/_mypy && <runs>/_mypy/Scripts/python -m pip install mypy
숨긴 채점 시험(grader/)은 runs 폴더로 복사하지 않는다.
"""
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).parent
TASK = HERE / "task"
REQUEST = "SPEC.md 대로 timesheet CLI 를 만들어줘."
MODEL, EFFORT = "claude-opus-5-5", "medium"
FLAGS = [
    "--model", MODEL, "--effort", EFFORT,
    "--strict-mcp-config",            # 사용자 Gmail·Drive·Calendar 커넥터가 실리지 않게
    "--setting-sources", "project",   # 사용자 플러그인·훅·권한 설정을 빼고 실험 폴더 설정만
    "--permission-mode", "auto",      # 세 조건 같은 권한
    "--max-budget-usd", "5",
    "--output-format", "stream-json", "--verbose",
]


def env():
    e = dict(os.environ)
    cargo = str(Path.home() / ".cargo" / "bin")
    e["PATH"] = cargo + os.pathsep + e.get("PATH", "")  # 세 조건 모두 같은 PATH
    return e


def main(cond, n, runs, *opt):
    sys.stdout.reconfigure(encoding="utf-8")
    assert cond in ("rust", "python", "mypy")
    runs = Path(runs).resolve()
    if cond == "mypy":
        assert (runs / "_mypy" / "Scripts" / "python.exe").exists() or (runs / "_mypy" / "bin" / "python").exists()
    d = runs / f"{cond}_{n}"
    if d.exists():
        sys.exit(f"{d} 가 이미 있다 — 회차마다 새 폴더")
    d.mkdir(parents=True)
    shutil.copy(TASK / "SPEC.md", d / "SPEC.md")
    shutil.copy(TASK / f"CLAUDE.{cond}.md", d / "CLAUDE.md")
    if "--dry" in opt:
        return 0
    log = runs / f"{d.name}.jsonl"
    t = time.time()
    with open(log, "w", encoding="utf-8") as f:
        subprocess.run(["claude", "-p", REQUEST, *FLAGS], cwd=d, stdout=f, stderr=subprocess.STDOUT,
                       stdin=subprocess.DEVNULL, timeout=2400, env=env())
    wall = time.time() - t
    (runs / f"{d.name}.wall.json").write_text(json.dumps({"wall_s": round(wall, 1)}), encoding="utf-8")
    print(f"{d.name}: {wall:.0f}초 → {log.name}")
    return 0


if __name__ == "__main__":
    if len(sys.argv) < 4:
        sys.exit(__doc__)
    sys.exit(main(*sys.argv[1:]))
