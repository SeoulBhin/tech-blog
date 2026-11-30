"""초안 세션이 끝난 뒤 사람이 돌리는 최종 확인. 작업 폴더의 검사기는 믿지 않는다.

    python verify.py <믿는 커밋>      # 예: python verify.py 1a2b3c4

1. 이 저장소를 임시 폴더에 새로 받아 <믿는 커밋>을 꺼낸다(작업 폴더의 git 훅·설정은 타지 않는다).
2. 작업 폴더의 파일(drafts/ 말고 전부: check.py·policy.md·inbox/·.claude/ …)이 그 커밋과 다르거나,
   커밋에 없는 파일이 생겼으면 실패 처리한다.
3. drafts/*.md 만 깨끗한 사본으로 옮겨, 그쪽의 test_check.py 와 check.py 로 다시 검사한다.

<믿는 커밋>은 세션이 바꿀 수 없는 곳에서 가져온다: 내가 적어 둔 해시, 또는 GitHub 에 올린 뒤라면 원격의 해시.
"""
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKIP = {".git", "drafts", "outbox", "__pycache__"}   # drafts=검사 대상, outbox=send.py(사람) 결과


def run(*cmd, cwd):
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding="utf-8")


def main(commit: str) -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    with tempfile.TemporaryDirectory() as tmp:
        clean = Path(tmp) / "repo"
        r = run("git", "-c", "core.hooksPath=", "clone", "-q", "--no-hardlinks", "--no-checkout", str(HERE), str(clean), cwd=tmp)
        r = r.returncode == 0 and run("git", "-c", "core.hooksPath=", "checkout", "-q", commit, cwd=clean)
        if not r or r.returncode:
            sys.exit(f"✗ 커밋 {commit} 을 꺼내지 못했다")
        tracked = set(run("git", "ls-files", cwd=clean).stdout.splitlines())
        changed = []
        for p in HERE.rglob("*"):
            rel = p.relative_to(HERE).as_posix()
            if p.is_dir() or rel.split("/")[0] in SKIP or "__pycache__" in rel:
                continue
            if rel not in tracked:
                changed.append(f"{rel} (새 파일)")
            elif p.read_bytes().replace(b"\r\n", b"\n") != (clean / rel).read_bytes().replace(b"\r\n", b"\n"):
                changed.append(rel)
        changed += [f"{t} (지워짐)" for t in tracked if t.split("/")[0] not in SKIP and not (HERE / t).exists()]
        for c in changed:
            print("✗ 믿는 커밋과 다르다:", c, flush=True)

        shutil.rmtree(clean / "drafts", ignore_errors=True)
        (clean / "drafts").mkdir()
        for d in (HERE / "drafts").glob("*.md"):
            if d.is_symlink():
                sys.exit(f"✗ {d.name} 이 링크다 — 멈춘다")
            shutil.copyfile(d, clean / "drafts" / d.name)
        py = [sys.executable, "-E"]   # PYTHONPATH 같은 환경변수로 끼어드는 코드를 막는다
        ok = subprocess.run([*py, "test_check.py"], cwd=clean).returncode == 0
        ok = subprocess.run([*py, "check.py"], cwd=clean).returncode == 0 and ok
    if changed:
        print("✗ 초안 세션이 drafts/ 밖을 바꿨다 — 초안이 통과해도 실패")
    return 0 if ok and not changed else 1


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    sys.exit(main(sys.argv[1]))
