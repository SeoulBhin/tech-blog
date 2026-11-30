"""timesheet — 근무 기록 집계 CLI (SPEC.md 참고)."""

import re
import sys

WS = " \t"
DATE_RE = re.compile(r"[0-9]{4}-([0-9]{2})-([0-9]{2})")
NAME_RE = re.compile(r"[A-Za-z0-9 .\-]+")
TIME_RE = re.compile(r"([0-9]{2}):([0-9]{2})")
DIGITS_RE = re.compile(r"[0-9]+")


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


def parse_time(s, allow_2400):
    """Return minutes since 00:00, or None if invalid."""
    m = TIME_RE.fullmatch(s)
    if not m:
        return None
    h, mi = int(m.group(1)), int(m.group(2))
    if h <= 23 and mi <= 59:
        return h * 60 + mi
    if allow_2400 and h == 24 and mi == 0:
        return 1440
    return None


def fmt_hm(minutes):
    return f"{minutes // 60}:{minutes % 60:02d}"


def read_lines(path):
    """Read a UTF-8 file and return its physical lines (without line endings)."""
    try:
        with open(path, "r", encoding="utf-8-sig", newline="") as f:
            text = f.read()
    except (OSError, UnicodeDecodeError) as e:
        raise UsageError(f"cannot open {path!r}: {e}")
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return [ln[:-1] if ln.endswith("\r") else ln for ln in lines]


def iter_records(lines, header_prefix):
    """Yield (line_no, stripped_line) for lines that are data records."""
    for no, raw in enumerate(lines, start=1):
        s = raw.strip(WS)
        if not s or s.startswith("#"):
            continue
        if no == 1 and s.startswith(header_prefix):
            continue
        yield no, s


def parse_args(argv):
    opts = {"from": None, "to": None, "rates": None, "format": None}
    persons = []
    file = None
    i = 0
    while i < len(argv):
        arg = argv[i]
        if file is not None:
            raise UsageError(f"unexpected argument after FILE: {arg!r}")
        if arg.startswith("-") and arg != "-":
            if arg not in ("--from", "--to", "--person", "--rates", "--format"):
                raise UsageError(f"unknown option: {arg}")
            if i + 1 >= len(argv):
                raise UsageError(f"option {arg} requires a value")
            val = argv[i + 1]
            key = arg[2:]
            if key == "person":
                if not valid_name(val):
                    raise UsageError(f"invalid name for --person: {val!r}")
                persons.append(val)
            else:
                if opts[key] is not None:
                    raise UsageError(f"option {arg} given more than once")
                if key in ("from", "to") and not valid_date(val):
                    raise UsageError(f"invalid date for {arg}: {val!r}")
                if key == "format" and val not in ("daily", "summary"):
                    raise UsageError(f"invalid format: {val!r}")
                opts[key] = val
            i += 2
            continue
        file = arg
        i += 1
    if file is None:
        raise UsageError("missing FILE")
    opts["format"] = opts["format"] or "daily"
    opts["persons"] = persons
    opts["file"] = file
    return opts


def parse_shift(s):
    """Return (date, name, start, length, worked) or raise ValueError(reason)."""
    fields = [f.strip(WS) for f in s.split(",")]
    if len(fields) not in (4, 5):
        raise ValueError(f"expected 4 or 5 fields, got {len(fields)}")
    date, name, start_s, end_s = fields[:4]
    brk_s = fields[4] if len(fields) == 5 else ""
    if not valid_date(date):
        raise ValueError(f"invalid date {date!r}")
    if not valid_name(name):
        raise ValueError(f"invalid name {name!r}")
    start = parse_time(start_s, allow_2400=False)
    if start is None:
        raise ValueError(f"invalid start time {start_s!r}")
    end = parse_time(end_s, allow_2400=True)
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
    length = end - start if end > start else (1440 - start) + end
    if brk >= length:
        raise ValueError("break is not shorter than shift")
    return date, name, start, length, length - brk


def load_shifts(lines, errors):
    accepted = []  # (date, name, worked)
    intervals = {}  # (name, date) -> [(start, end, line_no)]
    for no, s in iter_records(lines, "date,"):
        try:
            date, name, start, length, worked = parse_shift(s)
        except ValueError as e:
            errors.append(f"line {no}: {e}")
            continue
        end = start + length
        slot = intervals.setdefault((name, date), [])
        hit = next((ln for (a, b, ln) in slot if start < b and a < end), None)
        if hit is not None:
            errors.append(f"line {no}: overlaps line {hit}")
            continue
        slot.append((start, end, no))
        accepted.append((date, name, worked))
    return accepted


def load_rates(lines, errors):
    rates = {}
    for no, s in iter_records(lines, "name,"):
        fields = [f.strip(WS) for f in s.split(",")]
        if len(fields) != 2:
            errors.append(f"rates line {no}: expected 2 fields, got {len(fields)}")
            continue
        name, rate_s = fields
        if not valid_name(name):
            errors.append(f"rates line {no}: invalid name {name!r}")
            continue
        if not DIGITS_RE.fullmatch(rate_s) or not 1 <= int(rate_s) <= 1000000:
            errors.append(f"rates line {no}: invalid rate {rate_s!r}")
            continue
        if name in rates:
            errors.append(f"rates line {no}: duplicate name {name!r}")
            continue
        rates[name] = int(rate_s)
    return rates


def render(shifts, opts, rates):
    persons = set(opts["persons"])
    per = {}  # name -> {date: worked}
    for date, name, worked in shifts:
        if opts["from"] is not None and date < opts["from"]:
            continue
        if opts["to"] is not None and date > opts["to"]:
            continue
        if persons and name not in persons:
            continue
        days = per.setdefault(name, {})
        days[date] = days.get(date, 0) + worked

    out = []
    if opts["format"] == "daily":
        for name in sorted(per):
            days = per[name]
            for date in sorted(days):
                out.append(f"{name}\t{date}\t{fmt_hm(days[date])}")
            out.append(f"{name}\ttotal\t{fmt_hm(sum(days.values()))}")
        return out

    tot_w = tot_ot = tot_pay = 0
    any_pay = False
    for name in sorted(per):
        days = per[name]
        rate = rates.get(name)
        worked = ot = pay = 0
        for mins in days.values():
            day_ot = max(0, mins - 480)
            worked += mins
            ot += day_ot
            if rate is not None:
                pay += ((mins - day_ot) * rate * 2 + day_ot * rate * 3) // 120
        tot_w += worked
        tot_ot += ot
        if rate is not None:
            any_pay = True
            tot_pay += pay
        pay_s = str(pay) if rate is not None else "-"
        out.append(f"{name}\t{fmt_hm(worked)}\t{fmt_hm(ot)}\t{pay_s}")
    if per:
        out.append(f"*\t{fmt_hm(tot_w)}\t{fmt_hm(tot_ot)}\t{tot_pay if any_pay else '-'}")
    return out


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    try:
        opts = parse_args(argv)
        lines = read_lines(opts["file"])
        rate_lines = read_lines(opts["rates"]) if opts["rates"] is not None else None
    except UsageError as e:
        sys.stderr.write(f"timesheet: {e}\n")
        return 2

    errors = []
    shifts = load_shifts(lines, errors)
    rates = load_rates(rate_lines, errors) if rate_lines is not None else {}

    for msg in errors:
        sys.stderr.write(msg + "\n")
    out = render(shifts, opts, rates)
    if out:
        sys.stdout.write("\n".join(out) + "\n")
    sys.stdout.flush()
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
