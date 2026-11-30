"""코드 노드 자체 확인. python test_graph.py → ok"""
from pathlib import Path

from graph import candidates, impact, kst, parse, verify

ev, unparsed = parse(Path(__file__).parent / "samples/logs")
assert not unparsed
imp = impact(ev)

# 시간대: order-api(KST, 표기 없음) 줄과 같은 요청의 gateway(UTC) 줄이 몇 ms 차이로 맞아야 한다
oa = next(e for e in ev if e["svc"] == "order-api" and "payment call failed" in e["msg"])
req = oa["msg"].split("req=")[1].split()[0]
gw = next(e for e in ev if e["svc"] == "gateway" and f"req={req}" in e["raw"])
assert abs((gw["t"] - oa["t"]).total_seconds()) < 1, (gw["t"], oa["t"])

# 영향: 경로·상태로 거르고, 구간 밖 504 는 빼고, 재시도는 한 건씩
assert imp["outside"] == 1 and imp["failed"] > imp["unique_idem"] > 0

# 후보: 요청 id 가 달라도 같은 메시지는 한 묶음
assert len(candidates(ev, imp)) < 30

# 검증: 맞는 보고서는 통과, 지어낸 줄·틀린 숫자·UTC 를 KST 로 적은 시각은 걸린다
line = imp["first"]["raw"]
ok = f"""## 영향
- 실패 응답 수: {imp['failed']}건
- 영향받은 주문 시도: {imp['unique_idem']}건
- 장애 구간: 2026-11-05 {kst(imp['start'])} ~ {kst(imp['end'])} (KST)

## 타임라인
| 시각(KST) | 서비스 | 일어난 일 | 근거 로그 |
|---|---|---|---|
| {kst(imp['start'])} | gateway | 첫 503 | `{line}` |
"""
assert verify(ok, ev, imp) == [], verify(ok, ev, imp)
bad = ok.replace(f"{imp['failed']}건", "999건").replace(f"| {kst(imp['start'])} |", f"| {imp['start'].strftime('%H:%M:%S')} |")
bad += "\n## 근거 로그\n```\n2026-11-05T14:10:00.000Z gw POST /api/orders 503 1ms req=rfake idem=x\n```\n"
errs = verify(bad, ev, imp)
assert any("실패 응답 수" in e for e in errs) and any("로그에 없는 인용" in e for e in errs) \
    and any("타임라인 시각" in e for e in errs), errs
assert any("내부 후보 id" in e for e in verify(ok + "\nC3 은 원인이 아니다\n", ev, imp))
assert "코드블록" in verify("```\n" + ok + "```\n", ev, imp)[0]
print("ok")
