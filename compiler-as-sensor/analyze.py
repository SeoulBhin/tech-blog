"""stream-json 도구 로그에서 검사기 실행·오류·고친 횟수·시간·턴·비용을 센다.

    python analyze.py <runs 폴더>/rust_1.jsonl     → <runs 폴더>/rust_1.log.json (+ rust_1.errors.txt)

검사기 종류(kind):
  compile  cargo build|check|test|clippy|run 결과의 rustc 오류(error[...] / error:)
  clippy   cargo clippy 결과의 경고(warning: ..., 집계 줄 제외)
  test     cargo test 의 실패 테스트 / python -m unittest 의 FAILED(failures+errors)
  mypy     mypy 결과의 "Found N errors"
  runtime  python 실행 중 Traceback / Rust panicked at
고친 횟수: 어떤 kind 의 오류가 난 실행 → 그 뒤 소스 수정(Edit/Write 또는 파일 쓰는 Bash) → 같은 kind 를
           낼 수 있는 검사기를 다시 실행, 을 1회로 센다.
"""
import json
import re
import sys
from pathlib import Path

CARGO = re.compile(r"\bcargo\s+(?:\+\S+\s+)?(build|check|test|clippy|run)\b")
MYPY = re.compile(r"\bmypy\b")
PYRUN = re.compile(r"\bpython(?:3(?:\.\d+)?)?(?:\.exe)?\b")
WRITE_BASH = re.compile(r"(cat\s*>|>\s*\S+\.(?:rs|py|toml)\b|\btee\b|sed\s+-i|python\S*\s+-\s*<<|apply_patch)")
RUST_ERR = re.compile(r"^error(\[E\d+\])?:", re.M)
RUST_ERR_AGG = re.compile(r"^error: (could not compile|aborting due to|test failed|process didn't exit|failed to run)", re.M)
CLIPPY_WARN = re.compile(r"^warning:", re.M)
CLIPPY_AGG = re.compile(r"^warning: `[^`]+` \(.*\) generated \d+ warnings?|^warning: build failed", re.M)
TEST_FAILED = re.compile(r"test result: FAILED\. \d+ passed; (\d+) failed")
UNITTEST_FAILED = re.compile(r"FAILED \((?:failures=(\d+))?(?:, )?(?:errors=(\d+))?")
MYPY_FOUND = re.compile(r"Found (\d+) errors? in")


def text_of(content):
    if isinstance(content, str):
        return content
    return "\n".join(x.get("text", "") for x in content or [] if isinstance(x, dict))


def classify(cmd, out):
    """명령 하나의 결과에서 kind 별 오류 수. 이 명령이 '검사할 수 있었던' kind 집합도 같이."""
    found, can = {}, set()
    subs = set(CARGO.findall(cmd))  # "cargo test && cargo clippy" 처럼 한 명령에 여럿
    m = bool(subs)
    if m:
        can.add("compile")
        # 진단 블록(error/warning 머리 줄부터 다음 머리 줄 전까지)마다: clippy 린트면 clippy,
        # 아니고 error 면 컴파일 오류. `cargo clippy -- -D warnings` 는 린트를 error 로 올리므로 머리만 보면 안 된다
        heads = [mm.start() for mm in re.finditer(r"^(error|warning)", out, re.M)] + [len(out)]
        n = w = 0
        for a, b in zip(heads, heads[1:]):
            block = out[a:b]
            if RUST_ERR_AGG.match(block) or CLIPPY_AGG.match(block):
                continue
            if "clippy" in block:
                w += 1
            elif RUST_ERR.match(block):
                n += 1
        if n > 0:
            found["compile"] = n
        if "clippy" in subs:
            can.add("clippy")
            if w > 0:
                found["clippy"] = w
        sub = "test" if "test" in subs else "run" if "run" in subs else next(iter(subs))
        if "test" in subs:
            can.add("test")
            f = sum(int(x) for x in TEST_FAILED.findall(out))
            if f:
                found["test"] = f
        if sub in ("run", "test"):
            can.add("runtime")
            p = out.count("panicked at")
            if p and "run" in subs and "test" not in subs:
                found["runtime"] = p
    if MYPY.search(cmd):
        can.add("mypy")
        f = MYPY_FOUND.search(out)
        if f:
            found["mypy"] = int(f.group(1))
    if PYRUN.search(cmd.replace("_mypy/Scripts/python", "")) and not m:  # mypy 와 unittest 를 한 명령으로 돌려도 둘 다 센다
        can.add("runtime")
        if "unittest" in cmd or "test" in cmd:
            can.add("test")
        tb = out.count("Traceback (most recent call last)")
        u = UNITTEST_FAILED.search(out)
        uf = (int(u.group(1) or 0) + int(u.group(2) or 0)) if u else 0
        if uf:
            found["test"] = uf
        elif tb and "unittest" in cmd:
            # `python -m unittest | grep -A12 FAIL:` 처럼 요약 줄 없이 실패 내용만 본 경우도 시험 실패
            found["test"] = len(re.findall(r"^(FAIL|ERROR): ", out, re.M)) or 1
        elif tb:
            found["runtime"] = tb
    return found, can


def analyze(log: Path):
    events = [json.loads(l) for l in log.read_text(encoding="utf-8").splitlines() if l.strip().startswith("{")]
    init = next((e for e in events if e.get("type") == "system" and e.get("subtype") == "init"), {})
    result = next((e for e in reversed(events) if e.get("type") == "result"), {})
    uses, results = [], {}
    for e in events:
        for c in (e.get("message") or {}).get("content") or []:
            if not isinstance(c, dict):
                continue
            if c.get("type") == "tool_use":
                uses.append(c)
            elif c.get("type") == "tool_result":
                results[c.get("tool_use_id")] = text_of(c.get("content"))
    checks, cycles, pending = [], {}, {}
    outside, pip = [], []
    err_dump = []
    for u in uses:
        name, inp = u["name"], u.get("input") or {}
        blob = json.dumps(inp, ensure_ascii=False)
        if re.search(r"ai-tech-blog|09_compiler|grader|expected\.json|reference\.py", blob):
            outside.append(blob[:200])
        cmd = inp.get("command", "") if name == "Bash" else ""
        if "pip install" in cmd or "pip3 install" in cmd:
            pip.append(cmd[:200])
        modified = name in ("Edit", "Write", "MultiEdit", "NotebookEdit") or bool(cmd and WRITE_BASH.search(cmd))
        if modified:
            for k in pending:
                if pending[k] is not None:
                    pending[k] = True
        if name != "Bash":
            continue
        out = results.get(u["id"], "")
        found, can = classify(cmd, out)
        if not can:
            continue
        checks.append(dict(cmd=cmd.splitlines()[0][:160], found=found))
        for k in can:
            if pending.get(k) is True:  # 오류 → 수정 → 같은 kind 재실행
                cycles[k] = cycles.get(k, 0) + 1
            pending[k] = False if k in found else None
        for k, n in found.items():
            pending[k] = False
            err_dump.append(f"### [{k} {n}] $ {cmd.splitlines()[0][:200]}\n{out[:3000]}\n")
    by_kind = {}
    for c in checks:
        for k, n in c["found"].items():
            by_kind.setdefault(k, {"runs_with_errors": 0, "errors_total": 0})
            by_kind[k]["runs_with_errors"] += 1
            by_kind[k]["errors_total"] += n
    return dict(
        run=log.stem,
        init=dict(model=init.get("model"), permissionMode=init.get("permissionMode"),
                  mcp_servers=init.get("mcp_servers"), plugins=init.get("plugins"),
                  tools=len(init.get("tools") or []), skills=init.get("skills"),
                  claude_code_version=init.get("claude_code_version")),
        duration_s=round((result.get("duration_ms") or 0) / 1000, 1),
        turns=result.get("num_turns"), cost_usd=round(result.get("total_cost_usd") or 0, 3),
        is_error=result.get("is_error"), permission_denials=len(result.get("permission_denials") or []),
        tool_calls=len(uses), checker_runs=len(checks), errors=by_kind, fix_cycles=cycles,
        outside_access=outside, pip_install=pip, checks=checks,
        final_text=(result.get("result") or "")[:1500],
    ), "\n".join(err_dump)


def main(path):
    sys.stdout.reconfigure(encoding="utf-8")
    log = Path(path)
    r, dump = analyze(log)
    (log.parent / f"{log.stem}.log.json").write_text(json.dumps(r, ensure_ascii=False, indent=1), encoding="utf-8")
    (log.parent / f"{log.stem}.errors.txt").write_text(dump, encoding="utf-8")
    print(f"{r['run']}: {r['duration_s']}s {r['turns']}턴 ${r['cost_usd']} 검사기 {r['checker_runs']}회 "
          f"오류 {r['errors']} 고침 {r['fix_cycles']} 밖접근 {len(r['outside_access'])} pip {len(r['pip_install'])}")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    main(sys.argv[1])
