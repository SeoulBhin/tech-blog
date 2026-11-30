"""장애 로그 → 보고서 초안. 노드와 상태를 코드로 적어 둔 작은 그래프(프레임워크 없음).

    python graph.py run samples/logs        # out/<시각>/report.pending.md 까지. 승인 대기에서 멈춘다
    python graph.py approve out/<시각>      # 사람이 읽고 승인해야 report.md 가 된다

노드 순서: parse → impact → candidates → hypothesize(모델) → check_hypothesis
          → timeline → write(모델) → verify → (실패 시 write 1번 더) → approval(사람)
상태는 dict 하나(state)이고 노드가 끝날 때마다 out/<시각>/state.json 에 남긴다.
"""
import json
import re
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
KST = ZoneInfo("Asia/Seoul")
MODEL = "claude-opus-5-5"
FORMAT = (HERE / "request.md").read_text(encoding="utf-8").split("\n", 1)[1]  # 첫 줄(요청 문장) 빼고 형식만

GW = re.compile(r"^(\S+Z) \S+ (\S+) (\S+) (\d{3}) (\d+)ms req=(\S+) idem=(\S+)$")
NAIVE = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d),(\d{3}) (\w+)\s+\[[^\]]+\] (.*)$")
CHANGE = re.compile(r"deploy|config|rollback|restart|version|migrat|flag", re.I)


# ---------- 코드 노드 ----------

def parse(logs: Path):
    """세 형식을 읽어 모든 시각을 UTC 로 맞춘다. 시간대를 모르는 줄은 추측하지 않고 멈춘다."""
    events, unparsed = [], []
    for f in sorted(logs.glob("*.log")):
        lines = f.read_text(encoding="utf-8").splitlines()
        m = re.search(r"timezone=([\w/]+)", "\n".join(lines[:5]))
        file_tz = ZoneInfo(m.group(1)) if m else None
        for n, raw in enumerate(lines, 1):
            ev = {"svc": f.stem, "raw": raw, "n": n}
            if raw.startswith("{"):
                d = json.loads(raw)
                ev.update(t=datetime.fromisoformat(d["ts"]), level=d["level"].upper(), msg=d["msg"],
                          extra={k: v for k, v in d.items() if k not in ("ts", "level", "svc", "msg")})
            elif g := GW.match(raw):
                st = int(g[4])
                ev.update(t=datetime.fromisoformat(g[1].replace("Z", "+00:00")), level="ERROR" if st >= 500 else "INFO",
                          msg=f"{g[2]} {g[3]} {st}", extra={"method": g[2], "path": g[3], "status": st, "idem": g[7]})
            elif g := NAIVE.match(raw):
                if file_tz is None:
                    sys.exit(f"{f.name}: 시각에 시간대가 없고 파일 머리에 timezone= 도 없다 — 추측하지 않고 멈춘다")
                t = datetime.strptime(g[1], "%Y-%m-%d %H:%M:%S").replace(microsecond=int(g[2]) * 1000, tzinfo=file_tz)
                ev.update(t=t, level=g[3].upper(), msg=g[4], extra={})
            else:
                unparsed.append(f"{f.name}:{n}")
                continue
            ev["t"] = ev["t"].astimezone(timezone.utc)
            events.append(ev)
    events.sort(key=lambda e: e["t"])
    return events, unparsed


def impact(events, gap=timedelta(minutes=2)):
    """gateway 의 POST /api/orders 503·504 를 시간 간격으로 묶고 가장 큰 묶음을 장애 구간으로 본다."""
    fails = [e for e in events if e["svc"] == "gateway" and e["extra"].get("method") == "POST"
             and e["extra"].get("path") == "/api/orders" and e["extra"].get("status") in (503, 504)]
    if not fails:
        sys.exit("POST /api/orders 503·504 가 없다")
    groups, cur = [], [fails[0]]
    for e in fails[1:]:
        if e["t"] - cur[-1]["t"] > gap:
            groups.append(cur)
            cur = []
        cur.append(e)
    groups.append(cur)
    big = max(groups, key=len)
    return {"failed": len(big), "unique_idem": len({e["extra"]["idem"] for e in big}),
            "start": big[0]["t"], "end": big[-1]["t"], "first": big[0], "last": big[-1],
            "outside": len(fails) - len(big)}


def template(msg):
    return re.sub(r"\S*\d\S*", "#", msg)  # 숫자가 든 토큰(요청 id·시간·버전)은 모두 # 로


def candidates(events, imp, before=timedelta(minutes=15), after=timedelta(minutes=5)):
    """원인 후보를 좁힌다. 정답 단어로 거르지 않고 일반 규칙만: 변경 이벤트 전부 + 구간 앞뒤 WARN/ERROR 묶음."""
    lo, hi = imp["start"] - before, imp["end"] + after
    seen_before = {(e["svc"], template(e["msg"])) for e in events if e["t"] < lo}
    out = []
    for e in events:  # 변경 이벤트(배포·설정·롤백 …)는 로그 전체에서 하나씩
        if CHANGE.search(e["msg"]) or CHANGE.search(json.dumps(e["extra"])):
            out.append({"kind": "change", "first": e, "last": e, "count": 1})
    groups = {}
    for e in events:
        if lo <= e["t"] <= hi and e["level"] in ("WARN", "ERROR"):
            k = (e["svc"], template(e["msg"]))
            if k not in groups:
                groups[k] = {"kind": e["level"].lower(), "first": e, "last": e, "count": 0,
                             "new": k not in seen_before}
            groups[k]["last"] = e
            groups[k]["count"] += 1
    out += groups.values()
    out.sort(key=lambda c: c["first"]["t"])
    for i, c in enumerate(out, 1):
        c["id"] = f"C{i}"
    return out


def kst(t):
    return t.astimezone(KST).strftime("%H:%M:%S")


def brief(c):
    return {"id": c["id"], "svc": c["first"]["svc"], "kind": c["kind"], "count": c["count"],
            "first_kst": kst(c["first"]["t"]), "last_kst": kst(c["last"]["t"]),
            "new_in_window": c.get("new"), "line": c["first"]["raw"]}


def check_hypothesis(h, cands, imp):
    ids = {c["id"]: c for c in cands}
    errs = [f"없는 후보 id: {i}" for i in h.get("evidence", []) if i not in ids]
    ev = [ids[i] for i in h.get("evidence", []) if i in ids]
    if not ev:
        errs.append("근거 후보가 하나도 없다")
    elif min(c["first"]["t"] for c in ev) > imp["start"]:
        errs.append("근거가 전부 장애 시작보다 뒤다 — 원인은 결과보다 먼저 있어야 한다")
    return errs


def timeline(cands, h, imp):
    """타임라인 행은 코드가 고른다: 근거 후보의 첫 줄 + 구간 안 변경 이벤트 + 첫·마지막 실패."""
    lo, hi = imp["start"] - timedelta(minutes=15), imp["end"] + timedelta(minutes=5)
    pick = [c["first"] for c in cands if c["id"] in h["evidence"]]
    pick += [c["first"] for c in cands if c["kind"] == "change" and lo <= c["first"]["t"] <= hi]
    pick += [imp["first"], imp["last"]]
    uniq = {e["raw"]: e for e in pick}
    return [{"kst": kst(e["t"]), "svc": e["svc"], "line": e["raw"]} for e in sorted(uniq.values(), key=lambda e: e["t"])]


def verify(report, events, imp):
    """인용 줄이 로그에 실제로 있는지, 숫자·구간이 코드 계산과 같은지, 타임라인 시각이 그 줄의 시각인지."""
    raws = [e["raw"] for e in events]
    when = {e["raw"]: kst(e["t"]) for e in events}
    errs = []
    if report.lstrip().startswith("```"):
        return ["보고서 전체가 코드블록(```)으로 감싸여 있다 — 감싸지 말고 마크다운 그대로 낸다"]
    if ids := sorted(set(re.findall(r"\bC\d{1,3}\b", report))):
        errs.append(f"내부 후보 id 가 보고서에 남았다(읽는 사람은 모른다): {', '.join(ids)}")
    quotes = [q for q in re.findall(r"`([^`\n]+)`", report) if len(q) >= 25]
    for block in re.findall(r"```[^\n]*\n(.*?)```", report, re.S):
        quotes += [l.strip() for l in block.splitlines() if l.strip()]
    for q in quotes:
        if not any(q in r for r in raws):
            errs.append(f"로그에 없는 인용: {q[:90]}")
    for label, want in (("실패 응답 수", imp["failed"]), ("영향받은 주문 시도", imp["unique_idem"])):
        m = re.search(label + r"\s*:\s*([\d,]+)", report)
        if not m or int(m[1].replace(",", "")) != want:
            errs.append(f"{label}: 보고서 {m[1] if m else '없음'} != 코드 {want}")
    m = re.search(r"장애 구간\s*:\s*\S+\s+(\d\d:\d\d:\d\d)\s*~\s*(\d\d:\d\d:\d\d)", report)
    if not m or (m[1], m[2]) != (kst(imp["start"]), kst(imp["end"])):
        errs.append(f"장애 구간: 보고서 {m.groups() if m else '없음'} != 코드 {kst(imp['start'])} ~ {kst(imp['end'])}")
    sec = report.split("## 타임라인", 1)[-1].split("\n## ", 1)[0]
    prev = ""
    for row in re.findall(r"^\|\s*(\d\d:\d\d:\d\d)\s*\|.*`([^`]+)`\s*\|\s*$", sec, re.M):
        t, q = row
        if t < prev:
            errs.append(f"타임라인 순서가 거꾸로: {prev} 다음 {t}")
        prev = t
        real = when.get(q) or next((when[r] for r in raws if q in r), None)
        if real and real != t:
            errs.append(f"타임라인 시각 {t} != 그 줄의 KST 시각 {real}: {q[:60]}")
    return errs


# ---------- 모델 노드 ----------

def ask(prompt, run: Path, name):
    """claude -p 한 번. 도구 0개·MCP 0개·빈 폴더에서. 입력은 이 함수에 넘긴 글자뿐이다."""
    exe = shutil.which("claude") or sys.exit("claude CLI 를 못 찾았다")
    cmd = [exe, "-p", "--model", MODEL, "--strict-mcp-config", "--tools", "",
           "--output-format", "stream-json", "--verbose", "--no-session-persistence"]
    with tempfile.TemporaryDirectory() as cwd:
        p = subprocess.run(cmd, input=prompt, capture_output=True, text=True, encoding="utf-8", cwd=cwd, timeout=900)
    evs = [json.loads(l) for l in p.stdout.splitlines() if l.startswith("{")]
    # system(init) 이벤트엔 로컬 사용자 경로·플러그인 목록이 들어 있어 모델 답과 결과(시간·비용)만 남긴다
    # thinking 블록도 뺀다(세션에 실린 전역 설정 내용이 섞일 수 있다)
    keep = []
    for e in evs:
        if e.get("type") == "assistant":
            e["message"]["content"] = [c for c in e["message"].get("content", []) if c.get("type") != "thinking"]
            if not e["message"]["content"]:
                continue
        if e.get("type") in ("assistant", "result"):
            keep.append(json.dumps(e, ensure_ascii=False))
    (run / "calls").mkdir(exist_ok=True)
    (run / "calls" / f"{name}.jsonl").write_text("\n".join(keep) + "\n", encoding="utf-8")
    init = next((e for e in evs if e.get("subtype") == "init"), None)
    if not init or init.get("tools") or init.get("mcp_servers"):
        sys.exit(f"{name}: 모델 노드에 도구나 MCP 가 실렸다(또는 실행 실패) — 멈춘다")
    res = next(e for e in evs if e.get("type") == "result")
    return res.get("result", ""), {"cost_usd": res.get("total_cost_usd"), "turns": res.get("num_turns")}


def hypothesize(imp, cands, run, name, fix=None):
    facts = {"impact": {k: imp[k] for k in ("failed", "unique_idem", "outside")} |
             {"start_kst": kst(imp["start"]), "end_kst": kst(imp["end"])},
             "candidates": [brief(c) for c in cands]}
    prompt = f"""장애 원인을 추정하는 단계다. 아래는 코드가 로그 3개(gateway, order-api, payment-worker)에서 뽑은 사실이다.
시각은 전부 KST 로 맞춰 두었다. 후보(candidates)는 변경 이벤트 전부와, 장애 구간 앞 15분~뒤 5분의 WARN/ERROR 를 메시지 모양별로 묶은 것이다.

{json.dumps(facts, ensure_ascii=False, indent=1)}

JSON 하나로만 답한다(설명·코드펜스 없이):
{{"cause": "원인 한두 문장", "chain": "원인에서 503 까지 이어지는 순서 한 문장", "evidence": ["근거 후보 id", ...], "ruled_out": [{{"id": "후보 id", "why": "원인이 아닌 이유"}}]}}
후보에 없는 사실은 지어내지 않는다. 확신할 수 없으면 cause 에 그렇게 쓴다."""
    if fix:
        prompt += "\n\n앞 답이 검사에 걸렸다. 고쳐서 다시 답한다:\n- " + "\n- ".join(fix)
    text, meta = ask(prompt, run, name)
    m = re.search(r"\{.*\}", text, re.S)
    try:
        return json.loads(m[0]) if m else {}, meta
    except json.JSONDecodeError:
        return {}, meta


def resolve_ids(h, cands):
    """가설의 후보 id(C3 …)를 '서비스 + 메시지'로 바꾼다. id 는 그래프 안 표시라 보고서 쪽엔 넘기지 않는다."""
    lab = {c["id"]: f'{c["first"]["svc"]} "{template(c["first"]["msg"])}"' for c in cands}
    sub = lambda s: re.sub(r"\bC\d{1,3}\b", lambda m: lab.get(m[0], m[0]), str(s))
    return {"cause": sub(h.get("cause", "")), "chain": sub(h.get("chain", "")),
            "evidence": [lab.get(i, i) for i in h.get("evidence", [])],
            "ruled_out": [{"what": lab.get(r.get("id"), r.get("id")), "why": sub(r.get("why", ""))} for r in h.get("ruled_out", [])]}


def write(imp, h, rows, run, name, fix=None):
    facts = {"실패 응답 수": imp["failed"], "영향받은 주문 시도": imp["unique_idem"], "날짜(KST)": imp["start"].astimezone(KST).strftime("%Y-%m-%d"),
             "장애 구간(KST)": f"{kst(imp['start'])} ~ {kst(imp['end'])}", "구간 밖 같은 실패": imp["outside"],
             "원인 가설": h, "타임라인 행(시각·서비스·근거 로그 줄 — 코드가 고름)": rows}
    prompt = f"""장애 보고서 초안을 쓰는 단계다. 아래 사실만 쓴다. 숫자·시각·로그 줄은 주어진 그대로 옮기고 새로 만들지 않는다.
타임라인은 주어진 행을 같은 순서로 쓰고 '일어난 일' 칸만 네가 채운다. 근거 로그는 주어진 줄 중에서만 고른다.

{json.dumps(facts, ensure_ascii=False, indent=1)}

형식:
{FORMAT}
보고서 마크다운만 출력한다."""
    if fix:
        prompt += "\n\n앞 초안이 검증에 걸렸다. 이 부분만 고쳐서 전체를 다시 낸다:\n- " + "\n- ".join(fix)
    text, meta = ask(prompt, run, name)
    return text.strip() + "\n", meta


# ---------- 그래프 ----------

def run_graph(logs: Path):
    run = HERE / "out" / datetime.now().strftime("%Y%m%d-%H%M%S")
    run.mkdir(parents=True)
    state = {"logs": str(logs), "nodes": []}
    t_all = time.time()

    def done(node, kind, t0, **kw):
        state["nodes"].append({"node": node, "kind": kind, "sec": round(time.time() - t0, 2), **kw})
        (run / "state.json").write_text(json.dumps(state, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
        print(f"  [{kind:5}] {node:17} {state['nodes'][-1]['sec']:>6}s  {kw.get('note', '')}")

    t0 = time.time(); events, unparsed = parse(logs)
    done("parse", "code", t0, note=f"{len(events)}줄, 못 읽은 줄 {len(unparsed)}", unparsed=unparsed)
    t0 = time.time(); imp = impact(events)
    state["impact"] = {k: v for k, v in imp.items() if k not in ("first", "last")}
    done("impact", "code", t0, note=f"실패 {imp['failed']} / 고유 idem {imp['unique_idem']} / {kst(imp['start'])}~{kst(imp['end'])} KST")
    t0 = time.time(); cands = candidates(events, imp)
    state["candidates"] = [brief(c) for c in cands]
    done("candidates", "code", t0, note=f"후보 {len(cands)}개")

    t0 = time.time(); h, meta = hypothesize(imp, cands, run, "hypothesize")
    state["hypothesis"] = h
    done("hypothesize", "model", t0, **meta)
    t0 = time.time(); errs = check_hypothesis(h, cands, imp)
    done("check_hypothesis", "code", t0, errors=errs, note=f"걸린 것 {len(errs)}")
    if errs:
        t0 = time.time(); h, meta = hypothesize(imp, cands, run, "hypothesize_retry", fix=errs)
        state["hypothesis"] = h
        done("hypothesize_retry", "model", t0, **meta)
        errs = check_hypothesis(h, cands, imp)
        if errs:
            state["status"] = "가설 검사 실패"
            done("stop", "code", time.time(), errors=errs, note="가설이 두 번 다 걸려 멈춘다")
            return run

    t0 = time.time(); rows = timeline(cands, h, imp)
    done("timeline", "code", t0, note=f"{len(rows)}행")
    h = resolve_ids(h, cands)
    t0 = time.time(); report, meta = write(imp, h, rows, run, "write")
    done("write", "model", t0, **meta)
    t0 = time.time(); errs = verify(report, events, imp)
    done("verify", "code", t0, errors=errs, note=f"걸린 것 {len(errs)}")
    if errs:  # 한 번만 다시 쓴다. 그래도 걸리면 걸린 채로 사람에게 넘긴다
        t0 = time.time(); report, meta = write(imp, h, rows, run, "write_retry", fix=errs)
        done("write_retry", "model", t0, **meta)
        t0 = time.time(); errs = verify(report, events, imp)
        done("verify_retry", "code", t0, errors=errs, note=f"걸린 것 {len(errs)}")

    state["status"] = "승인 대기" if not errs else "검증 실패 — 승인 대기"
    head = "" if not errs else "> 검증에서 걸린 것(고치기 전엔 승인하지 말 것):\n" + "".join(f"> - {e}\n" for e in errs) + "\n"
    (run / "report.pending.md").write_text(head + report, encoding="utf-8")
    state["total_sec"] = round(time.time() - t_all, 2)
    state["total_cost_usd"] = round(sum(n.get("cost_usd") or 0 for n in state["nodes"]), 4)
    done("approval", "human", time.time(), note=f"{state['status']} → python graph.py approve {run.relative_to(HERE)}")
    return run


def approve(run: Path, anyway=False):
    state = json.loads((run / "state.json").read_text(encoding="utf-8"))
    if state.get("status") != "승인 대기" and not anyway:
        sys.exit(f"상태가 '{state.get('status')}' 다. 읽어 보고 그래도 승인하려면 --anyway")
    (run / "report.pending.md").rename(run / "report.md")
    state["status"] = "승인됨"
    state["approved_at"] = datetime.now().isoformat(timespec="seconds")
    (run / "state.json").write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"승인: {run / 'report.md'}")


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "run":
        run_graph(Path(sys.argv[2]))
    elif len(sys.argv) >= 3 and sys.argv[1] == "approve":
        approve(Path(sys.argv[2]), "--anyway" in sys.argv)
    else:
        sys.exit(__doc__)
