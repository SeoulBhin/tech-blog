use std::path::PathBuf;
use std::process::Command;
use std::sync::atomic::{AtomicUsize, Ordering};

static N: AtomicUsize = AtomicUsize::new(0);

fn tmp(content: &str) -> PathBuf {
    let n = N.fetch_add(1, Ordering::SeqCst);
    let p = std::env::temp_dir().join(format!("timesheet_test_{}_{n}.csv", std::process::id()));
    std::fs::write(&p, content).unwrap();
    p
}

fn run(args: &[&str]) -> (String, String, i32) {
    let o = Command::new(env!("CARGO_BIN_EXE_timesheet")).args(args).output().unwrap();
    (
        String::from_utf8(o.stdout).unwrap(),
        String::from_utf8(o.stderr).unwrap(),
        o.status.code().unwrap(),
    )
}

const EXAMPLE: &str = "date,name,start,end,break\n\
2026-03-02,Kim,09:00,18:00,60\n\
2026-03-02, Lee ,22:00,02:00\n\
2026-03-03,Kim,09:00,12:30\n\
2026-03-03,Kim,12:00,13:00\n\
2026-03-04,Lee,10:00,10:00\n";

fn sorted_lines(s: &str) -> Vec<&str> {
    let mut v: Vec<&str> = s.lines().collect();
    v.sort();
    v
}

#[test]
fn spec_example_daily() {
    let f = tmp(EXAMPLE);
    let (out, err, code) = run(&[f.to_str().unwrap()]);
    assert_eq!(
        out,
        "Kim\t2026-03-02\t8:00\nKim\t2026-03-03\t3:30\nKim\ttotal\t11:30\nLee\t2026-03-02\t4:00\nLee\ttotal\t4:00\n"
    );
    let e = sorted_lines(&err);
    assert_eq!(e.len(), 2);
    assert!(e[0].starts_with("line 5: "));
    assert!(e[1].starts_with("line 6: "));
    assert_eq!(code, 1);
}

#[test]
fn spec_example_summary() {
    let f = tmp(EXAMPLE);
    let r = tmp("name,rate\nKim,12000\n");
    let (out, _, code) = run(&["--rates", r.to_str().unwrap(), "--format", "summary", f.to_str().unwrap()]);
    assert_eq!(out, "Kim\t11:30\t0:00\t138000\nLee\t4:00\t0:00\t-\n*\t15:30\t0:00\t138000\n");
    assert_eq!(code, 1);
}

#[test]
fn overtime_and_pay_floor() {
    // 10:07 일함 → 초과 2:07. 시급 1001: (480*1001*2 + 127*1001*3)/120 = 11186.17.. → 11186
    let f = tmp("2026-01-01,A,08:00,18:07\r\n2026-01-02,b,00:00,24:00,1439\r\n");
    let r = tmp("A,1001\nA,5\n");
    let (out, err, code) = run(&["--format", "summary", "--rates", r.to_str().unwrap(), f.to_str().unwrap()]);
    assert_eq!(out, "A\t10:07\t2:07\t11186\nb\t0:01\t0:00\t-\n*\t10:08\t2:07\t11186\n");
    assert!(err.starts_with("rates line 2: "));
    assert_eq!(code, 1);
}

#[test]
fn filters_and_clean_exit() {
    let f = tmp("# c\n\n2026-01-01,A,09:00,10:00\n2026-01-02,A,09:00,10:00,010\n2026-01-03,B,09:00,10:00\n");
    let (out, err, code) = run(&["--from", "2026-01-02", "--person", "A", "--person", "Z", f.to_str().unwrap()]);
    assert_eq!(out, "A\t2026-01-02\t0:50\nA\ttotal\t0:50\n");
    assert_eq!(err, "");
    assert_eq!(code, 0);
    let (out, _, code) = run(&["--from", "2026-02-01", "--to", "2026-01-01", f.to_str().unwrap()]);
    assert_eq!((out.as_str(), code), ("", 0));
}

#[test]
fn validation_errors() {
    let f = tmp("2026-01-01,A,09:00,10:00\n\
date,name,start,end\n\
2026-13-01,A,09:00,10:00\n\
2026-01-01,A_b,09:00,10:00\n\
2026-01-01,A,9:00,10:00\n\
2026-01-01,A,10:00,24:01\n\
2026-01-01,A,10:00,11:00,+5\n\
2026-01-01,A,10:00,11:00,60\n\
2026-01-01,A,10:00\n\
2026-01-01,A,10:00,11:00,,\n\
2026-01-01,A,22:00,24:00\n");
    let (out, err, code) = run(&[f.to_str().unwrap()]);
    assert_eq!(out, "A\t2026-01-01\t3:00\nA\ttotal\t3:00\n");
    let nums: Vec<&str> = sorted_lines(&err).iter().map(|l| l.split(':').next().unwrap()).collect();
    assert_eq!(nums.len(), 9);
    assert_eq!(code, 1);
}

#[test]
fn overlap_across_midnight_same_date_only() {
    let f = tmp("2026-01-01,A,22:00,02:00\n2026-01-02,A,01:00,03:00\n2026-01-01,A,02:00,22:00\n2026-01-01,A,01:00,02:30\n");
    let (out, err, code) = run(&[f.to_str().unwrap()]);
    assert_eq!(out, "A\t2026-01-01\t24:00\nA\t2026-01-02\t2:00\nA\ttotal\t26:00\n");
    assert!(err.starts_with("line 4: "));
    assert_eq!(code, 1);
}

#[test]
fn usage_errors() {
    let f = tmp("2026-01-01,A,09:00,10:00\n");
    let fp = f.to_str().unwrap();
    for args in [
        vec![],
        vec!["--bogus", fp],
        vec!["--from"],
        vec!["--from", "2026-1-01", fp],
        vec!["--person", "a_b", fp],
        vec!["--format", "weekly", fp],
        vec!["--to", "2026-01-01", "--to", "2026-01-02", fp],
        vec![fp, "extra"],
        vec!["/no/such/file.csv"],
        vec!["--rates", "/no/such/rates.csv", fp],
    ] {
        let (out, err, code) = run(&args);
        assert_eq!(code, 2, "{args:?}");
        assert_eq!(out, "", "{args:?}");
        assert!(!err.is_empty());
    }
}
