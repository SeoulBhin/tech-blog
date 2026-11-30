use std::collections::{BTreeMap, HashMap};
use std::io::Write;
use std::process::ExitCode;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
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

#[derive(Debug, Clone, PartialEq, Eq)]
struct Shift {
    date: String,
    name: String,
    start: u32,
    length: u32,
    worked: u32,
}

// ---------- 공통 검증 ----------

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

/// `HH:MM` → 분. `allow_24` 이면 `24:00` 도 허용(1440).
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

/// 숫자로만 된 문자열을 정수로. 너무 크면 u64::MAX 로 포화.
fn parse_digits_saturating(s: &str) -> u64 {
    s.bytes().fold(0u64, |acc, b| {
        acc.saturating_mul(10).saturating_add(u64::from(b - b'0'))
    })
}

fn fmt_hm(min: u64) -> String {
    format!("{}:{:02}", min / 60, min % 60)
}

/// 파일 내용을 (줄 번호, 줄) 목록으로. LF/CRLF 처리, 맨 앞 BOM 제거.
fn split_lines(bytes: &[u8]) -> Vec<(usize, Result<String, ()>)> {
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
            (i + 1, String::from_utf8(p.to_vec()).map_err(|_| ()))
        })
        .collect()
}

// ---------- 인자 ----------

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
        let opt = a.as_str();
        match opt {
            "--from" | "--to" | "--person" | "--rates" | "--format" => {
                let v = argv
                    .get(i + 1)
                    .ok_or_else(|| format!("option {opt} requires a value"))?
                    .clone();
                i += 2;
                let dup = || format!("option {opt} given more than once");
                match opt {
                    "--from" | "--to" => {
                        if !valid_date(&v) {
                            return Err(format!("invalid date for {opt}: {v}"));
                        }
                        let slot = if opt == "--from" { &mut from } else { &mut to };
                        if slot.is_some() {
                            return Err(dup());
                        }
                        *slot = Some(v);
                    }
                    "--person" => {
                        if !valid_name(&v) {
                            return Err(format!("invalid name for --person: {v:?}"));
                        }
                        persons.push(v);
                    }
                    "--rates" => {
                        if rates.is_some() {
                            return Err(dup());
                        }
                        rates = Some(v);
                    }
                    _ => {
                        if format.is_some() {
                            return Err(dup());
                        }
                        format = Some(match v.as_str() {
                            "daily" => Format::Daily,
                            "summary" => Format::Summary,
                            _ => return Err(format!("invalid --format: {v}")),
                        });
                    }
                }
            }
            _ if opt.starts_with('-') && opt != "-" => {
                return Err(format!("unknown option: {opt}"));
            }
            _ => {
                file = Some(a.clone());
                i += 1;
            }
        }
    }
    let file = file.ok_or("missing FILE")?;
    Ok(Args {
        from,
        to,
        persons,
        rates,
        format: format.unwrap_or(Format::Daily),
        file,
    })
}

// ---------- 근무 기록 ----------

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
    let start = parse_time(fields[2], false).ok_or_else(|| format!("invalid start: {:?}", fields[2]))?;
    let end = parse_time(fields[3], true).ok_or_else(|| format!("invalid end: {:?}", fields[3]))?;
    let brk = match fields.get(4) {
        None | Some(&"") => 0,
        Some(b) if all_digits(b) => parse_digits_saturating(b),
        Some(b) => return Err(format!("invalid break: {b:?}")),
    };
    let length = match end.cmp(&start) {
        std::cmp::Ordering::Greater => end - start,
        std::cmp::Ordering::Less => 1440 - start + end,
        std::cmp::Ordering::Equal => return Err("zero-length shift".into()),
    };
    if brk >= u64::from(length) {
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

/// 유효한 근무 목록과 오류 줄 목록을 돌려준다.
fn parse_timesheet(bytes: &[u8]) -> (Vec<Shift>, Vec<String>) {
    let mut accepted: Vec<Shift> = Vec::new();
    let mut accepted_lines: Vec<usize> = Vec::new();
    // (name, date) → 받아들인 근무의 인덱스들
    let mut by_key: HashMap<(String, String), Vec<usize>> = HashMap::new();
    let mut errors = Vec::new();

    for (n, line) in split_lines(bytes) {
        let Ok(line) = line else {
            errors.push(format!("line {n}: invalid UTF-8"));
            continue;
        };
        let t = trim_ws(&line);
        if t.is_empty() || t.starts_with('#') || (n == 1 && t.starts_with("date,")) {
            continue;
        }
        let shift = match parse_shift(&line) {
            Ok(s) => s,
            Err(e) => {
                errors.push(format!("line {n}: {e}"));
                continue;
            }
        };
        let key = (shift.name.clone(), shift.date.clone());
        let (s0, e0) = (shift.start, shift.start + shift.length);
        let list = by_key.entry(key).or_default();
        let clash = list.iter().find(|&&i| {
            let o = &accepted[i];
            s0 < o.start + o.length && o.start < e0
        });
        if let Some(&i) = clash {
            errors.push(format!("line {n}: overlaps line {}", accepted_lines[i]));
            continue;
        }
        list.push(accepted.len());
        accepted.push(shift);
        accepted_lines.push(n);
    }
    (accepted, errors)
}

// ---------- 시급 ----------

fn parse_rates(bytes: &[u8]) -> (HashMap<String, u64>, Vec<String>) {
    let mut rates = HashMap::new();
    let mut errors = Vec::new();
    for (n, line) in split_lines(bytes) {
        let Ok(line) = line else {
            errors.push(format!("rates line {n}: invalid UTF-8"));
            continue;
        };
        let t = trim_ws(&line);
        if t.is_empty() || t.starts_with('#') || (n == 1 && t.starts_with("name,")) {
            continue;
        }
        let fields: Vec<&str> = line.split(',').map(trim_ws).collect();
        let res = (|| {
            if fields.len() != 2 {
                return Err(format!("expected 2 fields, got {}", fields.len()));
            }
            let (name, rate) = (fields[0], fields[1]);
            if !valid_name(name) {
                return Err(format!("invalid name: {name:?}"));
            }
            if !all_digits(rate) {
                return Err(format!("invalid rate: {rate:?}"));
            }
            let r = parse_digits_saturating(rate);
            if !(1..=1_000_000).contains(&r) {
                return Err(format!("rate out of range: {rate}"));
            }
            if rates.contains_key(name) {
                return Err(format!("duplicate name: {name}"));
            }
            Ok((name.to_string(), r))
        })();
        match res {
            Ok((name, r)) => {
                rates.insert(name, r);
            }
            Err(e) => errors.push(format!("rates line {n}: {e}")),
        }
    }
    (rates, errors)
}

// ---------- 출력 ----------

fn render(shifts: &[Shift], args: &Args, rates: &HashMap<String, u64>) -> String {
    // name → date → 일한 분
    let mut agg: BTreeMap<&str, BTreeMap<&str, u64>> = BTreeMap::new();
    for s in shifts {
        if args.from.as_deref().is_some_and(|f| s.date.as_str() < f)
            || args.to.as_deref().is_some_and(|t| s.date.as_str() > t)
            || (!args.persons.is_empty() && !args.persons.contains(&s.name))
        {
            continue;
        }
        *agg.entry(&s.name).or_default().entry(&s.date).or_default() += u64::from(s.worked);
    }

    let mut out = String::new();
    match args.format {
        Format::Daily => {
            for (name, days) in &agg {
                let mut total = 0;
                for (date, &m) in days {
                    out.push_str(&format!("{name}\t{date}\t{}\n", fmt_hm(m)));
                    total += m;
                }
                out.push_str(&format!("{name}\ttotal\t{}\n", fmt_hm(total)));
            }
        }
        Format::Summary => {
            if agg.is_empty() {
                return out;
            }
            let (mut tw, mut to, mut tp) = (0u64, 0u64, None::<u64>);
            for (name, days) in &agg {
                let rate = rates.get(*name).copied();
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
                        tp = Some(tp.unwrap_or(0) + p);
                        p.to_string()
                    }
                    None => "-".to_string(),
                };
                tw += w;
                to += o;
                out.push_str(&format!("{name}\t{}\t{}\t{pay}\n", fmt_hm(w), fmt_hm(o)));
            }
            let tp = tp.map_or("-".to_string(), |v| v.to_string());
            out.push_str(&format!("*\t{}\t{}\t{tp}\n", fmt_hm(tw), fmt_hm(to)));
        }
    }
    out
}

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
            eprintln!("timesheet: cannot open {}: {e}", args.file);
            return ExitCode::from(2);
        }
    };
    let rates_data = match &args.rates {
        Some(p) => match std::fs::read(p) {
            Ok(d) => Some(d),
            Err(e) => {
                eprintln!("timesheet: cannot open {p}: {e}");
                return ExitCode::from(2);
            }
        },
        None => None,
    };

    let (shifts, mut errors) = parse_timesheet(&data);
    let rates = match &rates_data {
        Some(d) => {
            let (r, e) = parse_rates(d);
            errors.extend(e);
            r
        }
        None => HashMap::new(),
    };

    let out = render(&shifts, &args, &rates);
    let stderr = std::io::stderr();
    let mut se = stderr.lock();
    for e in &errors {
        let _ = writeln!(se, "{e}");
    }
    let stdout = std::io::stdout();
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

    const EXAMPLE: &str = "date,name,start,end,break\n\
2026-03-02,Kim,09:00,18:00,60\n\
2026-03-02, Lee ,22:00,02:00\n\
2026-03-03,Kim,09:00,12:30\n\
2026-03-03,Kim,12:00,13:00\n\
2026-03-04,Lee,10:00,10:00\n";

    fn args(v: &[&str]) -> Result<Args, String> {
        parse_args(&v.iter().map(|s| s.to_string()).collect::<Vec<_>>())
    }

    #[test]
    fn example_daily() {
        let (shifts, errors) = parse_timesheet(EXAMPLE.as_bytes());
        assert_eq!(errors.len(), 2);
        assert!(errors[0].starts_with("line 5:"));
        assert!(errors[1].starts_with("line 6:"));
        let a = args(&["f"]).unwrap();
        assert_eq!(
            render(&shifts, &a, &HashMap::new()),
            "Kim\t2026-03-02\t8:00\nKim\t2026-03-03\t3:30\nKim\ttotal\t11:30\n\
Lee\t2026-03-02\t4:00\nLee\ttotal\t4:00\n"
        );
    }

    #[test]
    fn example_summary() {
        let (shifts, _) = parse_timesheet(EXAMPLE.as_bytes());
        let (rates, errs) = parse_rates(b"name,rate\r\nKim,12000\r\n");
        assert!(errs.is_empty());
        let a = args(&["--rates", "r", "--format", "summary", "f"]).unwrap();
        assert_eq!(
            render(&shifts, &a, &rates),
            "Kim\t11:30\t0:00\t138000\nLee\t4:00\t0:00\t-\n*\t15:30\t0:00\t138000\n"
        );
    }

    #[test]
    fn overtime_pay() {
        let (shifts, e) = parse_timesheet(b"2026-01-01,A,08:00,18:00\n2026-01-01,A,18:00,18:07\n");
        assert!(e.is_empty());
        let mut r = HashMap::new();
        r.insert("A".to_string(), 1001);
        let a = args(&["--format", "summary", "f"]).unwrap();
        // 607분, 초과 127분: (480*1001*2 + 127*1001*3)/120 = 9915.9.. → 9916? 계산 확인
        let expect = (480 * 1001 * 2 + 127 * 1001 * 3) / 120;
        assert_eq!(render(&shifts, &a, &r), format!("A\t10:07\t2:07\t{expect}\n*\t10:07\t2:07\t{expect}\n"));
    }

    #[test]
    fn field_rules() {
        assert!(parse_shift("2026-02-30,A,00:00,24:00,010").is_ok());
        assert!(parse_shift("2026-13-01,A,00:00,01:00").is_err());
        assert!(parse_shift("2026-1-01,A,00:00,01:00").is_err());
        assert!(parse_shift("2026-01-01,A_,00:00,01:00").is_err());
        assert!(parse_shift("2026-01-01,,00:00,01:00").is_err());
        assert!(parse_shift("2026-01-01,A,24:00,01:00").is_err());
        assert!(parse_shift("2026-01-01,A,00:00,01:00,").unwrap().worked == 60);
        assert!(parse_shift("2026-01-01,A,00:00,01:00,60").is_err());
        assert!(parse_shift("2026-01-01,A,00:00,01:00,+5").is_err());
        assert!(parse_shift("2026-01-01,A,00:00,01:00,5 5").is_err());
        assert!(parse_shift("2026-01-01,A,00:00,01:00,99999999999999999999999").is_err());
        assert_eq!(parse_shift("2026-01-01,A,22:00,02:00").unwrap().length, 240);
    }

    #[test]
    fn overlap_rules() {
        let (s, e) = parse_timesheet(
            b"2026-01-01,A,22:00,02:00\n2026-01-02,A,01:00,03:00\n2026-01-01,A,01:00,03:00\n\
2026-01-01,A,02:30,23:00\n2026-01-01,A,03:00,22:00\n",
        );
        // 4번째 줄은 22:00~ 와 겹침 → 오류, 5번째 줄은 맞닿기만 함
        assert_eq!(e.len(), 1);
        assert!(e[0].starts_with("line 4:"));
        assert_eq!(s.len(), 4);
    }

    #[test]
    fn header_only_first_line() {
        let (_, e) = parse_timesheet(b"\ndate,name\n");
        assert_eq!(e.len(), 1);
        let (_, e) = parse_timesheet(b"  # c\n\t\n");
        assert!(e.is_empty());
    }

    #[test]
    fn rates_rules() {
        let (r, e) = parse_rates(b"A,0\nB,1000001\nC,0001000000\nC,5\nD,1,2\n");
        assert_eq!(e.len(), 4);
        assert_eq!(r.get("C"), Some(&1_000_000));
    }

    #[test]
    fn arg_errors() {
        assert!(args(&[]).is_err());
        assert!(args(&["--from"]).is_err());
        assert!(args(&["--from", "2026-1-1", "f"]).is_err());
        assert!(args(&["--rates", "a", "--rates", "b", "f"]).is_err());
        assert!(args(&["--format", "x", "f"]).is_err());
        assert!(args(&["--bogus", "f"]).is_err());
        assert!(args(&["f", "g"]).is_err());
        assert!(args(&["--person", "Kim_", "f"]).is_err());
        assert!(args(&["--person", "", "f"]).is_err());
        assert!(args(&["--person", " Kim", "f"]).is_ok());
        let a = args(&["--person", "Kim", "--person", "Kim", "--from", "2026-03-05", "--to", "2026-03-01", "f"]).unwrap();
        assert_eq!(a.persons.len(), 2);
    }
}
