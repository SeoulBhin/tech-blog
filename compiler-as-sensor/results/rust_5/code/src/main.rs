//! timesheet — 근무 기록 집계 CLI (SPEC.md 참고)

use std::collections::{BTreeMap, HashMap};
use std::io::{self, Write};
use std::process::ExitCode;

#[derive(Debug, PartialEq, Eq, Clone, Copy)]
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

/// 공백 = 스페이스와 탭만.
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
    let (y, m, d) = (&s[0..4], &s[5..7], &s[8..10]);
    if !all_digits(y) || !all_digits(m) || !all_digits(d) {
        return false;
    }
    let m: u32 = m.parse().unwrap();
    let d: u32 = d.parse().unwrap();
    (1..=12).contains(&m) && (1..=31).contains(&d)
}

fn valid_name(s: &str) -> bool {
    !s.is_empty()
        && s
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b == b' ' || b == b'-' || b == b'.')
}

/// `HH:MM` → 분. allow_24 이면 `24:00` 허용(1440).
fn parse_time(s: &str, allow_24: bool) -> Option<u32> {
    let b = s.as_bytes();
    if b.len() != 5 || b[2] != b':' {
        return None;
    }
    let (h, m) = (&s[0..2], &s[3..5]);
    if !all_digits(h) || !all_digits(m) {
        return None;
    }
    let h: u32 = h.parse().unwrap();
    let m: u32 = m.parse().unwrap();
    if h <= 23 && m <= 59 {
        Some(h * 60 + m)
    } else if allow_24 && h == 24 && m == 0 {
        Some(1440)
    } else {
        None
    }
}

fn fmt_hm(min: u64) -> String {
    format!("{}:{:02}", min / 60, min % 60)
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
            return Err(format!("unexpected argument after FILE: {a}"));
        }
        let is_opt = a.len() > 1 && a.starts_with('-');
        if !is_opt {
            file = Some(a.clone());
            i += 1;
            continue;
        }
        let name = a.as_str();
        if !matches!(name, "--from" | "--to" | "--person" | "--rates" | "--format") {
            return Err(format!("unknown option: {a}"));
        }
        let val = argv
            .get(i + 1)
            .ok_or_else(|| format!("option {name} requires a value"))?
            .clone();
        i += 2;
        let dup = || Err(format!("option {name} given more than once"));
        match name {
            "--from" | "--to" => {
                if !valid_date(&val) {
                    return Err(format!("invalid date for {name}: {val}"));
                }
                let slot = if name == "--from" { &mut from } else { &mut to };
                if slot.is_some() {
                    return dup();
                }
                *slot = Some(val);
            }
            "--person" => {
                if !valid_name(&val) {
                    return Err(format!("invalid name for --person: {val:?}"));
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
                let f = match val.as_str() {
                    "daily" => Format::Daily,
                    "summary" => Format::Summary,
                    _ => return Err(format!("invalid --format: {val}")),
                };
                if format.is_some() {
                    return dup();
                }
                format = Some(f);
            }
            _ => unreachable!(),
        }
    }
    let file = file.ok_or_else(|| "missing FILE".to_string())?;
    Ok(Args {
        from,
        to,
        persons,
        rates,
        format: format.unwrap_or(Format::Daily),
        file,
    })
}

/// 파일 내용을 (줄 번호, 줄) 로 나눈다. 줄 끝 LF/CRLF. UTF-8 이 아닌 줄은 Err.
fn split_lines(bytes: &[u8]) -> Vec<(usize, Result<String, ()>)> {
    let bytes = bytes.strip_prefix(b"\xEF\xBB\xBF").unwrap_or(bytes);
    if bytes.is_empty() {
        return Vec::new();
    }
    let mut parts: Vec<&[u8]> = bytes.split(|&b| b == b'\n').collect();
    if parts.last().is_some_and(|p| p.is_empty()) {
        parts.pop();
    }
    parts
        .into_iter()
        .enumerate()
        .map(|(i, p)| {
            let p = p.strip_suffix(b"\r").unwrap_or(p);
            (i + 1, String::from_utf8(p.to_vec()).map_err(|_| ()))
        })
        .collect()
}

#[derive(Debug, Clone)]
struct Shift {
    date: String,
    name: String,
    start: u32,
    len: u32,
    worked: u32,
}

fn parse_shift(line: &str) -> Result<Shift, String> {
    let fields: Vec<&str> = line.split(',').map(trim_ws).collect();
    if fields.len() != 4 && fields.len() != 5 {
        return Err(format!("expected 4 or 5 fields, got {}", fields.len()));
    }
    let date = fields[0];
    if !valid_date(date) {
        return Err(format!("invalid date: {date:?}"));
    }
    let name = fields[1];
    if !valid_name(name) {
        return Err(format!("invalid name: {name:?}"));
    }
    let start =
        parse_time(fields[2], false).ok_or_else(|| format!("invalid start: {:?}", fields[2]))?;
    let end =
        parse_time(fields[3], true).ok_or_else(|| format!("invalid end: {:?}", fields[3]))?;
    let brk: u64 = match fields.get(4) {
        None | Some(&"") => 0,
        Some(b) => {
            if !all_digits(b) {
                return Err(format!("invalid break: {b:?}"));
            }
            // 너무 큰 값은 어차피 근무 길이 이상이므로 오류.
            b.parse::<u64>().unwrap_or(u64::MAX)
        }
    };
    let len = match end.cmp(&start) {
        std::cmp::Ordering::Greater => end - start,
        std::cmp::Ordering::Less => 1440 - start + end,
        std::cmp::Ordering::Equal => return Err("zero-length shift".to_string()),
    };
    if brk >= len as u64 {
        return Err(format!("break {brk} not shorter than shift length {len}"));
    }
    Ok(Shift {
        date: date.to_string(),
        name: name.to_string(),
        start,
        len,
        worked: len - brk as u32,
    })
}

/// (시작분, 끝분, 줄 번호)
type Span = (u32, u32, usize);

/// 근무 기록 파일을 검증·겹침 검사해 받아들인 근무 목록을 돌려준다.
fn load_shifts(bytes: &[u8], errors: &mut Vec<String>) -> Vec<Shift> {
    let mut accepted: Vec<Shift> = Vec::new();
    // (name, date) → [(start, end, line)]
    let mut spans: HashMap<(String, String), Vec<Span>> = HashMap::new();
    for (n, line) in split_lines(bytes) {
        let line = match line {
            Ok(l) => l,
            Err(()) => {
                errors.push(format!("line {n}: invalid UTF-8"));
                continue;
            }
        };
        let t = trim_ws(&line);
        if t.is_empty() || t.starts_with('#') || (n == 1 && t.starts_with("date,")) {
            continue;
        }
        let s = match parse_shift(&line) {
            Ok(s) => s,
            Err(e) => {
                errors.push(format!("line {n}: {e}"));
                continue;
            }
        };
        let (a, b) = (s.start, s.start + s.len);
        let list = spans.entry((s.name.clone(), s.date.clone())).or_default();
        if let Some(&(_, _, other)) = list.iter().find(|&&(x, y, _)| a < y && x < b) {
            errors.push(format!("line {n}: overlaps line {other}"));
            continue;
        }
        list.push((a, b, n));
        accepted.push(s);
    }
    accepted
}

fn load_rates(bytes: &[u8], errors: &mut Vec<String>) -> HashMap<String, u64> {
    let mut rates = HashMap::new();
    let mut seen_line: HashMap<String, usize> = HashMap::new();
    for (n, line) in split_lines(bytes) {
        let line = match line {
            Ok(l) => l,
            Err(()) => {
                errors.push(format!("rates line {n}: invalid UTF-8"));
                continue;
            }
        };
        let t = trim_ws(&line);
        if t.is_empty() || t.starts_with('#') || (n == 1 && t.starts_with("name,")) {
            continue;
        }
        let fields: Vec<&str> = line.split(',').map(trim_ws).collect();
        if fields.len() != 2 {
            errors.push(format!("rates line {n}: expected 2 fields, got {}", fields.len()));
            continue;
        }
        let (name, rate) = (fields[0], fields[1]);
        if !valid_name(name) {
            errors.push(format!("rates line {n}: invalid name: {name:?}"));
            continue;
        }
        let r = if all_digits(rate) {
            rate.parse::<u64>().ok().filter(|r| (1..=1_000_000).contains(r))
        } else {
            None
        };
        let Some(r) = r else {
            errors.push(format!("rates line {n}: invalid rate: {rate:?}"));
            continue;
        };
        if let Some(prev) = seen_line.get(name) {
            errors.push(format!("rates line {n}: duplicate name {name:?} (first on line {prev})"));
            continue;
        }
        seen_line.insert(name.to_string(), n);
        rates.insert(name.to_string(), r);
    }
    rates
}

/// name → date → 일한 분.
type Totals = BTreeMap<String, BTreeMap<String, u64>>;

fn aggregate(shifts: &[Shift], args: &Args) -> Totals {
    let mut totals: Totals = BTreeMap::new();
    for s in shifts {
        if args.from.as_ref().is_some_and(|f| s.date < *f)
            || args.to.as_ref().is_some_and(|t| s.date > *t)
            || (!args.persons.is_empty() && !args.persons.contains(&s.name))
        {
            continue;
        }
        *totals
            .entry(s.name.clone())
            .or_default()
            .entry(s.date.clone())
            .or_default() += s.worked as u64;
    }
    totals
}

fn render_daily(totals: &Totals) -> String {
    let mut out = String::new();
    for (name, days) in totals {
        let mut sum = 0;
        for (date, m) in days {
            out.push_str(&format!("{name}\t{date}\t{}\n", fmt_hm(*m)));
            sum += m;
        }
        out.push_str(&format!("{name}\ttotal\t{}\n", fmt_hm(sum)));
    }
    out
}

fn render_summary(totals: &Totals, rates: &HashMap<String, u64>) -> String {
    if totals.is_empty() {
        return String::new();
    }
    let mut out = String::new();
    let (mut all_w, mut all_o, mut all_pay) = (0u64, 0u64, None::<u64>);
    for (name, days) in totals {
        let rate = rates.get(name).copied();
        let (mut w, mut o, mut pay) = (0u64, 0u64, 0u64);
        for &m in days.values() {
            let ot = m.saturating_sub(480);
            let reg = m - ot;
            w += m;
            o += ot;
            if let Some(r) = rate {
                pay += (reg * r * 2 + ot * r * 3) / 120;
            }
        }
        all_w += w;
        all_o += o;
        let pay_s = match rate {
            Some(_) => {
                all_pay = Some(all_pay.unwrap_or(0) + pay);
                pay.to_string()
            }
            None => "-".to_string(),
        };
        out.push_str(&format!("{name}\t{}\t{}\t{pay_s}\n", fmt_hm(w), fmt_hm(o)));
    }
    let pay_s = all_pay.map_or("-".to_string(), |p| p.to_string());
    out.push_str(&format!("*\t{}\t{}\t{pay_s}\n", fmt_hm(all_w), fmt_hm(all_o)));
    out
}

fn main() -> ExitCode {
    let argv: Vec<String> = std::env::args().skip(1).collect();
    let args = match parse_args(&argv) {
        Ok(a) => a,
        Err(e) => {
            eprintln!("timesheet: {e}");
            eprintln!(
                "usage: timesheet [--from DATE] [--to DATE] [--person NAME]... \
                 [--rates RATES_FILE] [--format daily|summary] FILE"
            );
            return ExitCode::from(2);
        }
    };
    let data = match std::fs::read(&args.file) {
        Ok(d) => d,
        Err(e) => {
            eprintln!("timesheet: cannot read {}: {e}", args.file);
            return ExitCode::from(2);
        }
    };
    let rates_data = match &args.rates {
        Some(p) => match std::fs::read(p) {
            Ok(d) => Some(d),
            Err(e) => {
                eprintln!("timesheet: cannot read {p}: {e}");
                return ExitCode::from(2);
            }
        },
        None => None,
    };

    let mut errors = Vec::new();
    let shifts = load_shifts(&data, &mut errors);
    let rates = rates_data
        .map(|d| load_rates(&d, &mut errors))
        .unwrap_or_default();

    let totals = aggregate(&shifts, &args);
    let out = match args.format {
        Format::Daily => render_daily(&totals),
        Format::Summary => render_summary(&totals, &rates),
    };

    let stderr = io::stderr();
    let mut se = stderr.lock();
    for e in &errors {
        let _ = writeln!(se, "{e}");
    }
    let stdout = io::stdout();
    let mut so = stdout.lock();
    let _ = so.write_all(out.as_bytes());
    let _ = so.flush();

    if errors.is_empty() {
        ExitCode::SUCCESS
    } else {
        ExitCode::from(1)
    }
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

    fn args(v: &[&str]) -> Args {
        parse_args(&v.iter().map(|s| s.to_string()).collect::<Vec<_>>()).unwrap()
    }

    #[test]
    fn spec_example_daily() {
        let mut errs = Vec::new();
        let shifts = load_shifts(SAMPLE.as_bytes(), &mut errs);
        assert_eq!(errs.len(), 2);
        assert!(errs[0].starts_with("line 5:"));
        assert!(errs[1].starts_with("line 6:"));
        let t = aggregate(&shifts, &args(&["f"]));
        assert_eq!(
            render_daily(&t),
            "Kim\t2026-03-02\t8:00\nKim\t2026-03-03\t3:30\nKim\ttotal\t11:30\n\
             Lee\t2026-03-02\t4:00\nLee\ttotal\t4:00\n"
        );
    }

    #[test]
    fn spec_example_summary() {
        let mut errs = Vec::new();
        let shifts = load_shifts(SAMPLE.as_bytes(), &mut errs);
        let rates = load_rates(b"name,rate\r\nKim,12000\r\n", &mut errs);
        let t = aggregate(&shifts, &args(&["f"]));
        assert_eq!(
            render_summary(&t, &rates),
            "Kim\t11:30\t0:00\t138000\nLee\t4:00\t0:00\t-\n*\t15:30\t0:00\t138000\n"
        );
    }

    #[test]
    fn overtime_and_pay() {
        let mut errs = Vec::new();
        let shifts = load_shifts(b"2026-01-01,A,08:00,18:00,30\n", &mut errs);
        let rates = load_rates(b"A,1001\n", &mut errs);
        assert!(errs.is_empty());
        let t = aggregate(&shifts, &args(&["f"]));
        // 570분: 정규 480, 초과 90 → (480*1001*2 + 90*1001*3)/120 = 10260 (내림)
        assert_eq!(
            render_summary(&t, &rates),
            "A\t9:30\t1:30\t10260\n*\t9:30\t1:30\t10260\n"
        );
    }

    #[test]
    fn overlap_rules() {
        let mut errs = Vec::new();
        let input = b"2026-01-01,A,22:00,02:00\n2026-01-02,A,01:00,03:00\n\
2026-01-01,A,02:00,22:00\n2026-01-01,A,21:00,22:30\n";
        let s = load_shifts(input, &mut errs);
        assert_eq!(s.len(), 3);
        assert_eq!(errs.len(), 1);
        assert!(errs[0].starts_with("line 4: overlaps"));
    }

    #[test]
    fn field_validation() {
        for bad in [
            "2026-13-01,A,09:00,10:00",
            "2026-1-01,A,09:00,10:00",
            "2026-01-01,,09:00,10:00",
            "2026-01-01,A_b,09:00,10:00",
            "2026-01-01,A,24:00,10:00",
            "2026-01-01,A,9:00,10:00",
            "2026-01-01,A,09:00,10:00,+5",
            "2026-01-01,A,09:00,10:00,60",
            "2026-01-01,A,09:00,10:00,1 0",
            "2026-01-01,A,09:00",
            "2026-01-01,A,09:00,10:00,1,2",
        ] {
            assert!(parse_shift(bad).is_err(), "{bad}");
        }
        assert_eq!(parse_shift("2026-01-01,A b.c-d,09:00,24:00,010").unwrap().worked, 890);
        assert_eq!(parse_shift("2026-01-01,A,09:00,10:00,").unwrap().worked, 60);
    }

    #[test]
    fn header_only_on_first_line() {
        let mut errs = Vec::new();
        load_shifts(b"# c\ndate,name,start,end\n", &mut errs);
        assert_eq!(errs.len(), 1);
    }

    #[test]
    fn usage_errors() {
        let p = |v: &[&str]| parse_args(&v.iter().map(|s| s.to_string()).collect::<Vec<_>>());
        assert!(p(&[]).is_err());
        assert!(p(&["--bogus", "f"]).is_err());
        assert!(p(&["--from"]).is_err());
        assert!(p(&["--from", "2026-1-1", "f"]).is_err());
        assert!(p(&["--format", "csv", "f"]).is_err());
        assert!(p(&["--to", "2026-01-01", "--to", "2026-01-02", "f"]).is_err());
        assert!(p(&["f", "g"]).is_err());
        assert!(p(&["f", "--from", "2026-01-01"]).is_err());
        assert!(p(&["--person", "", "f"]).is_err());
        assert!(p(&["--person", "Kim", "--person", "Kim", "f"]).is_ok());
        assert!(p(&["--from", "2026-02-01", "--to", "2026-01-01", "f"]).is_ok());
    }

    #[test]
    fn filters() {
        let mut errs = Vec::new();
        let shifts = load_shifts(SAMPLE.as_bytes(), &mut errs);
        let t = aggregate(&shifts, &args(&["--person", "Lee", "f"]));
        assert_eq!(render_daily(&t), "Lee\t2026-03-02\t4:00\nLee\ttotal\t4:00\n");
        let t = aggregate(&shifts, &args(&["--from", "2026-03-03", "f"]));
        assert_eq!(render_daily(&t), "Kim\t2026-03-03\t3:30\nKim\ttotal\t3:30\n");
        let t = aggregate(&shifts, &args(&["--to", "2026-03-01", "f"]));
        assert_eq!(render_summary(&t, &HashMap::new()), "");
    }
}
