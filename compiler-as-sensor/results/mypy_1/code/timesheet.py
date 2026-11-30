"""timesheet: 근무 기록 파일을 읽어 사람별·날짜별 근무 시간을 집계하는 CLI (SPEC.md)."""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass, field
from typing import TextIO

WS = " \t"
DATE_RE = re.compile(r"[0-9]{4}-([0-9]{2})-([0-9]{2})")
NAME_RE = re.compile(r"[A-Za-z0-9 \t.\-]+")
TIME_RE = re.compile(r"([0-9]{2}):([0-9]{2})")
DIGITS_RE = re.compile(r"[0-9]+")
DAY_MINUTES = 1440
REGULAR_LIMIT = 480


class UsageError(Exception):
    """종료 코드 2로 끝나는 사용법 오류."""


class LineError(Exception):
    """규칙에 맞지 않는 줄. 메시지가 오류 이유다."""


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
    file: str
    date_from: str | None = None
    date_to: str | None = None
    persons: list[str] = field(default_factory=list)
    rates: str | None = None
    fmt: str = "daily"


# ---------------------------------------------------------------- 값 검증


def is_date(s: str) -> bool:
    m = DATE_RE.fullmatch(s)
    if m is None:
        return False
    month, day = int(m.group(1)), int(m.group(2))
    return 1 <= month <= 12 and 1 <= day <= 31


def is_name(s: str) -> bool:
    return NAME_RE.fullmatch(s) is not None


def parse_time(s: str, allow_24: bool) -> int | None:
    m = TIME_RE.fullmatch(s)
    if m is None:
        return None
    h, mi = int(m.group(1)), int(m.group(2))
    if allow_24 and h == 24 and mi == 0:
        return DAY_MINUTES
    if h > 23 or mi > 59:
        return None
    return h * 60 + mi


# ---------------------------------------------------------------- 인자


VALUE_OPTIONS = ("--from", "--to", "--person", "--rates", "--format")


def parse_args(argv: list[str]) -> Options:
    single: dict[str, str] = {}
    persons: list[str] = []
    file: str | None = None
    i = 0
    while i < len(argv):
        arg = argv[i]
        if file is not None:
            raise UsageError(f"unexpected argument after FILE: {arg!r}")
        if arg.startswith("-") and arg != "-":
            if arg not in VALUE_OPTIONS:
                raise UsageError(f"unknown option: {arg!r}")
            if i + 1 >= len(argv):
                raise UsageError(f"option {arg} requires a value")
            value = argv[i + 1]
            i += 2
            if arg == "--person":
                if not is_name(value):
                    raise UsageError(f"invalid name for --person: {value!r}")
                persons.append(value)
                continue
            if arg in single:
                raise UsageError(f"option {arg} given more than once")
            if arg in ("--from", "--to") and not is_date(value):
                raise UsageError(f"invalid date for {arg}: {value!r}")
            if arg == "--format" and value not in ("daily", "summary"):
                raise UsageError(f"invalid format: {value!r} (daily|summary)")
            single[arg] = value
            continue
        file = arg
        i += 1
    if file is None:
        raise UsageError("missing FILE")
    return Options(
        file=file,
        date_from=single.get("--from"),
        date_to=single.get("--to"),
        persons=persons,
        rates=single.get("--rates"),
        fmt=single.get("--format", "daily"),
    )


# ---------------------------------------------------------------- 파일


def read_lines(path: str) -> list[str]:
    """파일을 UTF-8로 읽어 물리적 줄 목록으로 돌려준다(LF/CRLF)."""
    try:
        with open(path, "rb") as f:
            data = f.read()
        text = data.decode("utf-8-sig")
    except (OSError, UnicodeDecodeError) as e:
        raise UsageError(f"cannot open {path!r}: {e}") from e
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return [ln[:-1] if ln.endswith("\r") else ln for ln in lines]


def content_lines(lines: list[str], header_prefix: str) -> list[tuple[int, str]]:
    """빈 줄·주석·머리글을 뺀 (줄 번호, 원래 줄) 목록."""
    out: list[tuple[int, str]] = []
    for no, raw in enumerate(lines, start=1):
        s = raw.strip(WS)
        if s == "" or s.startswith("#"):
            continue
        if no == 1 and s.startswith(header_prefix):
            continue
        out.append((no, raw))
    return out


def parse_shift(no: int, raw: str) -> Shift:
    fields = [f.strip(WS) for f in raw.split(",")]
    if len(fields) not in (4, 5):
        raise LineError(f"expected 4 or 5 fields, got {len(fields)}")
    date, name, start_s, end_s = fields[:4]
    brk_s = fields[4] if len(fields) == 5 else ""
    if not is_date(date):
        raise LineError(f"invalid date {date!r}")
    if not is_name(name):
        raise LineError(f"invalid name {name!r}")
    start = parse_time(start_s, allow_24=False)
    if start is None:
        raise LineError(f"invalid start time {start_s!r}")
    end = parse_time(end_s, allow_24=True)
    if end is None:
        raise LineError(f"invalid end time {end_s!r}")
    if brk_s == "":
        brk = 0
    elif DIGITS_RE.fullmatch(brk_s):
        brk = int(brk_s)
    else:
        raise LineError(f"invalid break {brk_s!r}")
    if end == start:
        raise LineError("zero-length shift")
    length = end - start if end > start else DAY_MINUTES - start + end
    if brk >= length:
        raise LineError(f"break {brk} is not shorter than shift length {length}")
    return Shift(no, date, name, start, length, length - brk)


def load_shifts(lines: list[str], err: TextIO) -> tuple[list[Shift], int]:
    accepted: list[Shift] = []
    by_key: dict[tuple[str, str], list[Shift]] = {}
    errors = 0
    for no, raw in content_lines(lines, "date,"):
        try:
            shift = parse_shift(no, raw)
            begin, finish = shift.start, shift.start + shift.length
            for other in by_key.get((shift.name, shift.date), []):
                if begin < other.start + other.length and other.start < finish:
                    raise LineError(f"overlaps line {other.line}")
        except LineError as e:
            err.write(f"line {no}: {e}\n")
            errors += 1
            continue
        accepted.append(shift)
        by_key.setdefault((shift.name, shift.date), []).append(shift)
    return accepted, errors


def load_rates(lines: list[str], err: TextIO) -> tuple[dict[str, int], int]:
    rates: dict[str, int] = {}
    errors = 0
    for no, raw in content_lines(lines, "name,"):
        fields = [f.strip(WS) for f in raw.split(",")]
        reason: str | None = None
        if len(fields) != 2:
            reason = f"expected 2 fields, got {len(fields)}"
        elif not is_name(fields[0]):
            reason = f"invalid name {fields[0]!r}"
        elif not DIGITS_RE.fullmatch(fields[1]) or not 1 <= int(fields[1]) <= 1_000_000:
            reason = f"invalid rate {fields[1]!r}"
        elif fields[0] in rates:
            reason = f"duplicate name {fields[0]!r}"
        if reason is not None:
            err.write(f"rates line {no}: {reason}\n")
            errors += 1
            continue
        rates[fields[0]] = int(fields[1])
    return rates, errors


# ---------------------------------------------------------------- 출력


def hmm(minutes: int) -> str:
    return f"{minutes // 60}:{minutes % 60:02d}"


def daily_totals(shifts: list[Shift]) -> dict[str, dict[str, int]]:
    """사람 → 날짜 → 일한 분."""
    totals: dict[str, dict[str, int]] = {}
    for s in shifts:
        days = totals.setdefault(s.name, {})
        days[s.date] = days.get(s.date, 0) + s.worked
    return totals


def format_daily(totals: dict[str, dict[str, int]]) -> list[str]:
    out: list[str] = []
    for name in sorted(totals):
        days = totals[name]
        for date in sorted(days):
            out.append(f"{name}\t{date}\t{hmm(days[date])}")
        out.append(f"{name}\ttotal\t{hmm(sum(days.values()))}")
    return out


def format_summary(totals: dict[str, dict[str, int]], rates: dict[str, int]) -> list[str]:
    out: list[str] = []
    all_worked = all_ot = all_pay = 0
    any_pay = False
    for name in sorted(totals):
        worked = ot = pay = 0
        rate = rates.get(name)
        for minutes in totals[name].values():
            over = max(0, minutes - REGULAR_LIMIT)
            worked += minutes
            ot += over
            if rate is not None:
                pay += ((minutes - over) * rate * 2 + over * rate * 3) // 120
        all_worked += worked
        all_ot += ot
        if rate is not None:
            all_pay += pay
            any_pay = True
        pay_s = str(pay) if rate is not None else "-"
        out.append(f"{name}\t{hmm(worked)}\t{hmm(ot)}\t{pay_s}")
    total_pay_s = str(all_pay) if any_pay else "-"
    out.append(f"*\t{hmm(all_worked)}\t{hmm(all_ot)}\t{total_pay_s}")
    return out


# ---------------------------------------------------------------- 진입점


def run(argv: list[str], out: TextIO, err: TextIO) -> int:
    try:
        opts = parse_args(argv)
        # 사용법 오류가 나면 표준 출력에 아무것도 쓰면 안 되므로, 두 파일을 먼저 연다.
        shift_lines = read_lines(opts.file)
        rate_lines = read_lines(opts.rates) if opts.rates is not None else None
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

    persons = set(opts.persons)
    selected = [
        s
        for s in shifts
        if (opts.date_from is None or s.date >= opts.date_from)
        and (opts.date_to is None or s.date <= opts.date_to)
        and (not persons or s.name in persons)
    ]
    if selected:
        totals = daily_totals(selected)
        lines = format_daily(totals) if opts.fmt == "daily" else format_summary(totals, rates)
        out.write("".join(line + "\n" for line in lines))
    return 1 if errors else 0


def main() -> int:
    return run(sys.argv[1:], sys.stdout, sys.stderr)


if __name__ == "__main__":
    sys.exit(main())
