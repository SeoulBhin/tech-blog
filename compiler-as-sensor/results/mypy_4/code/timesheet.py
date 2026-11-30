"""timesheet - 근무 기록 집계 CLI (SPEC.md 참고)."""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass, field
from typing import TextIO

BLANKS = " \t"
DATE_RE = re.compile(r"([0-9]{4})-([0-9]{2})-([0-9]{2})")
TIME_RE = re.compile(r"([0-9]{2}):([0-9]{2})")
NAME_RE = re.compile(r"[A-Za-z0-9 \t.\-]+")
DIGITS_RE = re.compile(r"[0-9]+")
DAY_MINUTES = 1440
REGULAR_LIMIT = 480
MAX_RATE = 1_000_000


class UsageError(Exception):
    pass


class LineError(Exception):
    pass


# ---------------------------------------------------------------- 값 검증


def is_valid_date(text: str) -> bool:
    m = DATE_RE.fullmatch(text)
    if m is None:
        return False
    month, day = int(m.group(2)), int(m.group(3))
    return 1 <= month <= 12 and 1 <= day <= 31


def is_valid_name(text: str) -> bool:
    return NAME_RE.fullmatch(text) is not None


def parse_time(text: str, allow_2400: bool) -> int:
    """`HH:MM` 을 0시부터의 분으로. 형식이 틀리면 LineError."""
    m = TIME_RE.fullmatch(text)
    if m is None:
        raise LineError(f"invalid time {text!r}")
    hh, mm = int(m.group(1)), int(m.group(2))
    if allow_2400 and hh == 24 and mm == 0:
        return DAY_MINUTES
    if hh > 23 or mm > 59:
        raise LineError(f"time out of range {text!r}")
    return hh * 60 + mm


def format_hm(minutes: int) -> str:
    return f"{minutes // 60}:{minutes % 60:02d}"


# ---------------------------------------------------------------- 파일 읽기


def read_lines(path: str, what: str) -> list[str]:
    """파일을 UTF-8 로 읽어 물리적 줄 목록으로. 실패하면 UsageError."""
    try:
        with open(path, "rb") as f:
            raw = f.read()
        text = raw.decode("utf-8")
    except OSError as e:
        raise UsageError(f"cannot open {what} {path!r}: {e.strerror or e}") from e
    except UnicodeDecodeError as e:
        raise UsageError(f"cannot read {what} {path!r}: not valid UTF-8") from e
    if text.startswith("﻿"):
        text = text[1:]
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return [ln[:-1] if ln.endswith("\r") else ln for ln in lines]


def content_lines(lines: list[str], header_prefix: str) -> list[tuple[int, str]]:
    """빈 줄·주석·머리글을 뺀 (줄 번호, 원본 줄) 목록."""
    out: list[tuple[int, str]] = []
    for idx, line in enumerate(lines, start=1):
        stripped = line.strip(BLANKS)
        if stripped == "" or stripped.startswith("#"):
            continue
        if idx == 1 and stripped.startswith(header_prefix):
            continue
        out.append((idx, line))
    return out


# ---------------------------------------------------------------- 근무 기록


@dataclass(frozen=True)
class Shift:
    line_no: int
    date: str
    name: str
    start: int
    length: int
    worked: int


def parse_shift(line_no: int, line: str) -> Shift:
    fields = [f.strip(BLANKS) for f in line.split(",")]
    if len(fields) not in (4, 5):
        raise LineError(f"expected 4 or 5 fields, got {len(fields)}")
    date, name, start_s, end_s = fields[:4]
    break_s = fields[4] if len(fields) == 5 else ""
    if not is_valid_date(date):
        raise LineError(f"invalid date {date!r}")
    if not is_valid_name(name):
        raise LineError(f"invalid name {name!r}")
    start = parse_time(start_s, allow_2400=False)
    end = parse_time(end_s, allow_2400=True)
    if break_s == "":
        brk = 0
    elif DIGITS_RE.fullmatch(break_s):
        brk = int(break_s)
    else:
        raise LineError(f"invalid break {break_s!r}")
    if end == start:
        raise LineError("zero-length shift")
    length = end - start if end > start else DAY_MINUTES - start + end
    if brk >= length:
        raise LineError(f"break {brk} is not shorter than shift length {length}")
    return Shift(line_no, date, name, start, length, length - brk)


def load_shifts(lines: list[str]) -> tuple[list[Shift], list[str]]:
    accepted: list[Shift] = []
    errors: list[str] = []
    by_key: dict[tuple[str, str], list[Shift]] = {}
    for line_no, line in content_lines(lines, "date,"):
        try:
            shift = parse_shift(line_no, line)
        except LineError as e:
            errors.append(f"line {line_no}: {e}")
            continue
        same_day = by_key.setdefault((shift.name, shift.date), [])
        end = shift.start + shift.length
        clash = next(
            (o for o in same_day if shift.start < o.start + o.length and o.start < end),
            None,
        )
        if clash is not None:
            errors.append(f"line {line_no}: overlaps line {clash.line_no}")
            continue
        same_day.append(shift)
        accepted.append(shift)
    return accepted, errors


# ---------------------------------------------------------------- 시급 파일


def load_rates(lines: list[str]) -> tuple[dict[str, int], list[str]]:
    rates: dict[str, int] = {}
    rate_lines: dict[str, int] = {}
    errors: list[str] = []
    for line_no, line in content_lines(lines, "name,"):
        fields = [f.strip(BLANKS) for f in line.split(",")]
        if len(fields) != 2:
            errors.append(f"rates line {line_no}: expected 2 fields, got {len(fields)}")
            continue
        name, rate_s = fields
        if not is_valid_name(name):
            errors.append(f"rates line {line_no}: invalid name {name!r}")
            continue
        if DIGITS_RE.fullmatch(rate_s) is None:
            errors.append(f"rates line {line_no}: invalid rate {rate_s!r}")
            continue
        rate = int(rate_s)
        if not 1 <= rate <= MAX_RATE:
            errors.append(f"rates line {line_no}: rate out of range {rate_s!r}")
            continue
        if name in rates:
            errors.append(
                f"rates line {line_no}: duplicate name {name!r} (first on line {rate_lines[name]})"
            )
            continue
        rates[name] = rate
        rate_lines[name] = line_no
    return rates, errors


# ---------------------------------------------------------------- 인자


@dataclass
class Options:
    file: str = ""
    date_from: str | None = None
    date_to: str | None = None
    persons: list[str] = field(default_factory=list)
    rates: str | None = None
    fmt: str = "daily"


SINGLE_OPTS = ("--from", "--to", "--rates", "--format")


def parse_args(argv: list[str]) -> Options:
    opts = Options()
    seen: set[str] = set()
    i = 0
    file: str | None = None
    while i < len(argv):
        arg = argv[i]
        if file is not None:
            raise UsageError(f"unexpected argument after FILE: {arg!r}")
        if arg.startswith("-") and arg != "-":
            if arg != "--person" and arg not in SINGLE_OPTS:
                raise UsageError(f"unknown option {arg!r}")
            if i + 1 >= len(argv):
                raise UsageError(f"option {arg} requires a value")
            value = argv[i + 1]
            i += 2
            if arg in SINGLE_OPTS:
                if arg in seen:
                    raise UsageError(f"option {arg} given more than once")
                seen.add(arg)
            if arg in ("--from", "--to"):
                if not is_valid_date(value):
                    raise UsageError(f"invalid date for {arg}: {value!r}")
                if arg == "--from":
                    opts.date_from = value
                else:
                    opts.date_to = value
            elif arg == "--person":
                if not is_valid_name(value):
                    raise UsageError(f"invalid name for --person: {value!r}")
                opts.persons.append(value)
            elif arg == "--rates":
                opts.rates = value
            else:
                if value not in ("daily", "summary"):
                    raise UsageError(f"invalid --format {value!r} (daily|summary)")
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


def select(shifts: list[Shift], opts: Options) -> dict[str, dict[str, int]]:
    """사람 → 날짜 → 일한 분 합."""
    persons = set(opts.persons)
    out: dict[str, dict[str, int]] = {}
    for s in shifts:
        if opts.date_from is not None and s.date < opts.date_from:
            continue
        if opts.date_to is not None and s.date > opts.date_to:
            continue
        if persons and s.name not in persons:
            continue
        days = out.setdefault(s.name, {})
        days[s.date] = days.get(s.date, 0) + s.worked
    return out


def render_daily(data: dict[str, dict[str, int]]) -> list[str]:
    rows: list[str] = []
    for name in sorted(data):
        days = data[name]
        for date in sorted(days):
            rows.append(f"{name}\t{date}\t{format_hm(days[date])}")
        rows.append(f"{name}\ttotal\t{format_hm(sum(days.values()))}")
    return rows


def render_summary(data: dict[str, dict[str, int]], rates: dict[str, int]) -> list[str]:
    rows: list[str] = []
    all_worked = all_ot = 0
    all_pay: int | None = None
    for name in sorted(data):
        worked = overtime = 0
        rate = rates.get(name)
        pay = 0
        for minutes in data[name].values():
            ot = max(0, minutes - REGULAR_LIMIT)
            worked += minutes
            overtime += ot
            if rate is not None:
                pay += ((minutes - ot) * rate * 2 + ot * rate * 3) // 120
        all_worked += worked
        all_ot += overtime
        if rate is not None:
            all_pay = (all_pay or 0) + pay
        pay_s = str(pay) if rate is not None else "-"
        rows.append(f"{name}\t{format_hm(worked)}\t{format_hm(overtime)}\t{pay_s}")
    if rows:
        total_pay = str(all_pay) if all_pay is not None else "-"
        rows.append(f"*\t{format_hm(all_worked)}\t{format_hm(all_ot)}\t{total_pay}")
    return rows


# ---------------------------------------------------------------- main


def run(argv: list[str], stdout: TextIO, stderr: TextIO) -> int:
    try:
        opts = parse_args(argv)
        lines = read_lines(opts.file, "file")
        rate_lines = read_lines(opts.rates, "rates file") if opts.rates is not None else None
    except UsageError as e:
        stderr.write(f"timesheet: {e}\n{USAGE}\n")
        return 2

    shifts, errors = load_shifts(lines)
    rates: dict[str, int] = {}
    if rate_lines is not None:
        rates, rate_errors = load_rates(rate_lines)
        errors.extend(rate_errors)

    for msg in errors:
        stderr.write(msg + "\n")

    data = select(shifts, opts)
    rows = render_daily(data) if opts.fmt == "daily" else render_summary(data, rates)
    for row in rows:
        stdout.write(row + "\n")
    return 1 if errors else 0


def main() -> int:
    return run(sys.argv[1:], sys.stdout, sys.stderr)


if __name__ == "__main__":
    sys.exit(main())
