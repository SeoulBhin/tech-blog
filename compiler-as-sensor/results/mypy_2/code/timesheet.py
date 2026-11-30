"""timesheet — 근무 기록 집계 CLI (SPEC.md)."""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass, field
from typing import Sequence, TextIO

DATE_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
NAME_RE = re.compile(r"[A-Za-z0-9 .\-]+")
TIME_RE = re.compile(r"[0-9]{2}:[0-9]{2}")
DIGITS_RE = re.compile(r"[0-9]+")

WS = " \t"
DAY_MINUTES = 1440
REGULAR_LIMIT = 480


class UsageError(Exception):
    pass


@dataclass(frozen=True)
class Shift:
    line: int
    date: str
    name: str
    start: int
    length: int
    worked: int


@dataclass
class Options:
    date_from: str | None = None
    date_to: str | None = None
    persons: set[str] = field(default_factory=set)
    rates_file: str | None = None
    fmt: str = "daily"
    file: str = ""


# ---------------------------------------------------------------- validation

def valid_date(s: str) -> bool:
    if DATE_RE.fullmatch(s) is None:
        return False
    month, day = int(s[5:7]), int(s[8:10])
    return 1 <= month <= 12 and 1 <= day <= 31


def valid_name(s: str) -> bool:
    return NAME_RE.fullmatch(s) is not None


def parse_time(s: str, allow_24: bool) -> int | None:
    if TIME_RE.fullmatch(s) is None:
        return None
    h, m = int(s[0:2]), int(s[3:5])
    if allow_24 and h == 24 and m == 0:
        return DAY_MINUTES
    if h <= 23 and m <= 59:
        return h * 60 + m
    return None


# ---------------------------------------------------------------- arguments

def parse_args(argv: Sequence[str]) -> Options:
    opts = Options()
    seen: set[str] = set()
    file: str | None = None
    i = 0
    while i < len(argv):
        arg = argv[i]
        if file is not None:
            raise UsageError(f"unexpected argument after FILE: {arg!r}")
        if arg in ("--from", "--to", "--person", "--rates", "--format"):
            if arg != "--person" and arg in seen:
                raise UsageError(f"option {arg} given more than once")
            seen.add(arg)
            if i + 1 >= len(argv):
                raise UsageError(f"option {arg} requires a value")
            value = argv[i + 1]
            i += 2
            if arg in ("--from", "--to"):
                if not valid_date(value):
                    raise UsageError(f"invalid date for {arg}: {value!r}")
                if arg == "--from":
                    opts.date_from = value
                else:
                    opts.date_to = value
            elif arg == "--person":
                if not valid_name(value):
                    raise UsageError(f"invalid name for --person: {value!r}")
                opts.persons.add(value)
            elif arg == "--rates":
                opts.rates_file = value
            else:
                if value not in ("daily", "summary"):
                    raise UsageError(f"invalid --format: {value!r}")
                opts.fmt = value
            continue
        if arg.startswith("-") and arg != "-":
            raise UsageError(f"unknown option: {arg}")
        file = arg
        i += 1
    if file is None:
        raise UsageError("missing FILE")
    opts.file = file
    return opts


# ---------------------------------------------------------------- input

def read_lines(path: str) -> list[str]:
    """파일을 읽어 물리적 줄 목록으로 돌려준다(줄 끝 LF/CRLF 제거)."""
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError as e:
        raise UsageError(f"cannot open {path}: {e.strerror or e}") from e
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as e:
        raise UsageError(f"cannot read {path}: not valid UTF-8") from e
    if text.startswith("﻿"):
        text = text[1:]
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return [ln[:-1] if ln.endswith("\r") else ln for ln in lines]


def content_lines(lines: list[str], header_prefix: str) -> list[tuple[int, str]]:
    """빈 줄·주석·머리글을 건너뛰고 (줄 번호, 앞뒤 공백 지운 줄) 을 돌려준다."""
    out: list[tuple[int, str]] = []
    for idx, raw in enumerate(lines, start=1):
        s = raw.strip(WS)
        if s == "" or s.startswith("#"):
            continue
        if idx == 1 and s.startswith(header_prefix):
            continue
        out.append((idx, s))
    return out


def parse_shift(lineno: int, s: str) -> Shift | str:
    fields = [f.strip(WS) for f in s.split(",")]
    if len(fields) not in (4, 5):
        return f"expected 4 or 5 fields, got {len(fields)}"
    date, name, start_s, end_s = fields[:4]
    brk_s = fields[4] if len(fields) == 5 else ""
    if not valid_date(date):
        return f"invalid date {date!r}"
    if not valid_name(name):
        return f"invalid name {name!r}"
    start = parse_time(start_s, allow_24=False)
    if start is None:
        return f"invalid start time {start_s!r}"
    end = parse_time(end_s, allow_24=True)
    if end is None:
        return f"invalid end time {end_s!r}"
    if brk_s == "":
        brk = 0
    elif DIGITS_RE.fullmatch(brk_s) is not None:
        brk = int(brk_s)
    else:
        return f"invalid break {brk_s!r}"
    if end == start:
        return "zero-length shift"
    length = end - start if end > start else (DAY_MINUTES - start) + end
    if brk >= length:
        return f"break ({brk} min) not shorter than shift ({length} min)"
    return Shift(lineno, date, name, start, length, length - brk)


def load_shifts(lines: list[str], err: TextIO) -> tuple[list[Shift], int]:
    accepted: list[Shift] = []
    by_key: dict[tuple[str, str], list[Shift]] = {}
    errors = 0
    for lineno, s in content_lines(lines, "date,"):
        result = parse_shift(lineno, s)
        if isinstance(result, str):
            err.write(f"line {lineno}: {result}\n")
            errors += 1
            continue
        same = by_key.setdefault((result.name, result.date), [])
        a0, a1 = result.start, result.start + result.length
        clash = next(
            (o for o in same if a0 < o.start + o.length and o.start < a1), None
        )
        if clash is not None:
            err.write(f"line {lineno}: overlaps line {clash.line}\n")
            errors += 1
            continue
        same.append(result)
        accepted.append(result)
    return accepted, errors


def load_rates(lines: list[str], err: TextIO) -> tuple[dict[str, int], int]:
    rates: dict[str, int] = {}
    errors = 0

    def fail(lineno: int, reason: str) -> None:
        nonlocal errors
        err.write(f"rates line {lineno}: {reason}\n")
        errors += 1

    for lineno, s in content_lines(lines, "name,"):
        fields = [f.strip(WS) for f in s.split(",")]
        if len(fields) != 2:
            fail(lineno, f"expected 2 fields, got {len(fields)}")
            continue
        name, rate_s = fields
        if not valid_name(name):
            fail(lineno, f"invalid name {name!r}")
            continue
        if DIGITS_RE.fullmatch(rate_s) is None:
            fail(lineno, f"invalid rate {rate_s!r}")
            continue
        rate = int(rate_s)
        if not 1 <= rate <= 1_000_000:
            fail(lineno, f"rate out of range: {rate}")
            continue
        if name in rates:
            fail(lineno, f"duplicate name {name!r}")
            continue
        rates[name] = rate
    return rates, errors


# ---------------------------------------------------------------- output

def hm(minutes: int) -> str:
    return f"{minutes // 60}:{minutes % 60:02d}"


def select(shifts: list[Shift], opts: Options) -> dict[str, dict[str, int]]:
    """출력에 들어갈 근무를 사람 → 날짜 → 일한 분 합으로 모은다."""
    totals: dict[str, dict[str, int]] = {}
    for sh in shifts:
        if opts.date_from is not None and sh.date < opts.date_from:
            continue
        if opts.date_to is not None and sh.date > opts.date_to:
            continue
        if opts.persons and sh.name not in opts.persons:
            continue
        days = totals.setdefault(sh.name, {})
        days[sh.date] = days.get(sh.date, 0) + sh.worked
    return totals


def render_daily(totals: dict[str, dict[str, int]]) -> list[str]:
    out: list[str] = []
    for name in sorted(totals):
        days = totals[name]
        for date in sorted(days):
            out.append(f"{name}\t{date}\t{hm(days[date])}")
        out.append(f"{name}\ttotal\t{hm(sum(days.values()))}")
    return out


def render_summary(
    totals: dict[str, dict[str, int]], rates: dict[str, int]
) -> list[str]:
    if not totals:
        return []
    out: list[str] = []
    all_worked = all_ot = all_pay = 0
    any_pay = False
    for name in sorted(totals):
        days = totals[name]
        worked = sum(days.values())
        ot = sum(max(0, m - REGULAR_LIMIT) for m in days.values())
        rate = rates.get(name)
        pay_s = "-"
        if rate is not None:
            pay = 0
            for m in days.values():
                day_ot = max(0, m - REGULAR_LIMIT)
                pay += ((m - day_ot) * rate * 2 + day_ot * rate * 3) // 120
            pay_s = str(pay)
            all_pay += pay
            any_pay = True
        all_worked += worked
        all_ot += ot
        out.append(f"{name}\t{hm(worked)}\t{hm(ot)}\t{pay_s}")
    out.append(f"*\t{hm(all_worked)}\t{hm(all_ot)}\t{all_pay if any_pay else '-'}")
    return out


# ---------------------------------------------------------------- main

def main(
    argv: Sequence[str], out: TextIO = sys.stdout, err: TextIO = sys.stderr
) -> int:
    try:
        opts = parse_args(argv)
        shift_lines = read_lines(opts.file)
        rate_lines = read_lines(opts.rates_file) if opts.rates_file is not None else None
    except UsageError as e:
        err.write(f"timesheet: {e}\n")
        err.write(
            "usage: timesheet [--from DATE] [--to DATE] [--person NAME]... "
            "[--rates RATES_FILE] [--format daily|summary] FILE\n"
        )
        return 2

    shifts, errors = load_shifts(shift_lines, err)
    rates: dict[str, int] = {}
    if rate_lines is not None:
        rates, rate_errors = load_rates(rate_lines, err)
        errors += rate_errors

    totals = select(shifts, opts)
    if opts.fmt == "daily":
        rows = render_daily(totals)
    else:
        rows = render_summary(totals, rates)
    for row in rows:
        out.write(row + "\n")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
