"""timesheet — 근무 기록 집계 CLI (SPEC.md 참고)."""

import re
import sys

DATE_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
NAME_RE = re.compile(r"[A-Za-z0-9 .\-]+")
TIME_RE = re.compile(r"[0-9]{2}:[0-9]{2}")
DIGITS_RE = re.compile(r"[0-9]+")

WS = " \t"
DAY_MIN = 1440
REGULAR_MIN = 480


class UsageError(Exception):
    pass


def valid_date(s):
    if not DATE_RE.fullmatch(s):
        return False
    month, day = int(s[5:7]), int(s[8:10])
    return 1 <= month <= 12 and 1 <= day <= 31


def valid_name(s):
    return NAME_RE.fullmatch(s) is not None


def parse_time(s, allow_24=False):
    """HH:MM -> 분. 형식이 틀리면 None."""
    if not TIME_RE.fullmatch(s):
        return None
    h, m = int(s[:2]), int(s[3:])
    if allow_24 and h == 24 and m == 0:
        return DAY_MIN
    if h > 23 or m > 59:
        return None
    return h * 60 + m


def fmt_hm(minutes):
    return f"{minutes // 60}:{minutes % 60:02d}"


# ---------------------------------------------------------------- 인자

VALUE_OPTS = ("--from", "--to", "--person", "--rates", "--format")


def parse_args(argv):
    opts = {"persons": []}
    seen = set()
    i = 0
    file_arg = None
    while i < len(argv):
        arg = argv[i]
        if arg.startswith("-") and arg != "-":
            if arg not in VALUE_OPTS:
                raise UsageError(f"unknown option: {arg}")
            if i + 1 >= len(argv):
                raise UsageError(f"missing value for {arg}")
            value = argv[i + 1]
            i += 2
            if arg != "--person":
                if arg in seen:
                    raise UsageError(f"option given twice: {arg}")
                seen.add(arg)
            if arg in ("--from", "--to"):
                if not valid_date(value):
                    raise UsageError(f"invalid date for {arg}: {value!r}")
                opts[arg[2:]] = value
            elif arg == "--person":
                if not valid_name(value):
                    raise UsageError(f"invalid name for --person: {value!r}")
                opts["persons"].append(value)
            elif arg == "--rates":
                opts["rates"] = value
            elif arg == "--format":
                if value not in ("daily", "summary"):
                    raise UsageError(f"invalid format: {value!r}")
                opts["format"] = value
        else:
            file_arg = arg
            i += 1
            if i < len(argv):
                raise UsageError(f"unexpected argument after FILE: {argv[i]!r}")
            break
    if file_arg is None:
        raise UsageError("missing FILE")
    opts["file"] = file_arg
    opts.setdefault("format", "daily")
    return opts


def read_lines(path):
    """파일을 읽어 (줄 번호, 내용) 목록을 돌려준다. 열 수 없으면 UsageError."""
    try:
        with open(path, "rb") as f:
            data = f.read()
        text = data.decode("utf-8-sig")
    except (OSError, UnicodeDecodeError) as e:
        raise UsageError(f"cannot read {path}: {e}")
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    result = []
    for n, line in enumerate(lines, 1):
        if line.endswith("\r"):
            line = line[:-1]
        result.append((n, line))
    return result


def content_lines(lines, header_prefix):
    """빈 줄·주석·머리글을 건너뛴 (줄 번호, 앞뒤 공백 지운 내용)."""
    for n, line in lines:
        s = line.strip(WS)
        if not s or s.startswith("#"):
            continue
        if n == 1 and s.startswith(header_prefix):
            continue
        yield n, s


# ---------------------------------------------------------------- 파싱

def parse_shift(s):
    """근무 한 줄 -> (date, name, start, length, worked). 오류면 ValueError."""
    fields = [f.strip(WS) for f in s.split(",")]
    if len(fields) not in (4, 5):
        raise ValueError(f"expected 4 or 5 fields, got {len(fields)}")
    date, name, start_s, end_s = fields[:4]
    brk_s = fields[4] if len(fields) == 5 else ""
    if not valid_date(date):
        raise ValueError(f"invalid date: {date!r}")
    if not valid_name(name):
        raise ValueError(f"invalid name: {name!r}")
    start = parse_time(start_s)
    if start is None:
        raise ValueError(f"invalid start time: {start_s!r}")
    end = parse_time(end_s, allow_24=True)
    if end is None:
        raise ValueError(f"invalid end time: {end_s!r}")
    if brk_s == "":
        brk = 0
    elif DIGITS_RE.fullmatch(brk_s):
        brk = int(brk_s)
    else:
        raise ValueError(f"invalid break: {brk_s!r}")
    if end == start:
        raise ValueError("zero-length shift")
    length = end - start if end > start else (DAY_MIN - start) + end
    if brk >= length:
        raise ValueError("break not shorter than shift")
    return date, name, start, length, length - brk


def load_shifts(lines, errors):
    accepted = []  # (date, name, worked)
    intervals = {}  # (name, date) -> [(start, end, line_no)]
    for n, s in content_lines(lines, "date,"):
        try:
            date, name, start, length, worked = parse_shift(s)
        except ValueError as e:
            errors.append(f"line {n}: {e}")
            continue
        end = start + length
        slots = intervals.setdefault((name, date), [])
        clash = next((ln for a, b, ln in slots if start < b and a < end), None)
        if clash is not None:
            errors.append(f"line {n}: overlaps line {clash}")
            continue
        slots.append((start, end, n))
        accepted.append((date, name, worked))
    return accepted


def load_rates(lines, errors):
    rates = {}
    first_line = {}
    for n, s in content_lines(lines, "name,"):
        fields = [f.strip(WS) for f in s.split(",")]
        if len(fields) != 2:
            errors.append(f"rates line {n}: expected 2 fields, got {len(fields)}")
            continue
        name, rate_s = fields
        if not valid_name(name):
            errors.append(f"rates line {n}: invalid name: {name!r}")
            continue
        if not DIGITS_RE.fullmatch(rate_s) or not 1 <= int(rate_s) <= 1_000_000:
            errors.append(f"rates line {n}: invalid rate: {rate_s!r}")
            continue
        if name in rates:
            errors.append(f"rates line {n}: duplicate name (line {first_line[name]})")
            continue
        rates[name] = int(rate_s)
        first_line[name] = n
    return rates


# ---------------------------------------------------------------- 출력

def render_daily(by_person):
    out = []
    for name in sorted(by_person):
        days = by_person[name]
        for date in sorted(days):
            out.append(f"{name}\t{date}\t{fmt_hm(days[date])}")
        out.append(f"{name}\ttotal\t{fmt_hm(sum(days.values()))}")
    return out


def render_summary(by_person, rates):
    out = []
    tot_worked = tot_over = tot_pay = 0
    any_rate = False
    for name in sorted(by_person):
        days = by_person[name]
        rate = rates.get(name)
        worked = overtime = pay = 0
        for minutes in days.values():
            over = max(0, minutes - REGULAR_MIN)
            regular = minutes - over
            worked += minutes
            overtime += over
            if rate is not None:
                pay += (regular * rate * 2 + over * rate * 3) // 120
        tot_worked += worked
        tot_over += overtime
        if rate is None:
            pay_s = "-"
        else:
            pay_s = str(pay)
            tot_pay += pay
            any_rate = True
        out.append(f"{name}\t{fmt_hm(worked)}\t{fmt_hm(overtime)}\t{pay_s}")
    out.append(f"*\t{fmt_hm(tot_worked)}\t{fmt_hm(tot_over)}\t"
               f"{tot_pay if any_rate else '-'}")
    return out


def main(argv):
    # 콘솔 코드페이지(cp949 등)에서 비ASCII 오류 문구가 깨져 죽지 않도록
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    try:
        opts = parse_args(argv)
        shift_lines = read_lines(opts["file"])
        rate_lines = read_lines(opts["rates"]) if "rates" in opts else None
    except UsageError as e:
        sys.stderr.write(f"timesheet: {e}\n")
        sys.stderr.write("usage: timesheet [--from DATE] [--to DATE] [--person NAME]... "
                         "[--rates RATES_FILE] [--format daily|summary] FILE\n")
        return 2

    errors = []
    shifts = load_shifts(shift_lines, errors)
    rates = load_rates(rate_lines, errors) if rate_lines is not None else {}

    persons = set(opts["persons"])
    by_person = {}
    for date, name, worked in shifts:
        if "from" in opts and date < opts["from"]:
            continue
        if "to" in opts and date > opts["to"]:
            continue
        if persons and name not in persons:
            continue
        days = by_person.setdefault(name, {})
        days[date] = days.get(date, 0) + worked

    for err in errors:
        sys.stderr.write(err + "\n")

    if by_person:
        if opts["format"] == "summary":
            out = render_summary(by_person, rates)
        else:
            out = render_daily(by_person)
        sys.stdout.write("".join(line + "\n" for line in out))
    sys.stdout.flush()
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
