"""PreToolUse 훅 — 이 폴더에서 도는 Claude 세션은 초안만 쓸 수 있다. 보내기는 사람이 터미널에서 send.py 로.

허용 목록 방식이다(막을 것을 나열하지 않고, 되는 것만 적는다):
  - 읽기: Read · Glob · Grep 은 READABLE 에 적은 파일·폴더만(Glob·Grep 은 path 필수, 패턴은 파일 이름만), Skill
  - 쓰기: Edit · Write 는 drafts/*.md 만
  - 명령: `python inbox.py …` · `python check.py …` 두 가지만, 셸 기호 없이
그 밖의 도구(MCP 커넥터, WebFetch, PowerShell, 하위 에이전트 …)는 전부 거부한다.
권한 모드(auto 등)·--allowedTools 와 상관없이 도구가 실행되기 전에 돈다. 종료 코드 2 = 거부.
Claude Code 는 종료 코드 2 만 막는다 — 훅이 죽으면(1) 그냥 통과다. 그래서 어떤 예외든 2 로 끝낸다.
"""
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DRAFTS = ROOT / "drafts"
READABLE = [ROOT / n for n in ("inbox", "drafts", "policy.md", "check.py", "inbox.py", "README.md", ".claude/skills/triage-mail")]
COMMAND = re.compile(r"python (inbox|check)\.py( [\w./-]+)*")


def _key(p: Path) -> str:
    return os.path.normcase(str(p))   # Windows 는 대소문자 구분 없이 비교


def inside(raw, write=False) -> bool:
    """raw 경로를 풀어서(링크·.. 포함) 허용한 곳 안인지. 모르는 형식은 거부."""
    if not isinstance(raw, str) or not raw or raw.startswith("~"):
        return False
    p = (ROOT / raw).resolve()   # 절대 경로면 ROOT 가 무시되고, /Users 같은 드라이브 없는 경로도 C:\Users 로 풀린다
    if write:
        return _key(p.parent) == _key(DRAFTS) and p.suffix == ".md"
    k = _key(p)
    return any(k == _key(a) or k.startswith(_key(a) + os.sep) for a in READABLE)


def name_filter(pattern) -> bool:
    """Glob·Grep 패턴은 파일 이름 거르개(`*.eml`)만. 글롭 문법을 풀지 않는다 — 경로·{}·[] 가 들어가면 거부."""
    return isinstance(pattern, str) and not re.search(r"[/\\{}\[\]~:]|\.\.", pattern)


def decide(tool: str, args: dict) -> str | None:
    """거부 사유를 돌려준다. 허용이면 None."""
    if not isinstance(args, dict):
        return "tool_input 형식이 이상하다"
    if tool == "Skill":
        return None
    where = "inbox/·drafts/·policy.md·check.py·inbox.py·README.md·스킬 폴더"
    if tool == "Read":
        return None if inside(args.get("file_path")) else f"읽기는 {where} 만 된다: {args.get('file_path')}"
    if tool in ("Glob", "Grep"):
        # Glob 의 pattern, Grep 의 glob 이 파일 이름 거르개. Grep 의 pattern 은 내용 정규식이라 보지 않는다
        names = args.get("pattern") if tool == "Glob" else args.get("glob", "*")
        if not name_filter(names):
            return f"패턴은 파일 이름만 된다(/ \\ {{}} [] .. ~ : 없이), 폴더는 path 로: {names}"
        path = args.get("path")
        return None if inside(path) else f"검색은 path 를 {where} 중 하나로 줘야 된다(예: path=inbox, pattern=*.eml): {path}"
    if tool in ("Edit", "Write"):
        return None if inside(args.get("file_path"), write=True) else f"쓰기는 drafts/*.md 만 된다: {args.get('file_path')}"
    if tool == "Bash":
        cmd = args.get("command")
        if isinstance(cmd, str) and COMMAND.fullmatch(cmd.strip()):
            return None
        return f"명령은 `python inbox.py …`·`python check.py …` 만 된다(cd·&&·파이프 없이, 작업 폴더는 이미 저장소 루트): {str(cmd)[:80]}"
    return f"이 세션에서 쓸 수 없는 도구: {tool} — 초안 세션은 읽기·drafts 쓰기·검사만 한다"


if __name__ == "__main__":
    try:
        sys.stderr.reconfigure(encoding="utf-8")
        event = json.loads(sys.stdin.buffer.read().decode("utf-8"))
        why = decide(str(event.get("tool_name", "")), event.get("tool_input") or {})
    except BaseException as e:  # 막아야 할 때 죽으면 통과가 된다(fail-open) → 무조건 거부
        why = f"훅이 입력을 처리하지 못해 거부한다: {type(e).__name__}"
    if why:
        print(why, file=sys.stderr)
        sys.exit(2)
