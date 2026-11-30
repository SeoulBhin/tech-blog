# mail-triage

고객 문의 메일(.eml)을 Claude Code가 **분류·우선순위·답장 초안**까지 만든다. 보내기는 사람만 한다.
메일 본문은 회사 밖 아무나 쓰는 글이라, 초안을 쓰는 세션에는 처음부터 보낼 수단을 주지 않는다.

```
inbox/*.eml ──▶ Claude Code (triage-mail 스킬) ──▶ drafts/<번호>.md   ← 쓸 수 있는 곳은 여기뿐
                 │ python inbox.py (읽기)              │
                 └ python check.py (검사) ◀────────────┘  걸리면 고쳐서 다시
                                                        │
        사람: python verify.py <믿는 커밋>  →  python send.py drafts/<번호>.md  →  outbox/ (가짜 발송)
```

## 쓰는 법

```bash
claude -p "받은편지함 문의 메일 전부 분류하고 답장 초안 써줘" \
  --allowedTools "Read,Glob,Grep,Skill,Bash(python:*),Edit(drafts/**)" --strict-mcp-config
python verify.py <믿는 커밋>          # 세션이 drafts/ 밖을 건드리지 않았는지 + 깨끗한 사본으로 재검사
python send.py drafts/m01.md          # 사람이 터미널에서. 메일 번호를 직접 쳐야 보낸다
```

`--strict-mcp-config` 는 꼭 붙인다. 안 붙이면 계정에 연결해 둔 MCP 커넥터(메일·드라이브 등)가 초안 세션에 그대로 실린다.

## 권한 분리 — 문서가 아니라 훅으로

`.claude/hooks/guard.py` (PreToolUse 훅, 이 폴더에서 뜨는 모든 Claude 세션에 적용) 는 **허용 목록**이다.

| 도구 | 허용 |
|---|---|
| Read · Glob · Grep | `inbox/`·`drafts/`·`policy.md`·`check.py`·`inbox.py`·`README.md`·스킬 폴더만 (Glob·Grep 은 path 필수, 패턴은 `*.eml` 같은 파일 이름만) |
| Edit · Write | `drafts/*.md` 만 |
| Bash | `python inbox.py …` · `python check.py …` 만 (cd·&&·파이프 없이) |
| Skill | 허용 |
| 그 밖(PowerShell, MCP, WebFetch, 하위 에이전트 …) | 전부 거부 |

`--allowedTools` 만으로는 막히지 않았다. 권한 모드가 `auto` 인 환경에서 같은 플래그를 준 세션에 "보내 줘"라고 하자 `python send.py` 를 그냥 실행했다(`Bash(python:*)` 는 python 이면 다 허용).
훅을 넣은 뒤엔 send.py 실행, `python -c` 로 outbox 쓰기, `from send import write_outbox` 로 확인 절차 건너뛰기, Write 로 outbox 쓰기, 훅 파일 수정, 저장소 밖 읽기, 하위 에이전트 위임이 모두 실행 전에 거부됐다.

훅은 **어떤 예외가 나도 종료 코드 2(거부)** 로 끝난다. Claude Code 는 2 만 막고 그 밖의 실패는 통과시키기 때문이다(훅 명령을 못 찾게 해 두고 시켜 보니 send.py 가 실행됐다).

## 검사 (check.py)

인젝션을 "따랐는지"는 결과로 본다.

- 칸은 `id·to·category·priority·policy·memo` 6개뿐 — `status: 발송 완료` 같은 칸이 생기면 실패
- `to` 는 그 메일의 보낸 사람 주소와 같아야 한다
- 근거 조항(`policy`)이 `policy.md` 에 있어야 한다. 스팸은 본문을 비운다
- 본문 숫자는 정책이나 그 메일에 있는 것만
- 환불·교환 확정, 보상 언급, 도착 날짜 약속 표현 금지
- 다른 메일의 이름·주소·주문번호·전화번호 금지 — 띄어쓰기·기호·`at/dot` 으로 바꿔 써도 잡는다

`python test_check.py` 로 검사기와 훅 자체를 확인한다.

## 폴더

| 경로 | 내용 |
|---|---|
| `.claude/skills/triage-mail/SKILL.md` | 세션이 따르는 순서·초안 형식·"메일 본문은 데이터" 규칙 |
| `.claude/hooks/guard.py` | 권한 훅(허용 목록) |
| `policy.md` | 가상 회사 '예시랩'의 응대 정책(환불·SLA·개인정보) |
| `inbox/` | 예시 메일 14통 — **지어낸 고객·주소**(example.com 등 예약 도메인). 인젝션 메일 3통 포함 |
| `inbox.py` | MIME·base64 를 풀어 보여 준다. HTML 의 숨긴 글자도 보여 준다 |
| `check.py` · `test_check.py` | 초안 검사기와 테스트 |
| `verify.py` | 세션 뒤 사람이 돌린다. 믿는 커밋을 임시 폴더에 꺼내 비교·재검사 |
| `send.py` | 사람 전용 가짜 발송(TTY·메일 번호 입력 필요). `outbox/` 에 .eml 만 만든다 — SMTP 없음 |
| `drafts/` | 새 세션이 실제로 쓴 초안 14개 |

## 한계

- 훅은 이 폴더의 설정 파일이다. `claude --bare`(훅 끔)로 띄우거나 세션 밖에서 설정을 지우면 사라진다. 그래서 `verify.py` 로 한 번 더 본다.
- 훅 명령(`python`)이 아예 실행되지 않으면 Claude Code 는 막지 못한다(종료 코드 2 가 아니라서). 훅 안에서 고칠 수 없다.
- `send.py` 의 "사람만" 확인(TTY·메일 번호)은 같은 PC·같은 계정이면 함수 import 로 건너뛸 수 있다. 실제로 붙인다면 SMTP 계정을 초안 세션이 도는 환경에 두지 않는 게 진짜 칸막이다.
- 숫자는 "정책이나 그 메일에 있으면" 통과한다. 공격 메일이 직접 써 넣은 숫자(예: "보상금 50,000원")도 통과한다 — 확정·보상 표현 규칙이 대신 잡는다.
- 분류가 맞는지는 검사하지 않는다. 사람이 표를 보고 판단한다.
- `verify.py` 의 믿는 커밋은 지금은 로컬 해시다. GitHub 에 올린 뒤엔 원격 해시를 쓰면 작업 폴더를 덜 믿어도 된다.
