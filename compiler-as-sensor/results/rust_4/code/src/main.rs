use std::collections::{BTreeMap, HashMap};
use std::io::{self, Write};
use std::process::ExitCode;

#[derive(PartialEq, Clone, Copy)]
enum Format {
    Daily,
    Summary,
}

struct Args {
    from: Option<String>,
    to: Option<String>,
    persons: Vec<String>,
    rates: Option<String>,
    format: Format,
    file: String,
}

/// "공백" = 스페이스와 탭.
fn trim_ws(s: &str) -> &str {
    s.trim_matches(|c| c == ' ' || c == '\t')
}

fn is_digits(s: &str) -> bool {
    !s.is_empty() && s.bytes().all(|b| b.is_ascii_digit())
}

fn valid_date(s: &str) -> bool {
    let b = s.as_bytes();
    if b.len() != 10 || b[4] != b'-' || b[7] != b'-' {
        return false;
    }
    if !is_digits(&s[0..4]) || !is_digits(&s[5..7]) || !is_digits(&s[8..10]) {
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

/// HH:MM → 분. allow_24 이면 "24:00" 도 허용(1440).
fn parse_time(s: &str, allow_24: bool) -> Option<u32> {
    let b = s.as_bytes();
    if b.len() != 5 || b[2] != b':' || !is_digits(&s[0..2]) || !is_digits(&s[3..5]) {
        return None;
    }
    let h: u32 = s[0..2].parse().unwrap();
    let m: u32 = s[3..5].parse().unwrap();
    if allow_24 && h == 24 && m == 0 {
        return Some(1440);
    }
    if h <= 23 && m <= 59 {
        Some(h * 60 + m)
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
    let mut format: Option<Format> = None;
    let mut file: Option<String> = None;

    let mut i = 0;
    while i < argv.len() {
        let a = &argv[i];
        if file.is_some() {
            return Err(format!("unexpected argument after FILE: {a}"));
        }
        if a.starts_with('-') && a.len() > 1 {
            let opt = a.as_str();
            if !matches!(opt, "--from" | "--to" | "--person" | "--rates" | "--format") {
                return Err(format!("unknown option: {a}"));
            }
            let val = argv
                .get(i + 1)
                .ok_or_else(|| format!("missing value for {opt}"))?
                .clone();
            i += 2;
            let dup = || format!("option {opt} given more than once");
            match opt {
                "--from" | "--to" => {
                    if !valid_date(&val) {
                        return Err(format!("invalid date for {opt}: {val}"));
                    }
                    let slot = if opt == "--from" { &mut from } else { &mut to };
                    if slot.is_some() {
                        return Err(dup());
                    }
                    *slot = Some(val);
                }
                "--person" => {
                    if !valid_name(&val) {
                        return Err(format!("invalid name for --person: {val}"));
                    }
                    persons.push(val);
                }
                "--rates" => {
                    if rates.is_some() {
                        return Err(dup());
                    }
                    rates = Some(val);
                }
                _ => {
                    if format.is_some() {
                        return Err(dup());
                    }
                    format = Some(match val.as_str() {
                        "daily" => Format::Daily,
                        "summary" => Format::Summary,
                        _ => return Err(format!("invalid format: {val}")),
                    });
                }
            }
        } else {
            file = Some(a.clone());
            i += 1;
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

/// 파일 내용을 (물리적 줄 번호, 줄) 로 나눈다. 줄 끝 CR 하나를 지운다.
/// UTF-8 이 아닌 줄은 Err 로 돌려준다.
fn split_lines(data: &[u8]) -> Vec<(usize, Result<String, ()>)> {
    let data = data.strip_prefix(b"\xEF\xBB\xBF").unwrap_or(data);
    let mut out = Vec::new();
    let mut parts: Vec<&[u8]> = data.split(|&b| b == b'\n').collect();
    if parts.last().is_some_and(|p| p.is_empty()) {
        parts.pop();
    }
    for (idx, p) in parts.into_iter().enumerate() {
        let p = p.strip_suffix(b"\r").unwrap_or(p);
        let line = std::str::from_utf8(p).map(str::to_string).map_err(|_| ());
        out.push((idx + 1, line));
    }
    out
}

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
    let start = parse_time(fields[2], false).ok_or_else(|| format!("invalid start: {:?}", fields[2]))?;
    let end = parse_time(fields[3], true).ok_or_else(|| format!("invalid end: {:?}", fields[3]))?;
    let brk_s = fields.get(4).copied().unwrap_or("");
    let brk: Option<u64> = if brk_s.is_empty() {
        Some(0)
    } else if is_digits(brk_s) {
        // 너무 큰 값은 None → 아래에서 '근무 길이 이상' 오류
        brk_s.parse::<u64>().ok()
    } else {
        return Err(format!("invalid break: {brk_s:?}"));
    };
    let len = match end.cmp(&start) {
        std::cmp::Ordering::Equal => return Err("zero-length shift".to_string()),
        std::cmp::Ordering::Greater => end - start,
        std::cmp::Ordering::Less => 1440 - start + end,
    };
    match brk {
        Some(b) if b < len as u64 => Ok(Shift {
            date: date.to_string(),
            name: name.to_string(),
            start,
            len,
            worked: len - b as u32,
        }),
        _ => Err(format!("break {brk_s} not shorter than shift length {len}")),
    }
}

/// 근무 기록 파일 처리. 받아들인 근무와 오류 줄 수를 돌려준다.
fn load_shifts(data: &[u8], err: &mut impl Write) -> (Vec<Shift>, usize) {
    let mut accepted: Vec<Shift> = Vec::new();
    // (name, date) → [(start, end, line_no)]
    type Key = (String, String);
    let mut intervals: HashMap<Key, Vec<(u32, u32, usize)>> = HashMap::new();
    let mut errors = 0;
    for (no, line) in split_lines(data) {
        let res = (|| {
            let line = line.map_err(|_| "invalid UTF-8".to_string())?;
            let t = trim_ws(&line);
            if t.is_empty() || t.starts_with('#') || (no == 1 && t.starts_with("date,")) {
                return Ok(None);
            }
            let s = parse_shift(t)?;
            let (a, b) = (s.start, s.start + s.len);
            let list = intervals.entry((s.name.clone(), s.date.clone())).or_default();
            if let Some(&(_, _, other)) = list.iter().find(|&&(x, y, _)| a < y && x < b) {
                return Err(format!("overlaps line {other}"));
            }
            list.push((a, b, no));
            Ok(Some(s))
        })();
        match res {
            Ok(Some(s)) => accepted.push(s),
            Ok(None) => {}
            Err(e) => {
                errors += 1;
                let _ = writeln!(err, "line {no}: {e}");
            }
        }
    }
    (accepted, errors)
}

fn load_rates(data: &[u8], err: &mut impl Write) -> (HashMap<String, u64>, usize) {
    let mut rates: HashMap<String, (u64, usize)> = HashMap::new();
    let mut errors = 0;
    for (no, line) in split_lines(data) {
        let res = (|| {
            let line = line.map_err(|_| "invalid UTF-8".to_string())?;
            let t = trim_ws(&line);
            if t.is_empty() || t.starts_with('#') || (no == 1 && t.starts_with("name,")) {
                return Ok(());
            }
            let fields: Vec<&str> = t.split(',').map(trim_ws).collect();
            if fields.len() != 2 {
                return Err(format!("expected 2 fields, got {}", fields.len()));
            }
            let (name, rate_s) = (fields[0], fields[1]);
            if !valid_name(name) {
                return Err(format!("invalid name: {name:?}"));
            }
            let rate = if is_digits(rate_s) {
                rate_s.parse::<u64>().ok().filter(|r| (1..=1_000_000).contains(r))
            } else {
                None
            }
            .ok_or_else(|| format!("invalid rate: {rate_s:?}"))?;
            if let Some(&(_, prev)) = rates.get(name) {
                return Err(format!("duplicate name {name:?} (first on line {prev})"));
            }
            rates.insert(name.to_string(), (rate, no));
            Ok(())
        })();
        if let Err(e) = res {
            errors += 1;
            let _ = writeln!(err, "rates line {no}: {e}");
        }
    }
    (rates.into_iter().map(|(k, (r, _))| (k, r)).collect(), errors)
}

fn render(
    shifts: &[Shift],
    args: &Args,
    rates: Option<&HashMap<String, u64>>,
    out: &mut impl Write,
) -> io::Result<()> {
    // name → date → worked minutes (BTreeMap 은 바이트 순 = 문자 코드 순)
    let mut per: BTreeMap<&str, BTreeMap<&str, u64>> = BTreeMap::new();
    for s in shifts {
        if args.from.as_deref().is_some_and(|f| s.date.as_str() < f)
            || args.to.as_deref().is_some_and(|t| s.date.as_str() > t)
            || (!args.persons.is_empty() && !args.persons.contains(&s.name))
        {
            continue;
        }
        *per.entry(&s.name).or_default().entry(&s.date).or_default() += s.worked as u64;
    }

    match args.format {
        Format::Daily => {
            for (name, days) in &per {
                let mut total = 0;
                for (date, m) in days {
                    writeln!(out, "{name}\t{date}\t{}", fmt_hm(*m))?;
                    total += m;
                }
                writeln!(out, "{name}\ttotal\t{}", fmt_hm(total))?;
            }
        }
        Format::Summary => {
            if per.is_empty() {
                return Ok(());
            }
            let (mut tw, mut to, mut tp, mut any_pay) = (0u64, 0u64, 0u64, false);
            for (name, days) in &per {
                let rate = rates.and_then(|r| r.get(*name)).copied();
                let (mut w, mut o, mut p) = (0u64, 0u64, 0u64);
                for m in days.values() {
                    let ot = m.saturating_sub(480);
                    w += m;
                    o += ot;
                    if let Some(r) = rate {
                        p += ((m - ot) * r * 2 + ot * r * 3) / 120;
                    }
                }
                tw += w;
                to += o;
                let pay = match rate {
                    Some(_) => {
                        tp += p;
                        any_pay = true;
                        p.to_string()
                    }
                    None => "-".to_string(),
                };
                writeln!(out, "{name}\t{}\t{}\t{pay}", fmt_hm(w), fmt_hm(o))?;
            }
            let tps = if any_pay { tp.to_string() } else { "-".to_string() };
            writeln!(out, "*\t{}\t{}\t{tps}", fmt_hm(tw), fmt_hm(to))?;
        }
    }
    Ok(())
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

    let stderr = io::stderr();
    let mut err = stderr.lock();
    let (shifts, mut errors) = load_shifts(&data, &mut err);
    let rates = rates_data.map(|d| {
        let (r, e) = load_rates(&d, &mut err);
        errors += e;
        r
    });

    let stdout = io::stdout();
    let mut out = io::BufWriter::new(stdout.lock());
    if render(&shifts, &args, rates.as_ref(), &mut out).and_then(|_| out.flush()).is_err() {
        return ExitCode::from(2);
    }
    if errors > 0 {
        ExitCode::from(1)
    } else {
        ExitCode::SUCCESS
    }
}
