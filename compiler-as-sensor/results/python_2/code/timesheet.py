"""timesheet — 근무 기록 집계 CLI (SPEC.md 참고)."""

import re
import sys

WS = " \t"
DATE_RE = re.compile(r"[0-9]{4}-([0-9]{2})-([0-9]{2})")
NAME_RE = re.compile(r"[A-Za-z0-9 .\-]+")
TIME_RE = re.compile(r"([0-9]{2}):([0-9]{2})")
DIGITS_RE = re.compile(r"[0-9]+")

OVERTIME_THRESHOLD = 480


class UsageError(Exception):
    pass


def valid_date(s):
    m = DATE_RE.fullmatch(s)
    return bool(m) and 1 <= int(m.group(1)) <= 12 and 1 <= int(m.group(2)) <= 31


def valid_name(s):
    return NAME_RE.fullmatch(s) is not None


def parse_time(s, allow_24=False):
    """HH:MM -> 분. 형식이 틀리면 None."""
    m = TIME_RE.fullmatch(s)
    if not m:
        return None
    h, mi = int(m.group(1)), int(m.group(2))
    if allow_24 and h == 24 and mi == 0:
        return 1440
    if h > 23 or mi > 59:
        return None
    return h * 60 + mi


def fmt_hm(minutes):
    return f"{minutes // 60}:{minutes % 60:02d}"


# ---------------------------------------------------------------- 인자

def parse_args(argv):
    opts = {"from": None, "to": None, "rates": None, "format": None}
    persons = []
    file = None
    i = 0
    while i < len(argv):
        arg = argv[i]
        if file is not None:
            raise UsageError(f"unexpected argument after FILE: {arg}")
        if arg.startswith("-") and arg != "-":
            key = arg[2:] if arg.startswith("--") else None
            if key not in ("from", "to", "rates", "format", "person"):
                raise UsageError(f"unknown option: {arg}")
            if i + 1 >= len(argv):
                raise UsageError(f"missing value for {arg}")
            value = argv[i + 1]
            i += 2
            if key == "person":
                if not valid_name(value):
                    raise UsageError(f"invalid name for --person: {value!r}")
                persons.append(value)
                continue
            if opts[key] is not None:
                raise UsageError(f"option given twice: {arg}")
            if key in ("from", "to") and not valid_date(value):
                raise UsageError(f"invalid date for {arg}: {value!r}")
            if key == "format" and value not in ("daily", "summary"):
                raise UsageError(f"invalid format: {value!r}")
            opts[key] = value
            continue
        file = arg
        i += 1
    if file is None:
        raise UsageError("missing FILE")
    opts["format"] = opts["format"] or "daily"
    opts["persons"] = persons
    opts["file"] = file
    return opts


def read_lines(path):
    """파일을 UTF-8 로 읽어 (줄 번호, 앞뒤 공백 지운 줄) 목록을 돌려준다."""
    try:
        with open(path, "rb") as f:
            data = f.read()
        text = data.decode("utf-8")
    except (OSError, UnicodeDecodeError) as e:
        raise UsageError(f"cannot read {path}: {e}")
    if text.startswith("﻿"):
        text = text[1:]
    lines = text.split("\n")
    result = []
    for n, line in enumerate(lines, 1):
        if line.endswith("\r"):
            line = line[:-1]
        result.append((n, line.strip(WS)))
    return result


def content_lines(lines, header_prefix):
    for n, line in lines:
        if not line or line.startswith("#"):
            continue
        if n == 1 and line.startswith(header_prefix):
            continue
        yield n, line


# ---------------------------------------------------------------- 근무 기록

def parse_shift(line):
    """한 줄을 검증해 (date, name, start, length, worked) 또는 오류 이유(str)."""
    fields = [f.strip(WS) for f in line.split(",")]
    if len(fields) not in (4, 5):
        return f"expected 4 or 5 fields, got {len(fields)}"
    date, name, start_s, end_s = fields[:4]
    brk_s = fields[4] if len(fields) == 5 else ""
    if not valid_date(date):
        return f"invalid date: {date!r}"
    if not valid_name(name):
        return f"invalid name: {name!r}"
    start = parse_time(start_s)
    if start is None:
        return f"invalid start time: {start_s!r}"
    end = parse_time(end_s, allow_24=True)
    if end is None:
        return f"invalid end time: {end_s!r}"
    if brk_s == "":
        brk = 0
    elif DIGITS_RE.fullmatch(brk_s):
        brk = int(brk_s)
    else:
        return f"invalid break: {brk_s!r}"
    if end == start:
        return "zero-length shift"
    length = end - start if end > start else (1440 - start) + end
    if brk >= length:
        return f"break ({brk} min) not shorter than shift ({length} min)"
    return date, name, start, length, length - brk


def load_shifts(lines, errors):
    accepted = []  # (date, name, worked)
    intervals = {}  # (name, date) -> [(start, end, line no)]
    for n, line in content_lines(lines, "date,"):
        r = parse_shift(line)
        if isinstance(r, str):
            errors.append(f"line {n}: {r}")
            continue
        date, name, start, length, worked = r
        end = start + length
        bucket = intervals.setdefault((name, date), [])
        clash = next((ln for s, e, ln in bucket if start < e and s < end), None)
        if clash is not None:
            errors.append(f"line {n}: overlaps line {clash}")
            continue
        bucket.append((start, end, n))
        accepted.append((date, name, worked))
    return accepted


# ---------------------------------------------------------------- 시급

def load_rates(lines, errors):
    rates = {}
    first_line = {}
    for n, line in content_lines(lines, "name,"):
        fields = [f.strip(WS) for f in line.split(",")]
        if len(fields) != 2:
            errors.append(f"rates line {n}: expected 2 fields, got {len(fields)}")
            continue
        name, rate_s = fields
        if not valid_name(name):
            errors.append(f"rates line {n}: invalid name: {name!r}")
            continue
        if not DIGITS_RE.fullmatch(rate_s) or not 1 <= int(rate_s) <= 1000000:
            errors.append(f"rates line {n}: invalid rate: {rate_s!r}")
            continue
        if name in rates:
            errors.append(f"rates line {n}: duplicate name {name!r} (line {first_line[name]})")
            continue
        rates[name] = int(rate_s)
        first_line[name] = n
    return rates


# ---------------------------------------------------------------- 출력

def render(shifts, opts, rates):
    persons = set(opts["persons"])
    daily = {}  # name -> {date: worked}
    for date, name, worked in shifts:
        if opts["from"] is not None and date < opts["from"]:
            continue
        if opts["to"] is not None and date > opts["to"]:
            continue
        if persons and name not in persons:
            continue
        days = daily.setdefault(name, {})
        days[date] = days.get(date, 0) + worked

    out = []
    if not daily:
        return out
    names = sorted(daily)
    if opts["format"] == "daily":
        for name in names:
            days = daily[name]
            for date in sorted(days):
                out.append(f"{name}\t{date}\t{fmt_hm(days[date])}")
            out.append(f"{name}\ttotal\t{fmt_hm(sum(days.values()))}")
        return out

    tot_w = tot_o = 0
    tot_pay = None
    for name in names:
        days = daily[name]
        rate = rates.get(name) if rates is not None else None
        worked = overtime = pay = 0
        for m in days.values():
            ot = max(0, m - OVERTIME_THRESHOLD)
            worked += m
            overtime += ot
            if rate is not None:
                pay += ((m - ot) * rate * 2 + ot * rate * 3) // 120
        tot_w += worked
        tot_o += overtime
        if rate is None:
            pay_s = "-"
        else:
            pay_s = str(pay)
            tot_pay = (tot_pay or 0) + pay
        out.append(f"{name}\t{fmt_hm(worked)}\t{fmt_hm(overtime)}\t{pay_s}")
    out.append(f"*\t{fmt_hm(tot_w)}\t{fmt_hm(tot_o)}\t{'-' if tot_pay is None else tot_pay}")
    return out


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    try:
        opts = parse_args(argv)
        lines = read_lines(opts["file"])
        rate_lines = read_lines(opts["rates"]) if opts["rates"] is not None else None
    except UsageError as e:
        sys.stderr.write(f"timesheet: {e}\n")
        sys.stderr.write(
            "usage: timesheet [--from DATE] [--to DATE] [--person NAME]... "
            "[--rates RATES_FILE] [--format daily|summary] FILE\n"
        )
        return 2

    errors = []
    shifts = load_shifts(lines, errors)
    rates = load_rates(rate_lines, errors) if rate_lines is not None else None

    for e in errors:
        sys.stderr.write(e + "\n")
    out = render(shifts, opts, rates)
    if out:
        sys.stdout.write("\n".join(out) + "\n")
    sys.stdout.flush()
    return 1 if errors else 0


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="backslashreplace", newline="\n")
    sys.exit(main())
