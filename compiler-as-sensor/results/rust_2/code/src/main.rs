//! timesheet — 근무 기록 집계 CLI (SPEC.md 참고).

use std::collections::{BTreeMap, HashMap};
use std::io::{self, BufWriter, Write};
use std::process::ExitCode;

// ---------------------------------------------------------------- 공통 검증

/// 앞뒤의 스페이스·탭만 지운다.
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

/// `HH:MM` → 분. `allow_24` 이면 `24:00` 도 받는다(1440).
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

/// 숫자로만 된 정수. 앞의 0 허용, 아주 큰 수도 오버플로 없이 처리(포화).
fn parse_uint(s: &str) -> Option<u64> {
    if !all_digits(s) {
        return None;
    }
    let mut v: u64 = 0;
    for b in s.bytes() {
        v = v.saturating_mul(10).saturating_add((b - b'0') as u64);
    }
    Some(v)
}

fn fmt_hm(min: u64) -> String {
    format!("{}:{:02}", min / 60, min % 60)
}

/// 파일 내용을 (줄 번호, 줄) 목록으로. LF/CRLF 처리, 잘못된 UTF-8 은 대체 문자로.
fn split_lines(bytes: &[u8]) -> Vec<(usize, String)> {
    let bytes = bytes.strip_prefix(b"\xEF\xBB\xBF").unwrap_or(bytes);
    let mut parts: Vec<&[u8]> = bytes.split(|&b| b == b'\n').collect();
    if parts.last().is_some_and(|p| p.is_empty()) {
        parts.pop();
    }
    parts
        .into_iter()
        .enumerate()
        .map(|(i, p)| {
            let p = p.strip_suffix(b"\r").unwrap_or(p);
            (i + 1, String::from_utf8_lossy(p).into_owned())
        })
        .collect()
}

/// 건너뛸 줄(빈 줄·주석·첫 줄 머리글)인지.
fn skippable(lineno: usize, line: &str, header_prefix: &str) -> bool {
    let t = trim_ws(line);
    t.is_empty() || t.starts_with('#') || (lineno == 1 && t.starts_with(header_prefix))
}

// ---------------------------------------------------------------- 근무 기록

#[derive(Debug, Clone)]
struct Shift {
    date: String,
    name: String,
    start: u32,
    length: u32,
    worked: u32,
}

fn parse_shift(line: &str) -> Result<Shift, String> {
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
    let brk = match fields.get(4) {
        None | Some(&"") => 0,
        Some(s) => parse_uint(s).ok_or_else(|| format!("invalid break '{s}'"))?,
    };
    let length = match end.cmp(&start) {
        std::cmp::Ordering::Greater => end - start,
        std::cmp::Ordering::Less => 1440 - start + end,
        std::cmp::Ordering::Equal => return Err("zero-length shift".into()),
    };
    if brk >= length as u64 {
        return Err(format!("break {brk} not shorter than shift length {length}"));
    }
    Ok(Shift {
        date: date.to_string(),
        name: name.to_string(),
        start,
        length,
        worked: length - brk as u32,
    })
}

/// [시작, 끝) 분 구간과 그 근무의 줄 번호.
type Interval = (u32, u32, usize);

/// 파일 전체를 검증·겹침 판단. 받아들인 근무와 오류 메시지를 돌려준다.
fn load_shifts(bytes: &[u8]) -> (Vec<Shift>, Vec<String>) {
    let mut shifts = Vec::new();
    let mut errors = Vec::new();
    // (이름, 날짜) → 받아들인 [시작, 끝) 구간과 줄 번호
    let mut accepted: HashMap<(String, String), Vec<Interval>> = HashMap::new();
    for (n, line) in split_lines(bytes) {
        if skippable(n, &line, "date,") {
            continue;
        }
        let s = match parse_shift(&line) {
            Ok(s) => s,
            Err(e) => {
                errors.push(format!("line {n}: {e}"));
                continue;
            }
        };
        let (a, b) = (s.start, s.start + s.length);
        let list = accepted.entry((s.name.clone(), s.date.clone())).or_default();
        if let Some(&(_, _, other)) = list.iter().find(|&&(x, y, _)| a < y && x < b) {
            errors.push(format!("line {n}: overlaps line {other}"));
            continue;
        }
        list.push((a, b, n));
        shifts.push(s);
    }
    (shifts, errors)
}

// ---------------------------------------------------------------- 시급

fn load_rates(bytes: &[u8]) -> (HashMap<String, u64>, Vec<String>) {
    let mut rates = HashMap::new();
    let mut errors = Vec::new();
    let mut first_line: HashMap<String, usize> = HashMap::new();
    for (n, line) in split_lines(bytes) {
        if skippable(n, &line, "name,") {
            continue;
        }
        let fields: Vec<&str> = line.split(',').map(trim_ws).collect();
        let res: Result<(), String> = (|| {
            if fields.len() != 2 {
                return Err(format!("expected 2 fields, got {}", fields.len()));
            }
            let (name, rate) = (fields[0], fields[1]);
            if !valid_name(name) {
                return Err(format!("invalid name '{name}'"));
            }
            let r = parse_uint(rate)
                .filter(|r| (1..=1_000_000).contains(r))
                .ok_or_else(|| format!("invalid rate '{rate}'"))?;
            if let Some(prev) = first_line.get(name) {
                return Err(format!("duplicate name '{name}' (first on line {prev})"));
            }
            first_line.insert(name.to_string(), n);
            rates.insert(name.to_string(), r);
            Ok(())
        })();
        if let Err(e) = res {
            errors.push(format!("rates line {n}: {e}"));
        }
    }
    (rates, errors)
}

// ---------------------------------------------------------------- 인자

#[derive(Debug, PartialEq)]
enum Format {
    Daily,
    Summary,
}

#[derive(Debug)]
struct Args {
    from: Option<String>,
    to: Option<String>,
    persons: Vec<String>,
    rates: Option<String>,
    format: Format,
    file: String,
}

fn parse_args(argv: &[String]) -> Result<Args, String> {
    let mut from = None;
    let mut to = None;
    let mut persons = Vec::new();
    let mut rates = None;
    let mut format = None;
    let mut file = None;
    let mut i = 0;
    while i < argv.len() {
        let a = &argv[i];
        if file.is_some() {
            return Err(format!("unexpected argument after FILE: '{a}'"));
        }
        let is_opt = a.len() > 1 && a.starts_with('-');
        if !is_opt {
            file = Some(a.clone());
            i += 1;
            continue;
        }
        let known = ["--from", "--to", "--person", "--rates", "--format"];
        if !known.contains(&a.as_str()) {
            return Err(format!("unknown option '{a}'"));
        }
        let val = argv
            .get(i + 1)
            .ok_or_else(|| format!("option {a} requires a value"))?
            .clone();
        i += 2;
        let dup = || Err(format!("option {a} given more than once"));
        match a.as_str() {
            "--from" | "--to" => {
                if !valid_date(&val) {
                    return Err(format!("invalid date for {a}: '{val}'"));
                }
                let slot = if a == "--from" { &mut from } else { &mut to };
                if slot.is_some() {
                    return dup();
                }
                *slot = Some(val);
            }
            "--person" => {
                if !valid_name(&val) {
                    return Err(format!("invalid name for --person: '{val}'"));
                }
                persons.push(val);
            }
            "--rates" => {
                if rates.is_some() {
                    return dup();
                }
                rates = Some(val);
            }
            "--format" => {
                if format.is_some() {
                    return dup();
                }
                format = Some(match val.as_str() {
                    "daily" => Format::Daily,
                    "summary" => Format::Summary,
                    _ => return Err(format!("invalid --format '{val}' (daily|summary)")),
                });
            }
            _ => unreachable!(),
        }
    }
    Ok(Args {
        from,
        to,
        persons,
        rates,
        format: format.unwrap_or(Format::Daily),
        file: file.ok_or("missing FILE")?,
    })
}

// ---------------------------------------------------------------- 출력

/// 사람 → 날짜 → 일한 분 합.
type Totals = BTreeMap<String, BTreeMap<String, u64>>;

fn aggregate(shifts: &[Shift], args: &Args) -> Totals {
    let mut t: Totals = BTreeMap::new();
    for s in shifts {
        if args.from.as_ref().is_some_and(|f| s.date < *f)
            || args.to.as_ref().is_some_and(|x| s.date > *x)
            || (!args.persons.is_empty() && !args.persons.contains(&s.name))
        {
            continue;
        }
        *t.entry(s.name.clone())
            .or_default()
            .entry(s.date.clone())
            .or_default() += s.worked as u64;
    }
    t
}

fn render_daily(t: &Totals) -> String {
    let mut out = String::new();
    for (name, days) in t {
        let mut total = 0;
        for (date, m) in days {
            out += &format!("{name}\t{date}\t{}\n", fmt_hm(*m));
            total += m;
        }
        out += &format!("{name}\ttotal\t{}\n", fmt_hm(total));
    }
    out
}

fn render_summary(t: &Totals, rates: &HashMap<String, u64>) -> String {
    let mut out = String::new();
    if t.is_empty() {
        return out;
    }
    let (mut all_w, mut all_ot, mut all_pay, mut any_pay) = (0u64, 0u64, 0u128, false);
    for (name, days) in t {
        let rate = rates.get(name).copied();
        let (mut w, mut ot, mut pay) = (0u64, 0u64, 0u128);
        for &m in days.values() {
            let o = m.saturating_sub(480);
            w += m;
            ot += o;
            if let Some(r) = rate {
                let r = r as u128;
                pay += ((m - o) as u128 * r * 2 + o as u128 * r * 3) / 120;
            }
        }
        let pay_s = match rate {
            Some(_) => {
                any_pay = true;
                all_pay += pay;
                pay.to_string()
            }
            None => "-".to_string(),
        };
        out += &format!("{name}\t{}\t{}\t{pay_s}\n", fmt_hm(w), fmt_hm(ot));
        all_w += w;
        all_ot += ot;
    }
    let pay_s = if any_pay { all_pay.to_string() } else { "-".into() };
    out += &format!("*\t{}\t{}\t{pay_s}\n", fmt_hm(all_w), fmt_hm(all_ot));
    out
}

// ---------------------------------------------------------------- main

fn main() -> ExitCode {
    let argv: Vec<String> = std::env::args().skip(1).collect();
    let args = match parse_args(&argv) {
        Ok(a) => a,
        Err(e) => {
            eprintln!("timesheet: {e}");
            eprintln!("usage: timesheet [--from DATE] [--to DATE] [--person NAME]... [--rates RATES_FILE] [--format daily|summary] FILE");
            return ExitCode::from(2);
        }
    };
    let data = match std::fs::read(&args.file) {
        Ok(d) => d,
        Err(e) => {
            eprintln!("timesheet: cannot open '{}': {e}", args.file);
            return ExitCode::from(2);
        }
    };
    let rates_data = match &args.rates {
        None => None,
        Some(p) => match std::fs::read(p) {
            Ok(d) => Some(d),
            Err(e) => {
                eprintln!("timesheet: cannot open '{p}': {e}");
                return ExitCode::from(2);
            }
        },
    };

    let (shifts, mut errors) = load_shifts(&data);
    let rates = match &rates_data {
        Some(d) => {
            let (r, e) = load_rates(d);
            errors.extend(e);
            r
        }
        None => HashMap::new(),
    };

    let totals = aggregate(&shifts, &args);
    let out = match args.format {
        Format::Daily => render_daily(&totals),
        Format::Summary => render_summary(&totals, &rates),
    };

    let stderr = io::stderr();
    let mut err = stderr.lock();
    for e in &errors {
        let _ = writeln!(err, "{e}");
    }
    let mut stdout = BufWriter::new(io::stdout().lock());
    let _ = stdout.write_all(out.as_bytes());
    let _ = stdout.flush();

    if errors.is_empty() {
        ExitCode::SUCCESS
    } else {
        ExitCode::from(1)
    }
}

// ---------------------------------------------------------------- 테스트

#[cfg(test)]
mod tests {
    use super::*;

    const SAMPLE: &str = "date,name,start,end,break\n\
2026-03-02,Kim,09:00,18:00,60\n\
2026-03-02, Lee ,22:00,02:00\n\
2026-03-03,Kim,09:00,12:30\n\
2026-03-03,Kim,12:00,13:00\n\
2026-03-04,Lee,10:00,10:00\n";

    fn args(v: &[&str]) -> Result<Args, String> {
        parse_args(&v.iter().map(|s| s.to_string()).collect::<Vec<_>>())
    }

    #[test]
    fn spec_example_daily() {
        let (shifts, errs) = load_shifts(SAMPLE.as_bytes());
        assert_eq!(errs.len(), 2);
        assert!(errs[0].starts_with("line 5:"));
        assert!(errs[1].starts_with("line 6:"));
        let a = args(&["f"]).unwrap();
        assert_eq!(
            render_daily(&aggregate(&shifts, &a)),
            "Kim\t2026-03-02\t8:00\nKim\t2026-03-03\t3:30\nKim\ttotal\t11:30\n\
Lee\t2026-03-02\t4:00\nLee\ttotal\t4:00\n"
        );
    }

    #[test]
    fn spec_example_summary() {
        let (shifts, _) = load_shifts(SAMPLE.as_bytes());
        let (rates, errs) = load_rates(b"name,rate\r\nKim,12000\r\n");
        assert!(errs.is_empty());
        let a = args(&["--format", "summary", "f"]).unwrap();
        assert_eq!(
            render_summary(&aggregate(&shifts, &a), &rates),
            "Kim\t11:30\t0:00\t138000\nLee\t4:00\t0:00\t-\n*\t15:30\t0:00\t138000\n"
        );
    }

    #[test]
    fn overtime_and_pay() {
        // 10시간 근무 → 초과 120분. (480*1000*2 + 120*1000*3)/120 = 11000
        let (shifts, _) = load_shifts(b"2026-01-01,A,08:00,18:00\n");
        let a = args(&["f"]).unwrap();
        let mut r = HashMap::new();
        r.insert("A".to_string(), 1000);
        assert_eq!(
            render_summary(&aggregate(&shifts, &a), &r),
            "A\t10:00\t2:00\t11000\n*\t10:00\t2:00\t11000\n"
        );
    }

    #[test]
    fn field_validation() {
        assert!(parse_shift("2026-13-01,A,09:00,10:00").is_err());
        assert!(parse_shift("2026-1-01,A,09:00,10:00").is_err());
        assert!(parse_shift("2026-01-01,A_b,09:00,10:00").is_err());
        assert!(parse_shift("2026-01-01,,09:00,10:00").is_err());
        assert!(parse_shift("2026-01-01,A,24:00,10:00").is_err());
        assert!(parse_shift("2026-01-01,A,9:00,10:00").is_err());
        assert!(parse_shift("2026-01-01,A,09:00,10:00,+5").is_err());
        assert!(parse_shift("2026-01-01,A,09:00,10:00,60").is_err());
        assert!(parse_shift("2026-01-01,A,09:00,10:00,1,2").is_err());
        assert_eq!(parse_shift("2026-01-01,A,09:00,24:00,010").unwrap().worked, 890);
        assert_eq!(parse_shift("2026-01-01,A b,09:00,10:00,").unwrap().worked, 60);
        assert_eq!(parse_shift("2026-02-31,A,00:00,24:00").unwrap().worked, 1440);
    }

    #[test]
    fn overlap_rules() {
        let input = "2026-01-01,A,22:00,02:00\n\
2026-01-02,A,01:00,03:00\n\
2026-01-01,A,02:00,22:00\n\
2026-01-01,A,23:00,23:30\n\
2026-01-01,B,23:00,23:30\n";
        let (shifts, errs) = load_shifts(input.as_bytes());
        assert_eq!(shifts.len(), 4);
        assert_eq!(errs, vec!["line 4: overlaps line 1".to_string()]);
    }

    #[test]
    fn header_only_on_first_line() {
        let (s, e) = load_shifts(b"\ndate,x\n");
        assert!(s.is_empty());
        assert_eq!(e.len(), 1);
        let (_, e) = load_shifts(b"  date,whatever\n  # c\n\t\n");
        assert!(e.is_empty());
    }

    #[test]
    fn rates_rules() {
        let (r, e) = load_rates(b"A,0\nA,5\nA,6\nB,1000001\nC,0001000000\nD\n");
        assert_eq!(r.get("A"), Some(&5));
        assert_eq!(r.get("C"), Some(&1_000_000));
        let lines: Vec<_> = e.iter().map(|s| s.split(':').next().unwrap()).collect();
        assert_eq!(lines, vec!["rates line 1", "rates line 3", "rates line 4", "rates line 6"]);
    }

    #[test]
    fn arg_errors() {
        assert!(args(&[]).is_err());
        assert!(args(&["--from"]).is_err());
        assert!(args(&["--bogus", "f"]).is_err());
        assert!(args(&["--from", "2026-1-1", "f"]).is_err());
        assert!(args(&["--person", "a_b", "f"]).is_err());
        assert!(args(&["--person", " A", "f"]).is_ok()); // 공백도 이름 문자
        assert!(args(&["--format", "x", "f"]).is_err());
        assert!(args(&["--to", "2026-01-01", "--to", "2026-01-02", "f"]).is_err());
        assert!(args(&["f", "g"]).is_err());
        assert!(args(&["f", "--format", "daily"]).is_err());
        let a = args(&["--person", "A", "--person", "A", "--to", "2026-01-01", "--from", "2026-02-01", "f"]).unwrap();
        assert_eq!(a.persons.len(), 2);
    }

    #[test]
    fn filters() {
        let (shifts, _) = load_shifts(b"2026-01-01,A,09:00,10:00\n2026-01-02,A,09:00,10:00\n2026-01-02,B,09:00,10:00\n");
        let a = args(&["--from", "2026-01-02", "--person", "A", "f"]).unwrap();
        assert_eq!(render_daily(&aggregate(&shifts, &a)), "A\t2026-01-02\t1:00\nA\ttotal\t1:00\n");
        let a = args(&["--from", "2026-02-01", "--to", "2026-01-01", "--format", "summary", "f"]).unwrap();
        assert_eq!(render_summary(&aggregate(&shifts, &a), &HashMap::new()), "");
    }
}
