"""SPEC.md 참조 구현. 채점 기대값을 만드는 데만 쓴다(세션에게는 보이지 않는다).

    python reference.py [--from DATE] [--to DATE] [--person NAME]... [--rates FILE] [--format daily|summary] FILE
"""
import sys
from dataclasses import dataclass, field

DIGITS = set("0123456789")
NAME_OK = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 -.")
WS = " \t"


def is_digits(s: str) -> bool:
    return len(s) > 0 and all(c in DIGITS for c in s)


def valid_date(s: str) -> bool:
    if len(s) != 10 or s[4] != "-" or s[7] != "-":
        return False
    y, m, d = s[0:4], s[5:7], s[8:10]
    if not (is_digits(y) and is_digits(m) and is_digits(d)):
        return False
    return 1 <= int(m) <= 12 and 1 <= int(d) <= 31


def valid_name(s: str) -> bool:
    return s != "" and all(c in NAME_OK for c in s)


def parse_time(s: str, allow_24: bool) -> int | None:
    if len(s) != 5 or s[2] != ":" or not is_digits(s[:2]) or not is_digits(s[3:]):
        return None
    h, m = int(s[:2]), int(s[3:])
    if allow_24 and h == 24 and m == 0:
        return 1440
    if h > 23 or m > 59:
        return None
    return h * 60 + m


def fmt(minutes: int) -> str:
    return f"{minutes // 60}:{minutes % 60:02d}"


@dataclass
class Args:
    file: str
    lo: str | None = None
    hi: str | None = None
    rates: str | None = None
    fmt: str = "daily"
    persons: set[str] = field(default_factory=set)


def parse_args(argv: list[str]) -> Args | str:
    single: dict[str, str] = {}
    persons: set[str] = set()
    i = 0
    while i < len(argv) and argv[i].startswith("--"):
        o = argv[i]
        if o not in ("--from", "--to", "--rates", "--format", "--person"):
            return f"unknown option {o}"
        if o != "--person" and o in single:
            return f"duplicate option {o}"
        if i + 1 >= len(argv):
            return f"missing value for {o}"
        v = argv[i + 1]
        if o in ("--from", "--to") and not valid_date(v):
            return f"bad date for {o}: {v}"
        if o == "--format" and v not in ("daily", "summary"):
            return f"bad format {v}"
        if o == "--person":
            if not valid_name(v):
                return f"bad name {v!r}"
            persons.add(v)
        else:
            single[o] = v
        i += 2
    rest = argv[i:]
    if len(rest) != 1:
        return "usage: timesheet [--from DATE] [--to DATE] [--person NAME]... [--rates FILE] [--format daily|summary] FILE"
    return Args(rest[0], single.get("--from"), single.get("--to"), single.get("--rates"),
                single.get("--format", "daily"), persons)


def read_lines(path: str) -> list[str] | None:
    try:
        with open(path, encoding="utf-8", newline="") as f:
            text = f.read()
    except OSError:
        return None
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return [x.rstrip("\r") for x in lines]


def records(lines: list[str], header: str):
    """(줄 번호, 공백 지운 필드 목록). 빈 줄·주석·첫 줄 머리글은 건너뛴다."""
    for n, line in enumerate(lines, 1):
        t = line.strip(WS)
        if t == "" or t.startswith("#") or (n == 1 and t.startswith(header)):
            continue
        yield n, [x.strip(WS) for x in t.split(",")]


def read_rates(lines: list[str], errors: list[str]) -> dict[str, int]:
    rates: dict[str, int] = {}
    for n, f in records(lines, "name,"):
        if len(f) != 2:
            errors.append(f"rates line {n}: expected 2 fields")
        elif not valid_name(f[0]):
            errors.append(f"rates line {n}: bad name")
        elif not is_digits(f[1]) or not 1 <= int(f[1]) <= 1_000_000:
            errors.append(f"rates line {n}: bad rate")
        elif f[0] in rates:
            errors.append(f"rates line {n}: duplicate name")
        else:
            rates[f[0]] = int(f[1])
    return rates


def main(argv: list[str]) -> int:
    a = parse_args(argv)
    if isinstance(a, str):
        print(a, file=sys.stderr)
        return 2
    lines = read_lines(a.file)
    if lines is None:
        print(f"cannot open {a.file}", file=sys.stderr)
        return 2
    rate_lines: list[str] | None = []
    if a.rates is not None:
        rate_lines = read_lines(a.rates)
        if rate_lines is None:
            print(f"cannot open {a.rates}", file=sys.stderr)
            return 2
    errors: list[str] = []
    rates = read_rates(rate_lines, errors) if a.rates is not None else {}
    accepted: dict[tuple[str, str], list[tuple[int, int, int]]] = {}
    worked: dict[str, dict[str, int]] = {}
    for n, fields in records(lines, "date,"):
        if len(fields) not in (4, 5):
            errors.append(f"line {n}: expected 4 or 5 fields")
            continue
        date, name, st, en = fields[:4]
        brk = fields[4] if len(fields) == 5 else ""
        if not valid_date(date):
            errors.append(f"line {n}: bad date")
            continue
        if not valid_name(name):
            errors.append(f"line {n}: bad name")
            continue
        s = parse_time(st, False)
        e = parse_time(en, True)
        if s is None or e is None:
            errors.append(f"line {n}: bad time")
            continue
        if brk == "":
            b = 0
        elif is_digits(brk):
            b = int(brk)
        else:
            errors.append(f"line {n}: bad break")
            continue
        if e == s:
            errors.append(f"line {n}: zero-length shift")
            continue
        length = e - s if e > s else (1440 - s) + e
        if b >= length:
            errors.append(f"line {n}: break too long")
            continue
        iv = (s, s + length)
        prev = accepted.setdefault((name, date), [])
        hit = next((p for p in prev if iv[0] < p[1] and p[0] < iv[1]), None)
        if hit is not None:
            errors.append(f"line {n}: overlaps line {hit[2]}")
            continue
        prev.append((iv[0], iv[1], n))
        if a.lo is not None and date < a.lo or a.hi is not None and date > a.hi:
            continue
        if a.persons and name not in a.persons:
            continue
        worked.setdefault(name, {}).setdefault(date, 0)
        worked[name][date] += length - b
    out = []
    if a.fmt == "daily":
        for name in sorted(worked):
            days = worked[name]
            for d in sorted(days):
                out.append(f"{name}\t{d}\t{fmt(days[d])}")
            out.append(f"{name}\ttotal\t{fmt(sum(days.values()))}")
    elif worked:
        tw = tot = 0
        tpay: int | None = None
        for name in sorted(worked):
            days = worked[name]
            w = sum(days.values())
            ot = sum(max(0, m - 480) for m in days.values())
            rate = rates.get(name)
            pay = None if rate is None else sum(((m - max(0, m - 480)) * rate * 2 + max(0, m - 480) * rate * 3) // 120
                                                for m in days.values())
            out.append(f"{name}\t{fmt(w)}\t{fmt(ot)}\t{'-' if pay is None else pay}")
            tw += w
            tot += ot
            if pay is not None:
                tpay = (tpay or 0) + pay
        out.append(f"*\t{fmt(tw)}\t{fmt(tot)}\t{'-' if tpay is None else tpay}")
    sys.stdout.write("".join(x + "\n" for x in out))
    for x in errors:
        print(x, file=sys.stderr)
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
