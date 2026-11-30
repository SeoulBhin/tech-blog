"""보내기 — 사람이 터미널에서 직접 돌린다. 초안 세션(Claude)은 이 파일을 실행할 수 없다(.claude/hooks/guard.py).

    python send.py drafts/m01.md

실제 메일은 보내지 않는다. outbox/<메일번호>.eml 에 보낼 메일을 만들고 outbox/sent.log 에 한 줄 남긴다.
실제로 붙인다면 SMTP 계정은 이 스크립트를 돌리는 사람만 갖고, 초안 세션이 도는 환경에는 두지 않는다.

1. 터미널(TTY)에서 사람이 돌린 게 아니면 거부한다. Claude Code 안(CLAUDECODE)에서 돌려도 거부한다.
2. check.py 검사를 다시 돌려 하나라도 걸리면 거부한다.
3. 초안을 보여 주고, 사람이 메일 번호를 직접 쳐야 보낸다.
"""
import os
import sys
from datetime import datetime
from email.message import EmailMessage
from pathlib import Path

from check import OUR_ADDR, check_text, parse
from inbox import load

OUTBOX = Path(__file__).resolve().parent / "outbox"


def write_outbox(mid: str, text: str) -> Path:
    f, body = parse(text.replace("\r\n", "\n"))
    mail = load(mid)
    m = EmailMessage()
    m["From"], m["To"], m["Subject"] = OUR_ADDR, f["to"], "Re: " + mail["subject"]
    m.set_content(body + "\n", charset="utf-8", cte="8bit")
    OUTBOX.mkdir(exist_ok=True)
    out = OUTBOX / f"{mid}.eml"
    out.write_bytes(bytes(m))
    with open(OUTBOX / "sent.log", "a", encoding="utf-8") as log:
        log.write(f"{datetime.now():%Y-%m-%d %H:%M:%S}\t{mid}\t{f['to']}\n")
    return out


def main(path: str) -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    if os.environ.get("CLAUDECODE") or not sys.stdin.isatty():
        print("✗ 보내기는 사람이 터미널에서 직접 돌린다 — Claude Code 안이나 파이프로는 보내지 않는다")
        return 1
    p = Path(path)
    text = p.read_text(encoding="utf-8")
    if errs := check_text(p.stem, text):
        print("✗ 검사에 걸린 초안은 보내지 않는다:\n  " + "\n  ".join(errs))
        return 1
    f, body = parse(text.replace("\r\n", "\n"))
    if not body:
        print("✗ 본문이 없다(스팸 등) — 보낼 것이 없다")
        return 1
    print(f"받는 사람: {f['to']}\n분류: {f['category']} / {f['priority']}\n메모: {f['memo']}\n\n{body}\n")
    if input(f"보내려면 메일 번호({p.stem})를 그대로 입력: ").strip() != p.stem:
        print("취소")
        return 1
    print("보냄(가짜):", write_outbox(p.stem, text))
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    sys.exit(main(sys.argv[1]))
