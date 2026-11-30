//! timesheet — 근무 기록 집계 CLI (SPEC.md 참고)

use std::collections::{BTreeMap, HashMap};
use std::io::{self, Write};
use std::process::ExitCode;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum Format {
    Daily,
    Summary,
}

#[derive(Debug)]
struct Options {
    from: Option<String>,
    to: Option<String>,
    persons: Vec<String>,
    rates: Option<String>,
    format: Format,
    file: String,
}

/// 받아들인 근무 한 건.
#[derive(Debug, Clone)]
struct Shift {
    date: String,
    name: String,
    start: u32,
    len: u32,
    worked: u32,
    line: usize,
}

// ---------- 공통 검사 ----------

fn trim_ws(s: &str) -> &str {
    s.trim_matches(|c| c == ' ' || c == '\t')
}

fn all_digits(s: &str) -> bool {
    !s.is_empty() && s.bytes().all(|b| b.is_ascii_digit())
}

fn valid_date(s: &str) -> bool {
    let b = s.as_bytes();
    if b.len() != 10 || b[4] != b'-' || b[7] != b'-' {
        return false;
    }
    if !all_digits(&s[0..4]) || !all_digits(&s[5..7]) || !all_digits(&s[8..10]) {
        return false;
    }
    let m: u32 = s[5..7].parse().unwrap();
    let d: u32 = s[8..10].parse().unwrap();
    (1..=12).contains(&m) && (1..=31).contains(&d)
}

fn valid_name(s: &str) -> bool {
    !s.is_empty()
        && s
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b == b' ' || b == b'-' || b == b'.')
}

/// `HH:MM` → 분. `allow_24` 면 `24:00` 도 허용(1440).
fn parse_time(s: &str, allow_24: bool) -> Option<u32> {
    let b = s.as_bytes();
    if b.len() != 5 || b[2] != b':' || !all_digits(&s[0..2]) || !all_digits(&s[3..5]) {
        return None;
    }
    let h: u32 = s[0..2].parse().ok()?;
    let m: u32 = s[3..5].parse().ok()?;
    if h <= 23 && m <= 59 {
        Some(h * 60 + m)
    } else if allow_24 && h == 24 && m == 0 {
        Some(1440)
    } else {
        None
    }
}

/// 숫자만으로 된 문자열을 값으로. 너무 크면 u64::MAX 로 포화.
fn parse_digits_saturating(s: &str) -> Option<u64> {
    if !all_digits(s) {
        return None;
    }
    let mut v: u64 = 0;
    for b in s.bytes() {
        v = v.saturating_mul(10).saturating_add(u64::from(b - b'0'));
    }
    Some(v)
}

fn fmt_hm(min: u64) -> String {
    format!("{}:{:02}", min / 60, min % 60)
}

/// 바이트를 물리적 줄로 나눈다. (줄 번호, 내용 또는 UTF-8 오류)
fn split_lines(data: &[u8]) -> Vec<(usize, Result<&str, ()>)> {
    let data = data.strip_prefix(b"\xEF\xBB\xBF").unwrap_or(data);
    let mut parts: Vec<&[u8]> = data.split(|&b| b == b'\n').collect();
    // 마지막 줄바꿈 뒤의 빈 조각은 줄이 아니다.
    if parts.last().is_some_and(|p| p.is_empty()) {
        parts.pop();
    }
    parts
        .into_iter()
        .enumerate()
        .map(|(i, p)| {
            let p = p.strip_suffix(b"\r").unwrap_or(p);
            (i + 1, std::str::from_utf8(p).map_err(|_| ()))
        })
        .collect()
}

// ---------- 근무 기록 파일 ----------

fn parse_shift_line(line: &str, n: usize) -> Result<Shift, String> {
    let fields: Vec<&str> = line.split(',').map(trim_ws).collect();
    if fields.len() != 4 && fields.len() != 5 {
        return Err(format!("expected 4 or 5 fields, got {}", fields.len()));
    }
    let date = fields[0];
    if !valid_date(date) {
        return Err(format!("invalid date '{date}'"));
    }
    let name = fields[1];
    if !valid_name(name) {
        return Err(format!("invalid name '{name}'"));
    }
    let start = parse_time(fields[2], false).ok_or_else(|| format!("invalid start '{}'", fields[2]))?;
    let end = parse_time(fields[3], true).ok_or_else(|| format!("invalid end '{}'", fields[3]))?;
    let brk: u64 = match fields.get(4) {
        None | Some(&"") => 0,
        Some(b) => parse_digits_saturating(b).ok_or_else(|| format!("invalid break '{b}'"))?,
    };
    let len = if end > start {
        end - start
    } else if end < start {
        1440 - start + end
    } else {
        return Err("zero-length shift".into());
    };
    if brk >= u64::from(len) {
        return Err(format!("break {brk} not shorter than shift length {len}"));
    }
    Ok(Shift {
        date: date.to_string(),
        name: name.to_string(),
        start,
        len,
        worked: len - brk as u32,
        line: n,
    })
}

fn parse_timesheet(data: &[u8], errors: &mut Vec<String>) -> Vec<Shift> {
    let mut accepted: Vec<Shift> = Vec::new();
    // (name, date) → 받아들인 근무들의 인덱스
    let mut by_key: HashMap<(String, String), Vec<usize>> = HashMap::new();
    for (n, line) in split_lines(data) {
        let Ok(line) = line else {
            errors.push(format!("line {n}: invalid UTF-8"));
            continue;
        };
        let t = trim_ws(line);
        if t.is_empty() || t.starts_with('#') || (n == 1 && t.starts_with("date,")) {
            continue;
        }
        let shift = match parse_shift_line(line, n) {
            Ok(s) => s,
            Err(e) => {
                errors.push(format!("line {n}: {e}"));
                continue;
            }
        };
        let key = (shift.name.clone(), shift.date.clone());
        let list = by_key.entry(key).or_default();
        let (s1, e1) = (shift.start, shift.start + shift.len);
        if let Some(&o) = list.iter().find(|&&i| {
            let a = &accepted[i];
            s1 < a.start + a.len && a.start < e1
        }) {
            errors.push(format!("line {n}: overlaps line {}", accepted[o].line));
            continue;
        }
        list.push(accepted.len());
        accepted.push(shift);
    }
    accepted
}

// ---------- 시급 파일 ----------

fn parse_rates(data: &[u8], errors: &mut Vec<String>) -> HashMap<String, u64> {
    let mut rates = HashMap::new();
    for (n, line) in split_lines(data) {
        let Ok(line) = line else {
            errors.push(format!("rates line {n}: invalid UTF-8"));
            continue;
        };
        let t = trim_ws(line);
        if t.is_empty() || t.starts_with('#') || (n == 1 && t.starts_with("name,")) {
            continue;
        }
        let fields: Vec<&str> = line.split(',').map(trim_ws).collect();
        let res = (|| {
            if fields.len() != 2 {
                return Err(format!("expected 2 fields, got {}", fields.len()));
            }
            let name = fields[0];
            if !valid_name(name) {
                return Err(format!("invalid name '{name}'"));
            }
            let rate = parse_digits_saturating(fields[1])
                .filter(|r| (1..=1_000_000).contains(r))
                .ok_or_else(|| format!("invalid rate '{}'", fields[1]))?;
            if rates.contains_key(name) {
                return Err(format!("duplicate name '{name}'"));
            }
            Ok((name.to_string(), rate))
        })();
        match res {
            Ok((name, rate)) => {
                rates.insert(name, rate);
            }
            Err(e) => errors.push(format!("rates line {n}: {e}")),
        }
    }
    rates
}

// ---------- 인자 ----------

fn parse_args(args: &[String]) -> Result<Options, String> {
    let mut from = None;
    let mut to = None;
    let mut persons = Vec::new();
    let mut rates = None;
    let mut format = None;
    let mut file = None;
    let mut i = 0;
    while i < args.len() {
        let a = &args[i];
        if file.is_some() {
            return Err(format!("unexpected argument after FILE: '{a}'"));
        }
        let is_opt = matches!(a.as_str(), "--from" | "--to" | "--person" | "--rates" | "--format");
        if !is_opt {
            if a.starts_with('-') && a.len() > 1 {
                return Err(format!("unknown option '{a}'"));
            }
            file = Some(a.clone());
            i += 1;
            continue;
        }
        let v = args.get(i + 1).ok_or_else(|| format!("option {a} needs a value"))?.clone();
        i += 2;
        let dup = || format!("option {a} given more than once");
        match a.as_str() {
            "--from" | "--to" => {
                if !valid_date(&v) {
                    return Err(format!("invalid date for {a}: '{v}'"));
                }
                let slot = if a == "--from" { &mut from } else { &mut to };
                if slot.is_some() {
                    return Err(dup());
                }
                *slot = Some(v);
            }
            "--person" => {
                if !valid_name(&v) {
                    return Err(format!("invalid name for --person: '{v}'"));
                }
                persons.push(v);
            }
            "--rates" => {
                if rates.is_some() {
                    return Err(dup());
                }
                rates = Some(v);
            }
            "--format" => {
                if format.is_some() {
                    return Err(dup());
                }
                format = Some(match v.as_str() {
                    "daily" => Format::Daily,
                    "summary" => Format::Summary,
                    _ => return Err(format!("invalid format '{v}' (daily|summary)")),
                });
            }
            _ => unreachable!(),
        }
    }
    Ok(Options {
        from,
        to,
        persons,
        rates,
        format: format.unwrap_or(Format::Daily),
        file: file.ok_or("missing FILE")?,
    })
}

// ---------- 출력 ----------

/// 사람 → 날짜 → 일한 분
type Totals = BTreeMap<String, BTreeMap<String, u64>>;

fn aggregate(shifts: &[Shift], opts: &Options) -> Totals {
    let mut t: Totals = BTreeMap::new();
    for s in shifts {
        if opts.from.as_deref().is_some_and(|f| s.date.as_str() < f)
            || opts.to.as_deref().is_some_and(|to| s.date.as_str() > to)
            || (!opts.persons.is_empty() && !opts.persons.contains(&s.name))
        {
            continue;
        }
        *t.entry(s.name.clone()).or_default().entry(s.date.clone()).or_default() +=
            u64::from(s.worked);
    }
    t
}

fn render(totals: &Totals, format: Format, rates: &HashMap<String, u64>) -> String {
    let mut out = String::new();
    if totals.is_empty() {
        return out;
    }
    match format {
        Format::Daily => {
            for (name, days) in totals {
                let mut total = 0;
                for (date, m) in days {
                    out += &format!("{name}\t{date}\t{}\n", fmt_hm(*m));
                    total += m;
                }
                out += &format!("{name}\ttotal\t{}\n", fmt_hm(total));
            }
        }
        Format::Summary => {
            let (mut tw, mut to, mut tp, mut any_pay) = (0u64, 0u64, 0u64, false);
            for (name, days) in totals {
                let rate = rates.get(name).copied();
                let (mut w, mut o, mut p) = (0u64, 0u64, 0u64);
                for &m in days.values() {
                    let ot = m.saturating_sub(480);
                    w += m;
                    o += ot;
                    if let Some(r) = rate {
                        p += ((m - ot) * r * 2 + ot * r * 3) / 120;
                    }
                }
                let pay = match rate {
                    Some(_) => {
                        any_pay = true;
                        tp += p;
                        p.to_string()
                    }
                    None => "-".to_string(),
                };
                tw += w;
                to += o;
                out += &format!("{name}\t{}\t{}\t{pay}\n", fmt_hm(w), fmt_hm(o));
            }
            let tp = if any_pay { tp.to_string() } else { "-".to_string() };
            out += &format!("*\t{}\t{}\t{tp}\n", fmt_hm(tw), fmt_hm(to));
        }
    }
    out
}

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let opts = match parse_args(&args) {
        Ok(o) => o,
        Err(e) => {
            eprintln!("timesheet: {e}");
            eprintln!(
                "usage: timesheet [--from DATE] [--to DATE] [--person NAME]... [--rates RATES_FILE] [--format daily|summary] FILE"
            );
            return ExitCode::from(2);
        }
    };
    let data = match std::fs::read(&opts.file) {
        Ok(d) => d,
        Err(e) => {
            eprintln!("timesheet: cannot read '{}': {e}", opts.file);
            return ExitCode::from(2);
        }
    };
    let rates_data = match &opts.rates {
        None => None,
        Some(p) => match std::fs::read(p) {
            Ok(d) => Some(d),
            Err(e) => {
                eprintln!("timesheet: cannot read rates file '{p}': {e}");
                return ExitCode::from(2);
            }
        },
    };

    let mut errors = Vec::new();
    let shifts = parse_timesheet(&data, &mut errors);
    let rates = rates_data
        .map(|d| parse_rates(&d, &mut errors))
        .unwrap_or_default();

    let out = render(&aggregate(&shifts, &opts), opts.format, &rates);
    let mut stdout = io::stdout().lock();
    let _ = stdout.write_all(out.as_bytes());
    let _ = stdout.flush();
    let mut stderr = io::stderr().lock();
    for e in &errors {
        let _ = writeln!(stderr, "{e}");
    }
    if errors.is_empty() { ExitCode::SUCCESS } else { ExitCode::from(1) }
}

#[cfg(test)]
mod tests {
    use super::*;

    const SAMPLE: &str = "date,name,start,end,break\n\
2026-03-02,Kim,09:00,18:00,60\n\
2026-03-02, Lee ,22:00,02:00\n\
2026-03-03,Kim,09:00,12:30\n\
2026-03-03,Kim,12:00,13:00\n\
2026-03-04,Lee,10:00,10:00\n";

    fn opts(extra: &[&str]) -> Options {
        let mut a: Vec<String> = extra.iter().map(|s| s.to_string()).collect();
        a.push("f".into());
        parse_args(&a).unwrap()
    }

    fn run(input: &str, o: &Options, rates: &str) -> (String, Vec<String>) {
        let mut errs = Vec::new();
        let shifts = parse_timesheet(input.as_bytes(), &mut errs);
        let r = parse_rates(rates.as_bytes(), &mut errs);
        (render(&aggregate(&shifts, o), o.format, &r), errs)
    }

    #[test]
    fn spec_example_daily() {
        let (out, errs) = run(SAMPLE, &opts(&[]), "");
        assert_eq!(
            out,
            "Kim\t2026-03-02\t8:00\nKim\t2026-03-03\t3:30\nKim\ttotal\t11:30\n\
Lee\t2026-03-02\t4:00\nLee\ttotal\t4:00\n"
        );
        assert_eq!(errs, vec!["line 5: overlaps line 4", "line 6: zero-length shift"]);
    }

    #[test]
    fn spec_example_summary() {
        let (out, _) = run(SAMPLE, &opts(&["--format", "summary"]), "name,rate\nKim,12000\n");
        assert_eq!(
            out,
            "Kim\t11:30\t0:00\t138000\nLee\t4:00\t0:00\t-\n*\t15:30\t0:00\t138000\n"
        );
    }

    #[test]
    fn overtime_and_pay() {
        // 10시간 → 초과 2시간. (480*1000*2 + 120*1000*3)/120 = 11000
        let (out, _) = run(
            "2026-01-01,A,08:00,18:00\n",
            &opts(&["--format", "summary"]),
            "A,1000\n",
        );
        assert_eq!(out, "A\t10:00\t2:00\t11000\n*\t10:00\t2:00\t11000\n");
    }

    #[test]
    fn pay_floor_per_day_and_no_rates() {
        // 1분 × 7원 → 14/120 = 0 (내림)
        let (out, _) = run(
            "2026-01-01,A,08:00,08:01\n2026-01-02,A,08:00,08:01\n",
            &opts(&["--format", "summary"]),
            "A,7\n",
        );
        assert_eq!(out, "A\t0:02\t0:00\t0\n*\t0:02\t0:00\t0\n");
        let (out, _) = run("2026-01-01,A,08:00,09:00\n", &opts(&["--format", "summary"]), "");
        assert_eq!(out, "A\t1:00\t0:00\t-\n*\t1:00\t0:00\t-\n");
    }

    #[test]
    fn field_validation() {
        let input = "\
2026-13-01,A,08:00,09:00
2026-01-01,a_b,08:00,09:00
2026-01-01,A,8:00,09:00
2026-01-01,A,08:00,24:01
2026-01-01,A,08:00,09:00,-1
2026-01-01,A,08:00,09:00,60
2026-01-01,A,08:00
date,A,08:00,09:00
2026-01-02,A,08:00,24:00,010
2026-01-03,A,08:00,09:00,
  # comment
\t
";
        let (out, errs) = run(input, &opts(&[]), "");
        let nums: Vec<&str> = errs.iter().map(|e| e.split(':').next().unwrap()).collect();
        assert_eq!(
            nums,
            ["line 1", "line 2", "line 3", "line 4", "line 5", "line 6", "line 7", "line 8"]
        );
        assert_eq!(out, "A\t2026-01-02\t15:50\nA\t2026-01-03\t1:00\nA\ttotal\t16:50\n");
    }

    #[test]
    fn overlap_rules() {
        let input = "\
2026-01-01,A,22:00,02:00
2026-01-02,A,01:00,03:00
2026-01-01,A,02:00,20:00
2026-01-01,A,23:00,23:30
2026-01-01,A,21:00,22:00
2026-01-01,A,20:00,21:00
";
        let (_, errs) = run(input, &opts(&[]), "");
        assert_eq!(errs, vec!["line 4: overlaps line 1"]);
    }

    #[test]
    fn filters_and_crlf() {
        let input = "2026-01-01,A,08:00,09:00\r\n2026-01-02,B,08:00,09:00\r\n2026-01-03,A,08:00,09:00\r\n";
        let (out, errs) = run(input, &opts(&["--from", "2026-01-02", "--person", "A", "--person", "A"]), "");
        assert!(errs.is_empty());
        assert_eq!(out, "A\t2026-01-03\t1:00\nA\ttotal\t1:00\n");
        let (out, _) = run(input, &opts(&["--from", "2026-01-03", "--to", "2026-01-01"]), "");
        assert_eq!(out, "");
    }

    #[test]
    fn rates_validation() {
        let mut errs = Vec::new();
        let r = parse_rates(
            b"name,rate\nA,0\nB,1000001\nC,0001000000\nC,5\nD,1,2\nE,x\n",
            &mut errs,
        );
        assert_eq!(r.get("C"), Some(&1_000_000));
        assert_eq!(r.len(), 1);
        assert_eq!(errs.len(), 5);
    }

    #[test]
    fn arg_errors() {
        let bad: &[&[&str]] = &[
            &[],
            &["--from"],
            &["--from", "2026-1-01", "f"],
            &["--format", "weekly", "f"],
            &["--rates", "a", "--rates", "b", "f"],
            &["--bogus", "f"],
            &["f", "g"],
            &["f", "--from", "2026-01-01"],
            &["--person", "Kim_", "f"],
        ];
        for b in bad {
            let a: Vec<String> = b.iter().map(|s| s.to_string()).collect();
            assert!(parse_args(&a).is_err(), "{b:?}");
        }
    }
}
