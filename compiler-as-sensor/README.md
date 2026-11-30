# compiler-as-sensor

컴파일러·타입 검사기가 AI 코딩 에이전트의 센서(되먹임)로 얼마나 일하는지 잰 실험.
같은 명세(`task/SPEC.md`)와 같은 요청 한 줄을 세 조건의 새 `claude -p` 세션에 5번씩 주고, 세션이 못 보는 숨긴 시험 60개로 채점했다.

| 조건 | 언어 | 쓸 수 있는 검사 |
|---|---|---|
| rust | Rust(표준 라이브러리만) | cargo build / run / test / clippy |
| python | Python 3.13(표준 라이브러리만) | python, unittest |
| mypy | Python 3.13(표준 라이브러리만) | python, unittest, mypy --strict |

조건끼리 다른 건 실행 폴더에 넣는 `CLAUDE.md` 한 파일(`task/CLAUDE.<조건>.md`)뿐이다.

## 결과 (claude-opus-5-5, effort medium, 2026-11-19)

| | rust | python | mypy |
|---|---|---|---|
| 숨긴 시험 | 5회 모두 60/60 | 5회 모두 60/60 | 5회 모두 60/60 |
| 컴파일·타입 오류가 난 회차 | 0/5 | 해당 없음 | 0/5 |
| clippy 경고가 난 회차 | 3/5(전부 스타일) | 해당 없음 | 해당 없음 |
| 자기 시험이 실패한 회차 | 5/5 | 4/5 | 2/5 |
| 그 실패로 구현을 고친 횟수 | 0 | 0 | 0 |
| 시간 중앙값(초) | 114.7 | 104.5 | 107.4 |
| 비용 중앙값($, 정가 추정) | 0.528 | 0.503 | 0.528 |
| 코드 줄 수 중앙값 | 514 | 241 | 276 |

자기 시험 실패는 12번 모두 시험 쪽 기대값이 틀린 것이었다. 채점기가 불합격을 내는지는 따로 확인했다: 과제 v1 파일럿 코드는 41/60, 참조 구현의 초과근무 기준만 480→479분으로 바꾼 사본은 50/60. 회차별 원값은 `results/results.md`, 손 분류는 `results/classification.md`.

## 파일

- `task/` — 세션에 주는 것: `SPEC.md`, 조건별 `CLAUDE.<조건>.md`
- `grader/` — 숨긴 시험(`cases.py` 60개), 참조 구현(`reference.py`), 기대값(`expected.json`), 채점기(`grade.py`)
- `run.py` — 회차 하나 실행(새 폴더 + `claude -p`), `run_all.sh` — 5배치 × 세 조건
- `analyze.py` — stream-json 도구 로그에서 검사기 실행·오류·고친 횟수·시간·턴·비용
- `post.py` — 최종 코드 사후 검사(mypy --strict / --check-untyped-defs, clippy, 줄 수)
- `collect.py` — `results/` 로 모으기(로컬 경로 지움, 원본 로그는 안 올림)
- `tests/` — 분석기 시험. `fixtures/` 는 일부러 깨뜨린 코드로 만든 실제 rustc·clippy·mypy·unittest 출력

## 돌려 보기

```bash
python -m venv ../runs/_mypy && ../runs/_mypy/Scripts/python -m pip install mypy   # mypy 조건용
python grader/grade.py --self-test        # 참조 구현이 60/60 인지
python run.py rust 1 ../runs              # runs 는 상위에 CLAUDE.md 가 없는 곳에
python grader/grade.py ../runs/rust_1
python analyze.py ../runs/rust_1.jsonl
```

## 한계

- 과제 하나, 모델 하나, 조건마다 5회.
- 첫 과제(v1, 시험 36개)에서 파일럿이 세 조건 모두 만점이라 과제를 한 번 키웠다(v2). 키운 과제도 만점이었고 정해 둔 규칙대로 더 고치지 않았다. 두 버전 모두 git 기록에 있다.
- 사용자 전역 `~/.claude/CLAUDE.md` 는 `--setting-sources project` 로도 빠지지 않아 세 조건 모두에 실렸다(Windows 인코딩 팁 포함).
- Rust vs Python 은 언어와 검사기가 같이 바뀐다. 검사기만 바뀌는 비교는 python vs mypy 뿐이다.
- 시험 56번(시급 1,000,000 × 하루 2,159분)은 32비트 정수면 넘치는 경계값이라 Python 은 원리상 못 틀린다.
