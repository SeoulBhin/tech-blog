"""timesheet — 근무 기록 집계 CLI (SPEC.md 참고)."""

from __future__ import annotations

import re
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field

DATE_RE = re.compile(r"[0-9]{4}-([0-9]{2})-([0-9]{2})")
TIME_RE = re.compile(r"([0-9]{2}):([0-9]{2})")
NAME_RE = re.compile(r"[A-Za-z0-9 .\-]+")
DIGITS_RE = re.compile(r"[0-9]+")

WS = " \t"
DAY_MINUTES = 1440
REGULAR_MINUTES = 480
MAX_RATE = 1_000_000


class UsageError(Exception):
    """사용법 오류(종료 코드 2)."""


class LineError(Exception):
    """입력 줄 하나의 오류."""


# ---------------------------------------------------------------- 검증 규칙


def is_valid_date(text: str) -> bool:
    m = DATE_RE.fullmatch(text)
    if m is None:
        return False
    month, day = int(m.group(1)), int(m.group(2))
    return 1 <= month <= 12 and 1 <= day <= 31


def is_valid_name(text: str) -> bool:
    return NAME_RE.fullmatch(text) is not None


def parse_time(text: str, *, allow_24: bool) -> int:
    """`HH:MM` 을 0시부터의 분으로. 형식이 틀리면 LineError."""
    m = TIME_RE.fullmatch(text)
    if m is None:
        raise LineError(f"bad time {text!r}")
    hh, mm = int(m.group(1)), int(m.group(2))
    if allow_24 and hh == 24 and mm == 0:
        return DAY_MINUTES
    if hh > 23 or mm > 59:
        raise LineError(f"time out of range {text!r}")
    return hh * 60 + mm


def fmt_minutes(minutes: int) -> str:
    return f"{minutes // 60}:{minutes % 60:02d}"


# ---------------------------------------------------------------- 파일 읽기


def read_lines(path: str, what: str) -> list[str]:
    """물리적 줄 목록(줄 끝 LF/CRLF 제거). 열 수 없으면 UsageError."""
    try:
        with open(path, encoding="utf-8-sig", newline="") as f:
            text = f.read()
    except (OSError, UnicodeDecodeError) as e:
        raise UsageError(f"cannot read {what} {path!r}: {e}") from e
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return [ln[:-1] if ln.endswith("\r") else ln for ln in lines]


def content_lines(
    lines: list[str], header_prefix: str
) -> list[tuple[int, str]]:
    """빈 줄·주석·머리글을 빼고 (줄 번호, 앞뒤 공백 지운 줄)."""
    result: list[tuple[int, str]] = []
    for idx, raw in enumerate(lines, start=1):
        line = raw.strip(WS)
        if not line or line.startswith("#"):
            continue
        if idx == 1 and line.startswith(header_prefix):
            continue
        result.append((idx, line))
    return result


# ---------------------------------------------------------------- 근무 기록


@dataclass(frozen=True)
class Shift:
    lineno: int
    date: str
    name: str
    start: int
    length: int
    worked: int


def parse_shift(lineno: int, line: str) -> Shift:
    fields = [f.strip(WS) for f in line.split(",")]
    if len(fields) not in (4, 5):
        raise LineError(f"expected 4 or 5 fields, got {len(fields)}")
    date, name, start_s, end_s = fields[:4]
    break_s = fields[4] if len(fields) == 5 else ""

    if not is_valid_date(date):
        raise LineError(f"bad date {date!r}")
    if not is_valid_name(name):
        raise LineError(f"bad name {name!r}")
    start = parse_time(start_s, allow_24=False)
    end = parse_time(end_s, allow_24=True)

    if break_s == "":
        brk = 0
    elif DIGITS_RE.fullmatch(break_s):
        brk = int(break_s)
    else:
        raise LineError(f"bad break {break_s!r}")

    if end == start:
        raise LineError("zero-length shift")
    length = end - start if end > start else (DAY_MINUTES - start) + end
    if brk >= length:
        raise LineError(f"break {brk} not shorter than shift {length}")
    return Shift(lineno, date, name, start, length, length - brk)


def load_shifts(path: str, errors: list[str]) -> list[Shift]:
    accepted: list[Shift] = []
    by_key: dict[tuple[str, str], list[Shift]] = {}
    for lineno, line in content_lines(read_lines(path, "file"), "date,"):
        try:
            shift = parse_shift(lineno, line)
        except LineError as e:
            errors.append(f"line {lineno}: {e}")
            continue
        same_day = by_key.setdefault((shift.name, shift.date), [])
        end = shift.start + shift.length
        clash = next(
            (s for s in same_day if shift.start < s.start + s.length and s.start < end),
            None,
        )
        if clash is not None:
            errors.append(f"line {lineno}: overlaps line {clash.lineno}")
            continue
        same_day.append(shift)
        accepted.append(shift)
    return accepted


# ---------------------------------------------------------------- 시급 파일


def load_rates(path: str, errors: list[str]) -> dict[str, int]:
    rates: dict[str, int] = {}
    first_line: dict[str, int] = {}
    for lineno, line in content_lines(read_lines(path, "rates file"), "name,"):
        fields = [f.strip(WS) for f in line.split(",")]
        if len(fields) != 2:
            errors.append(f"rates line {lineno}: expected 2 fields, got {len(fields)}")
            continue
        name, rate_s = fields
        if not is_valid_name(name):
            errors.append(f"rates line {lineno}: bad name {name!r}")
            continue
        if DIGITS_RE.fullmatch(rate_s) is None or not 1 <= int(rate_s) <= MAX_RATE:
            errors.append(f"rates line {lineno}: bad rate {rate_s!r}")
            continue
        if name in rates:
            errors.append(
                f"rates line {lineno}: duplicate name {name!r} (line {first_line[name]})"
            )
            continue
        rates[name] = int(rate_s)
        first_line[name] = lineno
    return rates


# ---------------------------------------------------------------- 인자


@dataclass
class Options:
    file: str = ""
    date_from: str | None = None
    date_to: str | None = None
    persons: list[str] = field(default_factory=list)
    rates: str | None = None
    fmt: str = "daily"


SINGLE_OPTIONS = ("--from", "--to", "--rates", "--format")


def parse_args(argv: Sequence[str]) -> Options:
    opts = Options()
    seen: set[str] = set()
    file: str | None = None
    i = 0
    while i < len(argv):
        arg = argv[i]
        if file is not None:
            raise UsageError(f"unexpected argument after FILE: {arg!r}")
        if arg.startswith("-") and arg != "-":
            if arg not in SINGLE_OPTIONS and arg != "--person":
                raise UsageError(f"unknown option {arg!r}")
            if i + 1 >= len(argv):
                raise UsageError(f"option {arg} requires a value")
            value = argv[i + 1]
            i += 2
            if arg in seen:
                raise UsageError(f"option {arg} given more than once")
            if arg in SINGLE_OPTIONS:
                seen.add(arg)
            if arg in ("--from", "--to"):
                if not is_valid_date(value):
                    raise UsageError(f"bad date for {arg}: {value!r}")
                if arg == "--from":
                    opts.date_from = value
                else:
                    opts.date_to = value
            elif arg == "--person":
                if not is_valid_name(value):
                    raise UsageError(f"bad name for --person: {value!r}")
                opts.persons.append(value)
            elif arg == "--rates":
                opts.rates = value
            else:
                if value not in ("daily", "summary"):
                    raise UsageError(f"bad --format {value!r} (daily|summary)")
                opts.fmt = value
            continue
        file = arg
        i += 1
    if file is None:
        raise UsageError("missing FILE")
    opts.file = file
    return opts


USAGE = (
    "usage: timesheet [--from DATE] [--to DATE] [--person NAME]... "
    "[--rates RATES_FILE] [--format daily|summary] FILE"
)


# ---------------------------------------------------------------- 출력


def selected(shifts: list[Shift], opts: Options) -> list[Shift]:
    persons = set(opts.persons)
    return [
        s
        for s in shifts
        if (opts.date_from is None or s.date >= opts.date_from)
        and (opts.date_to is None or s.date <= opts.date_to)
        and (not persons or s.name in persons)
    ]


def per_person_day(shifts: list[Shift]) -> dict[str, dict[str, int]]:
    totals: dict[str, dict[str, int]] = {}
    for s in shifts:
        days = totals.setdefault(s.name, {})
        days[s.date] = days.get(s.date, 0) + s.worked
    return totals


def render_daily(totals: dict[str, dict[str, int]]) -> list[str]:
    out: list[str] = []
    for name in sorted(totals):
        days = totals[name]
        for date in sorted(days):
            out.append(f"{name}\t{date}\t{fmt_minutes(days[date])}")
        out.append(f"{name}\ttotal\t{fmt_minutes(sum(days.values()))}")
    return out


def render_summary(
    totals: dict[str, dict[str, int]], rates: dict[str, int]
) -> list[str]:
    out: list[str] = []
    all_worked = all_ot = 0
    all_pay: int | None = None
    for name in sorted(totals):
        days = totals[name]
        rate = rates.get(name)
        worked = ot = pay = 0
        for minutes in days.values():
            day_ot = max(0, minutes - REGULAR_MINUTES)
            worked += minutes
            ot += day_ot
            if rate is not None:
                pay += ((minutes - day_ot) * rate * 2 + day_ot * rate * 3) // 120
        pay_s = "-"
        if rate is not None:
            pay_s = str(pay)
            all_pay = (all_pay or 0) + pay
        all_worked += worked
        all_ot += ot
        out.append(f"{name}\t{fmt_minutes(worked)}\t{fmt_minutes(ot)}\t{pay_s}")
    if out:
        total_pay = "-" if all_pay is None else str(all_pay)
        out.append(f"*\t{fmt_minutes(all_worked)}\t{fmt_minutes(all_ot)}\t{total_pay}")
    return out


# ---------------------------------------------------------------- main


def main(argv: Sequence[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    errors: list[str] = []
    try:
        opts = parse_args(args)
        rates = load_rates(opts.rates, errors) if opts.rates is not None else {}
        shifts = load_shifts(opts.file, errors)
    except UsageError as e:
        sys.stderr.write(f"timesheet: {e}\n{USAGE}\n")
        return 2

    totals = per_person_day(selected(shifts, opts))
    if opts.fmt == "summary":
        out = render_summary(totals, rates)
    else:
        out = render_daily(totals)

    for err in errors:
        sys.stderr.write(err + "\n")
    if out:
        sys.stdout.write("\n".join(out) + "\n")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
