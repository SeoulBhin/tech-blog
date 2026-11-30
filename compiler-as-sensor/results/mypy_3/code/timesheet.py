"""timesheet — 근무 기록 집계 CLI (SPEC.md 참고)."""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass, field
from typing import TextIO

WS = " \t"
DATE_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
NAME_RE = re.compile(r"[A-Za-z0-9 .\-]+")
TIME_RE = re.compile(r"[0-9]{2}:[0-9]{2}")
DIGITS_RE = re.compile(r"[0-9]+")
DAY_MINUTES = 1440
REGULAR_LIMIT = 480
MAX_RATE = 1_000_000


class UsageError(Exception):
    """사용법 오류 (종료 코드 2)."""


class LineError(Exception):
    """입력 줄 하나의 검증 오류."""


# ---------------------------------------------------------------- 값 검증


def is_valid_date(text: str) -> bool:
    if DATE_RE.fullmatch(text) is None:
        return False
    month = int(text[5:7])
    day = int(text[8:10])
    return 1 <= month <= 12 and 1 <= day <= 31


def is_valid_name(text: str) -> bool:
    return NAME_RE.fullmatch(text) is not None


def parse_time(text: str, *, allow_24: bool) -> int:
    """`HH:MM` 을 0시부터의 분으로. 형식이 틀리면 LineError."""
    if TIME_RE.fullmatch(text) is None:
        raise LineError(f"invalid time {text!r}")
    if allow_24 and text == "24:00":
        return DAY_MINUTES
    hours = int(text[0:2])
    minutes = int(text[3:5])
    if hours > 23 or minutes > 59:
        raise LineError(f"time out of range {text!r}")
    return hours * 60 + minutes


def format_hm(minutes: int) -> str:
    return f"{minutes // 60}:{minutes % 60:02d}"


# ---------------------------------------------------------------- 파일 읽기


def read_lines(path: str) -> list[str]:
    """파일을 물리적 줄 목록으로. 열 수 없으면 UsageError."""
    try:
        with open(path, "rb") as fh:
            data = fh.read()
        text = data.decode("utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        raise UsageError(f"cannot read {path}: {exc}") from exc
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return [line[:-1] if line.endswith("\r") else line for line in lines]


def content_lines(lines: list[str], header_prefix: str) -> list[tuple[int, str]]:
    """빈 줄·주석·머리글을 뺀 (줄 번호, 줄) 목록."""
    result: list[tuple[int, str]] = []
    for index, raw in enumerate(lines, start=1):
        stripped = raw.strip(WS)
        if stripped == "" or stripped.startswith("#"):
            continue
        if index == 1 and stripped.startswith(header_prefix):
            continue
        result.append((index, raw))
    return result


# ---------------------------------------------------------------- 근무 기록


@dataclass(frozen=True)
class Shift:
    line: int
    date: str
    name: str
    start: int
    length: int
    worked: int


def parse_shift(line_no: int, raw: str) -> Shift:
    fields = [f.strip(WS) for f in raw.split(",")]
    if len(fields) not in (4, 5):
        raise LineError(f"expected 4 or 5 fields, got {len(fields)}")
    date, name, start_text, end_text = fields[:4]
    break_text = fields[4] if len(fields) == 5 else ""
    if not is_valid_date(date):
        raise LineError(f"invalid date {date!r}")
    if not is_valid_name(name):
        raise LineError(f"invalid name {name!r}")
    start = parse_time(start_text, allow_24=False)
    end = parse_time(end_text, allow_24=True)
    if break_text == "":
        break_minutes = 0
    elif DIGITS_RE.fullmatch(break_text) is not None:
        break_minutes = int(break_text)
    else:
        raise LineError(f"invalid break {break_text!r}")
    if end == start:
        raise LineError("zero-length shift")
    length = end - start if end > start else DAY_MINUTES - start + end
    if break_minutes >= length:
        raise LineError("break is not shorter than the shift")
    return Shift(line_no, date, name, start, length, length - break_minutes)


def load_shifts(lines: list[str], errors: list[str]) -> list[Shift]:
    accepted: list[Shift] = []
    by_key: dict[tuple[str, str], list[Shift]] = {}
    for line_no, raw in content_lines(lines, "date,"):
        try:
            shift = parse_shift(line_no, raw)
        except LineError as exc:
            errors.append(f"line {line_no}: {exc}")
            continue
        same_day = by_key.setdefault((shift.name, shift.date), [])
        clash = next(
            (
                other
                for other in same_day
                if shift.start < other.start + other.length
                and other.start < shift.start + shift.length
            ),
            None,
        )
        if clash is not None:
            errors.append(f"line {line_no}: overlaps line {clash.line}")
            continue
        same_day.append(shift)
        accepted.append(shift)
    return accepted


# ---------------------------------------------------------------- 시급 파일


def load_rates(lines: list[str], errors: list[str]) -> dict[str, int]:
    rates: dict[str, int] = {}
    for line_no, raw in content_lines(lines, "name,"):
        fields = [f.strip(WS) for f in raw.split(",")]
        if len(fields) != 2:
            errors.append(f"rates line {line_no}: expected 2 fields, got {len(fields)}")
            continue
        name, rate_text = fields
        if not is_valid_name(name):
            errors.append(f"rates line {line_no}: invalid name {name!r}")
            continue
        if DIGITS_RE.fullmatch(rate_text) is None or not (
            1 <= int(rate_text) <= MAX_RATE
        ):
            errors.append(f"rates line {line_no}: invalid rate {rate_text!r}")
            continue
        if name in rates:
            errors.append(f"rates line {line_no}: duplicate name {name!r}")
            continue
        rates[name] = int(rate_text)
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


def parse_args(argv: list[str]) -> Options:
    opts = Options()
    seen: set[str] = set()
    file: str | None = None
    i = 0
    while i < len(argv):
        arg = argv[i]
        if file is not None:
            raise UsageError(f"unexpected argument after FILE: {arg!r}")
        if arg in SINGLE_OPTIONS or arg == "--person":
            if i + 1 >= len(argv):
                raise UsageError(f"option {arg} requires a value")
            value = argv[i + 1]
            i += 2
            if arg in SINGLE_OPTIONS:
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
                    raise UsageError(f"invalid format: {value!r}")
                opts.fmt = value
            continue
        if arg.startswith("-") and arg != "-":
            raise UsageError(f"unknown option: {arg!r}")
        file = arg
        i += 1
    if file is None:
        raise UsageError("missing FILE")
    opts.file = file
    return opts


# ---------------------------------------------------------------- 출력


def select(shifts: list[Shift], opts: Options) -> dict[str, dict[str, int]]:
    """사람 → 날짜 → 일한 분 (출력 대상만)."""
    wanted = set(opts.persons)
    totals: dict[str, dict[str, int]] = {}
    for s in shifts:
        if opts.date_from is not None and s.date < opts.date_from:
            continue
        if opts.date_to is not None and s.date > opts.date_to:
            continue
        if wanted and s.name not in wanted:
            continue
        days = totals.setdefault(s.name, {})
        days[s.date] = days.get(s.date, 0) + s.worked
    return totals


def render_daily(totals: dict[str, dict[str, int]]) -> list[str]:
    out: list[str] = []
    for name in sorted(totals):
        days = totals[name]
        for date in sorted(days):
            out.append(f"{name}\t{date}\t{format_hm(days[date])}")
        out.append(f"{name}\ttotal\t{format_hm(sum(days.values()))}")
    return out


def render_summary(
    totals: dict[str, dict[str, int]], rates: dict[str, int]
) -> list[str]:
    out: list[str] = []
    all_worked = all_overtime = all_pay = 0
    any_pay = False
    for name in sorted(totals):
        worked = overtime = pay = 0
        rate = rates.get(name)
        for minutes in totals[name].values():
            extra = max(0, minutes - REGULAR_LIMIT)
            worked += minutes
            overtime += extra
            if rate is not None:
                pay += ((minutes - extra) * rate * 2 + extra * rate * 3) // 120
        pay_text = "-" if rate is None else str(pay)
        out.append(f"{name}\t{format_hm(worked)}\t{format_hm(overtime)}\t{pay_text}")
        all_worked += worked
        all_overtime += overtime
        if rate is not None:
            all_pay += pay
            any_pay = True
    if out:
        total_pay = str(all_pay) if any_pay else "-"
        out.append(
            f"*\t{format_hm(all_worked)}\t{format_hm(all_overtime)}\t{total_pay}"
        )
    return out


# ---------------------------------------------------------------- main


def run(argv: list[str], stdout: TextIO, stderr: TextIO) -> int:
    try:
        opts = parse_args(argv)
        shift_lines = read_lines(opts.file)
        rate_lines = read_lines(opts.rates) if opts.rates is not None else []
    except UsageError as exc:
        stderr.write(f"timesheet: {exc}\n")
        stderr.write(
            "usage: timesheet [--from DATE] [--to DATE] [--person NAME]... "
            "[--rates RATES_FILE] [--format daily|summary] FILE\n"
        )
        return 2

    errors: list[str] = []
    shifts = load_shifts(shift_lines, errors)
    rates = load_rates(rate_lines, errors)

    totals = select(shifts, opts)
    out = render_daily(totals) if opts.fmt == "daily" else render_summary(totals, rates)
    for line in out:
        stdout.write(line + "\n")
    for line in errors:
        stderr.write(line + "\n")
    return 1 if errors else 0


def main() -> int:
    return run(sys.argv[1:], sys.stdout, sys.stderr)


if __name__ == "__main__":
    sys.exit(main())
