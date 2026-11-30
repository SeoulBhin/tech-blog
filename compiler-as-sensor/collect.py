"""채점(*.grade.json)·로그 분석(*.log.json)을 모아 results/ 에 표·최종 코드·도구 순서를 남긴다. 로컬 경로는 지운다.

    python collect.py <runs 폴더>

원본 stream-json 은 올리지 않는다(경로·세션 ID·thinking). 대신 도구 호출 순서(trace.txt)만 남긴다.
"""
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).parent
OUT = HERE / "results"
CONDS = ["rust", "python", "mypy"]
SRC = {"rust": ["Cargo.toml", "src", "tests"], "python": ["*.py"], "mypy": ["*.py"]}


def scrub(s: str) -> str:
    s = re.sub(r"[A-Za-z]:[\\/]+Users[\\/]+[^\\/\"'\s]+", "<home>", s)
    s = re.sub(r"/c/Users/[^/\"'\s]+", "<home>", s)
    s = re.sub(r"<home>[\\/]+AppData[\\/]+Local[\\/]+Temp[\\/]+claude[\\/]+[^\\/]+[\\/]+[^\\/]+[\\/]+scratchpad", "<scratch>", s)
    s = re.sub(r"<home>(?:\\\\|\\|/)+AppData[^\s'\"]*", "<tmp>", s)  # 남은 임시 폴더·세션 해시 경로
    return s


def trace(log: Path) -> str:
    lines, res = [], {}
    events = [json.loads(l) for l in log.read_text(encoding="utf-8").splitlines() if l.startswith("{")]
    for e in events:
        for c in (e.get("message") or {}).get("content") or []:
            if isinstance(c, dict) and c.get("type") == "tool_result":
                b = c.get("content")
                res[c["tool_use_id"]] = b if isinstance(b, str) else " ".join(
                    x.get("text", "") for x in b or [] if isinstance(x, dict))
    i = 0
    for e in events:
        for c in (e.get("message") or {}).get("content") or []:
            if isinstance(c, dict) and c.get("type") == "tool_use":
                i += 1
                inp = c.get("input") or {}
                arg = inp.get("command") or inp.get("file_path") or inp.get("skill") or inp.get("pattern") or ""
                arg = re.sub(r"cd \"?[^\"&;]+\"? *(&&|;) *", "", arg)
                first = arg.splitlines()[0][:140] if arg else ""
                r = res.get(c["id"], "")
                tail = " / ".join(x for x in r.strip().splitlines()[-2:])[:160]
                lines.append(f"{i:>3} {c['name']:<6} {first}\n      → {tail}")
    return scrub("\n".join(lines))


def copy_src(cond: str, src: Path, dst: Path):
    for pat in SRC[cond]:
        for p in src.glob(pat):
            t = dst / "code" / p.relative_to(src)
            if p.is_dir():
                for f in p.rglob("*"):
                    if f.is_file():
                        tf = dst / "code" / f.relative_to(src)
                        tf.parent.mkdir(parents=True, exist_ok=True)
                        tf.write_text(scrub(f.read_text(encoding="utf-8", errors="replace")), encoding="utf-8")
            else:
                t.parent.mkdir(parents=True, exist_ok=True)
                t.write_text(scrub(p.read_text(encoding="utf-8", errors="replace")), encoding="utf-8")


def main(runs):
    sys.stdout.reconfigure(encoding="utf-8")
    runs = Path(runs).resolve()
    OUT.mkdir(exist_ok=True)
    rows = []
    for cond in CONDS:
        for n in range(1, 6):
            name = f"{cond}_{n}"
            g, l = runs / f"{name}.grade.json", runs / f"{name}.log.json"
            if not (g.exists() and l.exists()):
                continue
            gd, ld = json.loads(g.read_text(encoding="utf-8")), json.loads(l.read_text(encoding="utf-8"))
            wall = json.loads((runs / f"{name}.wall.json").read_text(encoding="utf-8"))["wall_s"]
            post = json.loads((runs / f"{name}.post.json").read_text(encoding="utf-8")) if (runs / f"{name}.post.json").exists() else {}
            dst = OUT / name
            if dst.exists():
                shutil.rmtree(dst)
            dst.mkdir(parents=True)
            copy_src(cond, runs / name, dst)
            (dst / "trace.txt").write_text(trace(runs / f"{name}.jsonl"), encoding="utf-8")
            gd.pop("build_log", None)
            (dst / "grade.json").write_text(scrub(json.dumps(gd, ensure_ascii=False, indent=1)), encoding="utf-8")
            ld.pop("final_text", None)
            (dst / "log.json").write_text(scrub(json.dumps(ld, ensure_ascii=False, indent=1)), encoding="utf-8")
            if (runs / f"{name}.errors.txt").exists():
                (dst / "errors.txt").write_text(scrub((runs / f"{name}.errors.txt").read_text(encoding="utf-8")), encoding="utf-8")
            fails = [k for k, v in gd["cases"].items() if not v["ok"]]
            e = ld["errors"]
            rows.append(dict(run=name, passed=f"{gd['passed']}/{gd['total']}", failed=" ".join(f.split("_")[0] for f in fails) or "-",
                             duration_s=ld["duration_s"], wall_s=wall, turns=ld["turns"], cost_usd=ld["cost_usd"],
                             checker_runs=ld["checker_runs"],
                             compile_err=e.get("compile", {}).get("errors_total", 0),
                             clippy_warn=e.get("clippy", {}).get("errors_total", 0),
                             mypy_err=e.get("mypy", {}).get("errors_total", 0),
                             test_fail=e.get("test", {}).get("errors_total", 0),
                             runtime_err=e.get("runtime", {}).get("errors_total", 0),
                             fixes=sum(ld["fix_cycles"].values()),
                             post_mypy=post.get("mypy_strict", "-"), post_clippy=post.get("clippy", "-"),
                             loc=post.get("loc", "-"), test_loc=post.get("test_loc", "-")))
    cols = list(rows[0]) if rows else []
    md = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    md += ["| " + " | ".join(str(r[c]) for c in cols) + " |" for r in rows]
    (OUT / "results.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    (OUT / "results.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    print("\n".join(md))


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    main(sys.argv[1])
