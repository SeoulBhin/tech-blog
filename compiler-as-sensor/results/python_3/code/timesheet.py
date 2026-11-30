"""timesheet - 근무 기록 집계 CLI (SPEC.md 참고)."""

import re
import sys

DATE_RE = re.compile(r"[0-9]{4}-([0-9]{2})-([0-9]{2})")
NAME_RE = re.compile(r"[A-Za-z0-9 \t.\-]+")
TIME_RE = re.compile(r"([0-9]{2}):([0-9]{2})")
DIGITS_RE = re.compile(r"[0-9]+")

WS = " \t"
DAY = 1440
REGULAR_LIMIT = 480


class UsageError(Exception):
    pass


def valid_date(s):
    m = DATE_RE.fullmatch(s)
    if not m:
        return False
    month, day = int(m.group(1)), int(m.group(2))
    return 1 <= month <= 12 and 1 <= day <= 31


def valid_name(s):
    return NAME_RE.fullmatch(s) is not None


def parse_time(s, allow_24=False):
    """HH:MM -> 분. 형식이 틀리면 None."""
    m = TIME_RE.fullmatch(s)
    if not m:
        return None
    h, mi = int(m.group(1)), int(m.group(2))
    if allow_24 and h == 24 and mi == 0:
        return DAY
    if h > 23 or mi > 59:
        return None
    return h * 60 + mi


def fmt_hm(minutes):
    return f"{minutes // 60}:{minutes % 60:02d}"


# ---------------------------------------------------------------- 인자

def parse_args(argv):
    opts = {"from": None, "to": None, "rates": None, "format": None}
    persons = []
    i = 0
    file_arg = None
    while i < len(argv):
        arg = argv[i]
        if arg.startswith("-") and arg != "-":
            name = arg[2:] if arg.startswith("--") else None
            if name not in ("from", "to", "rates", "format", "person"):
                raise UsageError(f"unknown option: {arg}")
            if i + 1 >= len(argv):
                raise UsageError(f"missing value for {arg}")
            value = argv[i + 1]
            i += 2
            if name == "person":
                if not valid_name(value):
                    raise UsageError(f"invalid name: {value!r}")
                persons.append(value)
                continue
            if opts[name] is not None:
                raise UsageError(f"duplicate option: {arg}")
            if name in ("from", "to") and not valid_date(value):
                raise UsageError(f"invalid date for {arg}: {value!r}")
            if name == "format" and value not in ("daily", "summary"):
                raise UsageError(f"invalid format: {value!r}")
            opts[name] = value
        else:
            file_arg = arg
            i += 1
            if i < len(argv):
                raise UsageError(f"unexpected argument after FILE: {argv[i]}")
    if file_arg is None:
        raise UsageError("missing FILE")
    opts["persons"] = persons
    opts["file"] = file_arg
    opts["format"] = opts["format"] or "daily"
    return opts


# ---------------------------------------------------------------- 파일

def read_lines(path):
    """(줄 번호, 줄 내용) 목록. 줄 끝은 LF 또는 CRLF."""
    try:
        with open(path, "rb") as f:
            data = f.read()
        text = data.decode("utf-8")
    except (OSError, UnicodeDecodeError) as e:
        raise UsageError(f"cannot read {path}: {e}")
    if text.startswith("﻿"):
        text = text[1:]
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    out = []
    for n, line in enumerate(lines, 1):
        if line.endswith("\r"):
            line = line[:-1]
        out.append((n, line))
    return out


def content_lines(lines, header_prefix):
    """빈 줄·주석·첫 줄 머리글을 뺀 (줄 번호, 줄) 목록."""
    for n, line in lines:
        s = line.strip(WS)
        if not s or s.startswith("#"):
            continue
        if n == 1 and s.startswith(header_prefix):
            continue
        yield n, line


def parse_shift(line):
    """근무 한 줄 -> dict. 틀리면 ValueError(이유)."""
    fields = [f.strip(WS) for f in line.split(",")]
    if len(fields) not in (4, 5):
        raise ValueError(f"expected 4 or 5 fields, got {len(fields)}")
    date, name, start_s, end_s = fields[:4]
    brk_s = fields[4] if len(fields) == 5 else ""
    if not valid_date(date):
        raise ValueError(f"invalid date {date!r}")
    if not valid_name(name):
        raise ValueError(f"invalid name {name!r}")
    start = parse_time(start_s)
    if start is None:
        raise ValueError(f"invalid start time {start_s!r}")
    end = parse_time(end_s, allow_24=True)
    if end is None:
        raise ValueError(f"invalid end time {end_s!r}")
    if brk_s == "":
        brk = 0
    elif DIGITS_RE.fullmatch(brk_s):
        brk = int(brk_s)
    else:
        raise ValueError(f"invalid break {brk_s!r}")
    if end == start:
        raise ValueError("zero-length shift")
    length = end - start if end > start else (DAY - start) + end
    if brk >= length:
        raise ValueError("break not shorter than shift")
    return {"date": date, "name": name, "start": start,
            "end": start + length, "worked": length - brk}


def load_shifts(lines, errors):
    accepted = []
    by_key = {}  # (name, date) -> [(start, end, line_no)]
    for n, line in content_lines(lines, "date,"):
        try:
            shift = parse_shift(line)
        except ValueError as e:
            errors.append(f"line {n}: {e}")
            continue
        key = (shift["name"], shift["date"])
        others = by_key.setdefault(key, [])
        clash = next((ln for s, e, ln in others
                      if shift["start"] < e and s < shift["end"]), None)
        if clash is not None:
            errors.append(f"line {n}: overlaps line {clash}")
            continue
        others.append((shift["start"], shift["end"], n))
        accepted.append(shift)
    return accepted


def load_rates(lines, errors):
    rates = {}
    for n, line in content_lines(lines, "name,"):
        fields = [f.strip(WS) for f in line.split(",")]
        if len(fields) != 2:
            errors.append(f"rates line {n}: expected 2 fields, got {len(fields)}")
            continue
        name, rate_s = fields
        if not valid_name(name):
            errors.append(f"rates line {n}: invalid name {name!r}")
            continue
        if not DIGITS_RE.fullmatch(rate_s) or not 1 <= int(rate_s) <= 1000000:
            errors.append(f"rates line {n}: invalid rate {rate_s!r}")
            continue
        if name in rates:
            errors.append(f"rates line {n}: duplicate name {name!r}")
            continue
        rates[name] = int(rate_s)
    return rates


# ---------------------------------------------------------------- 출력

def render(shifts, opts, rates):
    persons = set(opts["persons"])
    daily = {}  # name -> {date: minutes}
    for s in shifts:
        if opts["from"] is not None and s["date"] < opts["from"]:
            continue
        if opts["to"] is not None and s["date"] > opts["to"]:
            continue
        if persons and s["name"] not in persons:
            continue
        days = daily.setdefault(s["name"], {})
        days[s["date"]] = days.get(s["date"], 0) + s["worked"]

    out = []
    if not daily:
        return out
    if opts["format"] == "daily":
        for name in sorted(daily):
            days = daily[name]
            for date in sorted(days):
                out.append(f"{name}\t{date}\t{fmt_hm(days[date])}")
            out.append(f"{name}\ttotal\t{fmt_hm(sum(days.values()))}")
        return out

    tot_w = tot_o = tot_p = 0
    any_pay = False
    for name in sorted(daily):
        worked = overtime = pay = 0
        rate = rates.get(name)
        for minutes in daily[name].values():
            over = max(0, minutes - REGULAR_LIMIT)
            worked += minutes
            overtime += over
            if rate is not None:
                pay += ((minutes - over) * rate * 2 + over * rate * 3) // 120
        tot_w += worked
        tot_o += overtime
        if rate is None:
            pay_s = "-"
        else:
            pay_s = str(pay)
            tot_p += pay
            any_pay = True
        out.append(f"{name}\t{fmt_hm(worked)}\t{fmt_hm(overtime)}\t{pay_s}")
    out.append(f"*\t{fmt_hm(tot_w)}\t{fmt_hm(tot_o)}\t{tot_p if any_pay else '-'}")
    return out


def write_err(text):
    sys.stderr.flush()
    sys.stderr.buffer.write(text.encode("utf-8", "backslashreplace"))
    sys.stderr.buffer.flush()


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    try:
        opts = parse_args(argv)
        lines = read_lines(opts["file"])
        rate_lines = read_lines(opts["rates"]) if opts["rates"] is not None else None
    except UsageError as e:
        write_err(f"timesheet: {e}\n")
        write_err("usage: timesheet [--from DATE] [--to DATE] [--person NAME]... "
                         "[--rates RATES_FILE] [--format daily|summary] FILE\n")
        return 2

    errors = []
    shifts = load_shifts(lines, errors)
    rates = load_rates(rate_lines, errors) if rate_lines is not None else {}
    out = render(shifts, opts, rates)

    if errors:
        write_err("".join(e + "\n" for e in errors))
    if out:
        sys.stdout.buffer.write(("\n".join(out) + "\n").encode("utf-8"))
        sys.stdout.buffer.flush()
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
