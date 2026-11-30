"""timesheet — 근무 기록 집계 CLI (SPEC.md 참고)."""

import re
import sys

WS = " \t"
DATE_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
NAME_RE = re.compile(r"[A-Za-z0-9 .\-]+")
TIME_RE = re.compile(r"[0-9]{2}:[0-9]{2}")
DIGITS_RE = re.compile(r"[0-9]+")
OVERTIME_THRESHOLD = 480


class UsageError(Exception):
    pass


class LineError(Exception):
    pass


def valid_date(s):
    if not DATE_RE.fullmatch(s):
        return False
    month, day = int(s[5:7]), int(s[8:10])
    return 1 <= month <= 12 and 1 <= day <= 31


def valid_name(s):
    return NAME_RE.fullmatch(s) is not None


def parse_time(s, allow_24):
    """HH:MM -> minutes, or None if invalid."""
    if not TIME_RE.fullmatch(s):
        return None
    if allow_24 and s == "24:00":
        return 1440
    h, m = int(s[:2]), int(s[3:])
    if h > 23 or m > 59:
        return None
    return h * 60 + m


def fmt_hm(minutes):
    return f"{minutes // 60}:{minutes % 60:02d}"


# ---------------------------------------------------------------- arguments

def parse_args(argv):
    opts = {"from": None, "to": None, "rates": None, "format": None, "person": []}
    single = {"--from": "from", "--to": "to", "--rates": "rates", "--format": "format"}
    i = 0
    file = None
    while i < len(argv):
        arg = argv[i]
        if file is not None:
            raise UsageError(f"unexpected argument after FILE: {arg!r}")
        if arg in single or arg == "--person":
            if i + 1 >= len(argv):
                raise UsageError(f"option {arg} requires a value")
            value = argv[i + 1]
            i += 2
            if arg == "--person":
                if not valid_name(value):
                    raise UsageError(f"invalid name for --person: {value!r}")
                opts["person"].append(value)
                continue
            key = single[arg]
            if opts[key] is not None:
                raise UsageError(f"option {arg} given more than once")
            if key in ("from", "to") and not valid_date(value):
                raise UsageError(f"invalid date for {arg}: {value!r}")
            if key == "format" and value not in ("daily", "summary"):
                raise UsageError(f"invalid value for --format: {value!r}")
            opts[key] = value
            continue
        if arg.startswith("-") and arg != "-":
            raise UsageError(f"unknown option: {arg}")
        file = arg
        i += 1
    if file is None:
        raise UsageError("missing FILE")
    if opts["format"] is None:
        opts["format"] = "daily"
    opts["file"] = file
    return opts


def read_lines(path, what):
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError as e:
        raise UsageError(f"cannot open {what} {path!r}: {e.strerror or e}")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise UsageError(f"{what} {path!r} is not valid UTF-8")
    lines = text.split("\n")
    return [ln[:-1] if ln.endswith("\r") else ln for ln in lines]


# ---------------------------------------------------------------- shift file

def parse_shift(line):
    fields = [f.strip(WS) for f in line.split(",")]
    if len(fields) not in (4, 5):
        raise LineError(f"expected 4 or 5 fields, got {len(fields)}")
    date, name, start_s, end_s = fields[:4]
    break_s = fields[4] if len(fields) == 5 else ""
    if not valid_date(date):
        raise LineError(f"invalid date {date!r}")
    if not valid_name(name):
        raise LineError(f"invalid name {name!r}")
    start = parse_time(start_s, allow_24=False)
    if start is None:
        raise LineError(f"invalid start time {start_s!r}")
    end = parse_time(end_s, allow_24=True)
    if end is None:
        raise LineError(f"invalid end time {end_s!r}")
    if break_s == "":
        brk = 0
    elif DIGITS_RE.fullmatch(break_s):
        brk = int(break_s)
    else:
        raise LineError(f"invalid break {break_s!r}")
    if end == start:
        raise LineError("zero-length shift")
    length = end - start if end > start else (1440 - start) + end
    if brk >= length:
        raise LineError(f"break ({brk} min) not shorter than shift ({length} min)")
    return {"date": date, "name": name, "start": start, "length": length,
            "worked": length - brk}


def load_shifts(lines, errors):
    accepted = []
    intervals = {}  # (name, date) -> [(start, end, lineno)]
    for idx, raw in enumerate(lines):
        lineno = idx + 1
        line = raw.strip(WS)
        if line == "" or line.startswith("#"):
            continue
        if lineno == 1 and line.startswith("date,"):
            continue
        try:
            shift = parse_shift(line)
        except LineError as e:
            errors.append(f"line {lineno}: {e}")
            continue
        s, e = shift["start"], shift["start"] + shift["length"]
        key = (shift["name"], shift["date"])
        bucket = intervals.setdefault(key, [])
        clash = next((ln for (a, b, ln) in bucket if s < b and a < e), None)
        if clash is not None:
            errors.append(f"line {lineno}: overlaps line {clash}")
            continue
        bucket.append((s, e, lineno))
        accepted.append(shift)
    return accepted


# ---------------------------------------------------------------- rates file

def load_rates(lines, errors):
    rates = {}
    first_line = {}
    for idx, raw in enumerate(lines):
        lineno = idx + 1
        line = raw.strip(WS)
        if line == "" or line.startswith("#"):
            continue
        if lineno == 1 and line.startswith("name,"):
            continue
        fields = [f.strip(WS) for f in line.split(",")]
        if len(fields) != 2:
            errors.append(f"rates line {lineno}: expected 2 fields, got {len(fields)}")
            continue
        name, rate_s = fields
        if not valid_name(name):
            errors.append(f"rates line {lineno}: invalid name {name!r}")
            continue
        if not DIGITS_RE.fullmatch(rate_s) or not 1 <= int(rate_s) <= 1000000:
            errors.append(f"rates line {lineno}: invalid rate {rate_s!r}")
            continue
        if name in rates:
            errors.append(f"rates line {lineno}: duplicate name {name!r} "
                          f"(first on line {first_line[name]})")
            continue
        rates[name] = int(rate_s)
        first_line[name] = lineno
    return rates


# ---------------------------------------------------------------- output

def select(shifts, opts):
    persons = set(opts["person"])
    out = []
    for s in shifts:
        if opts["from"] is not None and s["date"] < opts["from"]:
            continue
        if opts["to"] is not None and s["date"] > opts["to"]:
            continue
        if persons and s["name"] not in persons:
            continue
        out.append(s)
    return out


def per_person_day(shifts):
    totals = {}  # name -> {date: minutes}
    for s in shifts:
        days = totals.setdefault(s["name"], {})
        days[s["date"]] = days.get(s["date"], 0) + s["worked"]
    return totals


def render_daily(totals):
    out = []
    for name in sorted(totals):
        days = totals[name]
        for date in sorted(days):
            out.append(f"{name}\t{date}\t{fmt_hm(days[date])}")
        out.append(f"{name}\ttotal\t{fmt_hm(sum(days.values()))}")
    return out


def render_summary(totals, rates):
    out = []
    all_worked = all_ot = all_pay = 0
    any_pay = False
    for name in sorted(totals):
        rate = rates.get(name)
        worked = ot = pay = 0
        for minutes in totals[name].values():
            day_ot = max(0, minutes - OVERTIME_THRESHOLD)
            worked += minutes
            ot += day_ot
            if rate is not None:
                regular = minutes - day_ot
                pay += (regular * rate * 2 + day_ot * rate * 3) // 120
        all_worked += worked
        all_ot += ot
        if rate is not None:
            any_pay = True
            all_pay += pay
        pay_s = str(pay) if rate is not None else "-"
        out.append(f"{name}\t{fmt_hm(worked)}\t{fmt_hm(ot)}\t{pay_s}")
    if out:
        total_pay = str(all_pay) if any_pay else "-"
        out.append(f"*\t{fmt_hm(all_worked)}\t{fmt_hm(all_ot)}\t{total_pay}")
    return out


def run(argv, stdout, stderr):
    """Returns exit code. stdout/stderr are text streams."""
    try:
        opts = parse_args(argv)
        shift_lines = read_lines(opts["file"], "file")
        rate_lines = read_lines(opts["rates"], "rates file") if opts["rates"] else None
    except UsageError as e:
        stderr.write(f"timesheet: {e}\n")
        stderr.write("usage: timesheet [--from DATE] [--to DATE] [--person NAME]... "
                     "[--rates RATES_FILE] [--format daily|summary] FILE\n")
        return 2

    errors = []
    shifts = load_shifts(shift_lines, errors)
    rates = load_rates(rate_lines, errors) if rate_lines is not None else {}

    totals = per_person_day(select(shifts, opts))
    if opts["format"] == "daily":
        out = render_daily(totals)
    else:
        out = render_summary(totals, rates)

    for line in out:
        stdout.write(line + "\n")
    for err in errors:
        stderr.write(err + "\n")
    return 1 if errors else 0


def main():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", newline="\n")
        except (AttributeError, ValueError):
            pass
    sys.exit(run(sys.argv[1:], sys.stdout, sys.stderr))


if __name__ == "__main__":
    main()
