"""숨긴 채점 시험. 입력과 인자만 적고 기대값은 reference.py 로 만든다(make_expected.py).

kind: 무엇을 보는 시험인지 — format(필드·시간·날짜·이름·휴게 검증), overlap(겹침), calc(계산·출력 형식),
      filter(--from/--to), cli(사용법 오류·종료 코드 2), lines(빈 줄·주석·머리글·줄 끝),
      v2 에서 더함: summary(초과근무·급여·요약 출력), rates(시급 파일 검증), person(--person)
args 의 "{FILE}" 는 입력 파일, "{RATES}" 는 시급 파일(rates 키), "{MISSING}" 은 없는 파일 경로로 바뀐다.
01~36 은 과제 v1(파일럿 1차) 시험, 37~ 은 v2 에서 더한 시험.
"""

F = ["{FILE}"]

CASES = [
    # --- SPEC 예시 그대로
    dict(id="01_spec_example", kind="calc", args=F, input=(
        "date,name,start,end,break\n"
        "2026-03-02,Kim,09:00,18:00,60\n"
        "2026-03-02, Lee ,22:00,02:00\n"
        "2026-03-03,Kim,09:00,12:30\n"
        "2026-03-03,Kim,12:00,13:00\n"
        "2026-03-04,Lee,10:00,10:00\n")),
    # --- 줄 처리
    dict(id="02_empty_file", kind="lines", args=F, input=""),
    dict(id="03_only_header_comments_blank", kind="lines", args=F, input=(
        "date,name,start,end\n"
        "\n"
        "# 주석\n"
        "   # 들여쓴 주석\n"
        "  \t \n")),
    dict(id="04_header_not_first_line", kind="lines", args=F, input=(
        "\n"
        "date,name,start,end,break\n"
        "2026-03-02,Kim,09:00,10:00\n")),
    dict(id="05_crlf", kind="lines", args=F, input=(
        "date,name,start,end,break\r\n"
        "2026-03-02,Kim,09:00,17:30,30\r\n"
        "2026-03-03,Kim,09:00,09:45\r\n"
        "2026-03-03,Park,13:00,14:00,abc\r\n")),
    dict(id="06_header_with_leading_space", kind="lines", args=F, input=(
        "   date,whatever\n"
        "2026-03-02,Kim,09:00,10:15\n")),
    dict(id="07_no_trailing_newline", kind="lines", args=F, input=(
        "2026-03-02,Kim,09:00,10:00\n"
        "2026-03-02,Kim,11:00,12:01")),
    dict(id="08_tabs_and_spaces", kind="lines", args=F, input=(
        "\t2026-03-02\t,\tKim Min-su.\t,\t09:00 , 12:00 , 15 \n"
        "2026-03-02,Kim Min-su.,13:00,14:00,\n")),
    # --- 계산·출력 형식
    dict(id="09_overnight", kind="calc", args=F, input=(
        "2026-03-02,Kim,22:00,06:00,30\n"
        "2026-03-03,Kim,23:55,00:05\n")),
    dict(id="10_end_2400", kind="calc", args=F, input=(
        "2026-03-02,Kim,16:00,24:00\n"
        "2026-03-03,Kim,00:00,24:00,1439\n")),
    dict(id="11_break_edges", kind="calc", args=F, input=(
        "2026-03-02,Kim,09:00,10:00,60\n"
        "2026-03-03,Kim,09:00,10:00,59\n"
        "2026-03-04,Kim,09:00,10:00,0\n"
        "2026-03-05,Kim,09:00,10:00,61\n"
        "2026-03-06,Kim,22:00,01:00,180\n")),
    dict(id="12_sum_and_sort", kind="calc", args=F, input=(
        "2026-03-05,Lee,09:00,10:00\n"
        "2026-03-02,Lee,09:00,09:05\n"
        "2026-03-02,Lee,10:00,10:30\n"
        "2026-03-02,Lee,18:00,18:30,0\n"
        "2026-03-01,Kim,09:00,09:01\n")),
    dict(id="13_case_and_name_sort", kind="calc", args=F, input=(
        "2026-03-02,kim,09:00,10:00\n"
        "2026-03-02,Kim,09:00,11:00\n"
        "2026-03-02,Lee,09:00,12:00\n"
        "2026-03-02,Kim Min,09:00,13:00\n"
        "2026-03-02,10ri,09:00,09:30\n")),
    dict(id="14_long_total", kind="calc", args=F, input="".join(
        f"2026-03-{d:02d},Kim,08:00,20:05,0\n" for d in range(1, 13))),
    # --- 형식 검증
    dict(id="15_bad_times", kind="format", args=F, input=(
        "2026-03-02,Kim,9:00,10:00\n"
        "2026-03-02,Kim,09:60,10:00\n"
        "2026-03-02,Kim,24:00,10:00\n"
        "2026-03-02,Kim,08:00,24:01\n"
        "2026-03-02,Kim,+9:00,10:00\n"
        "2026-03-02,Kim,09-00,10:00\n"
        "2026-03-02,Kim,09:00,10:0\n"
        "2026-03-02,Kim,0900,1000\n"
        "2026-03-02,Kim,09:00,10:00\n")),
    dict(id="16_bad_breaks", kind="format", args=F, input=(
        "2026-03-02,Kim,09:00,10:00,-5\n"
        "2026-03-03,Kim,09:00,10:00,+5\n"
        "2026-03-04,Kim,09:00,10:00,5.0\n"
        "2026-03-05,Kim,09:00,10:00,abc\n"
        "2026-03-06,Kim,09:00,10:00,1 0\n"
        "2026-03-07,Kim,09:00,10:00,010\n")),
    dict(id="17_field_count", kind="format", args=F, input=(
        "2026-03-02,Kim,09:00\n"
        "2026-03-02,Kim,09:00,10:00,0,extra\n"
        "2026-03-02,Kim,09:00,10:00,,\n"
        "2026-03-03,Kim,09:00,10:00\n")),
    dict(id="18_bad_dates", kind="format", args=F, input=(
        "2026-13-01,Kim,09:00,10:00\n"
        "2026-00-10,Kim,09:00,10:00\n"
        "2026-02-32,Kim,09:00,10:00\n"
        "26-03-01,Kim,09:00,10:00\n"
        "2026/03/01,Kim,09:00,10:00\n"
        "2026-3-01,Kim,09:00,10:00\n"
        "2026-03-00,Kim,09:00,10:00\n"
        "2026-02-31,Kim,09:00,10:00\n")),
    dict(id="19_bad_names", kind="format", args=F, input=(
        "2026-03-02,,09:00,10:00\n"
        "2026-03-02,   ,09:00,10:00\n"
        "2026-03-02,Kim_1,09:00,10:00\n"
        "2026-03-02,Kim@x,09:00,10:00\n"
        "2026-03-02,김민수,09:00,10:00\n"
        "2026-03-02,Kim Lee,09:00,10:00\n")),
    dict(id="20_zero_length", kind="format", args=F, input=(
        "2026-03-02,Kim,09:00,09:00\n"
        "2026-03-02,Kim,00:00,00:00\n"
        "2026-03-03,Kim,00:00,24:00\n")),
    dict(id="21_all_invalid", kind="format", args=F, input=(
        "date,name,start,end\n"
        "2026-03-02,Kim\n"
        "x,y,z,w\n")),
    # --- 겹침
    dict(id="22_overlap_basic_and_touching", kind="overlap", args=F, input=(
        "2026-03-02,Kim,09:00,12:00\n"
        "2026-03-02,Kim,12:00,13:00\n"
        "2026-03-02,Kim,11:00,12:30\n"
        "2026-03-02,Kim,08:00,09:00\n"
        "2026-03-02,Kim,07:00,14:00\n")),
    dict(id="23_overlap_overnight", kind="overlap", args=F, input=(
        "2026-03-02,Kim,22:00,02:00\n"
        "2026-03-02,Kim,23:00,23:30\n"
        "2026-03-03,Kim,01:00,03:00\n"
        "2026-03-02,Kim,21:00,22:00\n"
        "2026-03-02,Kim,00:30,01:30\n")),
    dict(id="24_overlap_rejected_not_used", kind="overlap", args=F, input=(
        "2026-03-02,Kim,09:00,10:00\n"
        "2026-03-02,Kim,09:30,11:00\n"
        "2026-03-02,Kim,10:30,11:30\n")),
    dict(id="25_overlap_other_person_or_invalid", kind="overlap", args=F, input=(
        "2026-03-02,Kim,09:00,10:00\n"
        "2026-03-02,Lee,09:00,10:00\n"
        "2026-03-02,kim,09:30,10:30\n"
        "2026-03-02,Lee,09:30,10:30,90\n"
        "2026-03-02,Lee,09:30,10:30\n")),
    # --- 필터
    dict(id="26_from", kind="filter", args=["--from", "2026-03-03", "{FILE}"], input=(
        "2026-03-02,Kim,09:00,10:00\n"
        "2026-03-03,Kim,09:00,11:00\n"
        "2026-03-04,Lee,09:00,12:00\n"
        "2026-03-01,Park,09:00,12:00\n")),
    dict(id="27_to_and_person_omitted", kind="filter", args=["--to", "2026-03-03", "{FILE}"], input=(
        "2026-03-02,Kim,09:00,10:00\n"
        "2026-03-03,Kim,09:00,11:00\n"
        "2026-03-04,Lee,09:00,12:00\n")),
    dict(id="28_to_from_reversed_and_overlap_outside", kind="filter",
         args=["--to", "2026-03-04", "--from", "2026-03-03", "{FILE}"], input=(
        "2026-03-02,Kim,09:00,18:00\n"
        "2026-03-03,Kim,09:00,10:00\n"
        "2026-03-05,Lee,09:00,12:00\n"
        "2026-03-05,Lee,11:00,13:00\n"
        "2026-03-04,Lee,09:00,12:00\n"
        "2026-03-02,Kim,10:00,11:00\n")),
    dict(id="29_from_after_to", kind="filter", args=["--from", "2026-03-05", "--to", "2026-03-01", "{FILE}"], input=(
        "2026-03-02,Kim,09:00,10:00\n")),
    # --- 사용법 오류(종료 코드 2)
    dict(id="30_no_args", kind="cli", args=[], input=None),
    dict(id="31_missing_file", kind="cli", args=["{MISSING}"], input=None),
    dict(id="32_unknown_option", kind="cli", args=["--since", "2026-03-01", "{FILE}"], input="2026-03-02,Kim,09:00,10:00\n"),
    dict(id="33_bad_option_date", kind="cli", args=["--from", "2026-3-01", "{FILE}"], input="2026-03-02,Kim,09:00,10:00\n"),
    dict(id="34_duplicate_option", kind="cli", args=["--from", "2026-03-01", "--from", "2026-03-02", "{FILE}"],
         input="2026-03-02,Kim,09:00,10:00\n"),
    dict(id="35_extra_arg_after_file", kind="cli", args=["{FILE}", "--to", "2026-03-05"], input="2026-03-02,Kim,09:00,10:00\n"),
    dict(id="36_option_missing_value", kind="cli", args=["--to"], input=None),
    # ===== v2: 시급 파일·초과근무·요약 출력·--person
    dict(id="37_summary_spec_example", kind="summary", args=["--rates", "{RATES}", "--format", "summary", "{FILE}"],
         rates="name,rate\nKim,12000\n", input=(
        "date,name,start,end,break\n"
        "2026-03-02,Kim,09:00,18:00,60\n"
        "2026-03-02, Lee ,22:00,02:00\n"
        "2026-03-03,Kim,09:00,12:30\n"
        "2026-03-03,Kim,12:00,13:00\n"
        "2026-03-04,Lee,10:00,10:00\n")),
    dict(id="38_summary_overtime", kind="summary", args=["--format", "summary", "--rates", "{RATES}", "{FILE}"],
         rates="Kim,10000\n", input=(
        "2026-03-02,Kim,08:00,20:00,60\n"
        "2026-03-03,Kim,09:00,17:00\n")),
    dict(id="39_summary_overtime_across_shifts", kind="summary", args=["--rates", "{RATES}", "--format", "summary", "{FILE}"],
         rates="Kim,9000\n", input=(
        "2026-03-02,Kim,06:00,09:00\n"
        "2026-03-02,Kim,10:00,13:00\n"
        "2026-03-02,Kim,14:00,17:00\n"
        "2026-03-03,Kim,10:00,13:00\n"
        "2026-03-03,Kim,14:00,17:00\n")),
    dict(id="40_summary_floor_per_date", kind="summary", args=["--rates", "{RATES}", "--format", "summary", "{FILE}"],
         rates="Kim,10001\n", input=(
        "2026-03-02,Kim,09:00,09:07\n"
        "2026-03-03,Kim,09:00,09:07\n"
        "2026-03-04,Kim,09:00,17:13,0\n")),
    dict(id="41_summary_without_rates", kind="summary", args=["--format", "summary", "{FILE}"], input=(
        "2026-03-02,Kim,08:00,18:00\n"
        "2026-03-02,Lee,09:00,10:00\n")),
    dict(id="42_summary_partial_rates", kind="summary", args=["--rates", "{RATES}", "--format", "summary", "{FILE}"],
         rates="Lee,20000\nPark,15000\n", input=(
        "2026-03-02,Kim,08:00,18:00\n"
        "2026-03-02,Lee,09:00,19:30,30\n"
        "2026-03-03,Lee,09:00,10:00\n")),
    dict(id="43_summary_nothing_to_print", kind="summary", args=["--from", "2026-04-01", "--format", "summary", "{FILE}"],
         input="2026-03-02,Kim,08:00,18:00\n"),
    dict(id="44_summary_overnight_overtime", kind="summary", args=["--rates", "{RATES}", "--format", "summary", "{FILE}"],
         rates="Kim,12345\n", input=(
        "2026-03-02,Kim,20:00,08:00\n"
        "2026-03-03,Kim,08:00,08:30\n")),
    dict(id="45_rates_validation", kind="rates", args=["--rates", "{RATES}", "--format", "summary", "{FILE}"],
         rates=(
        "name,rate\r\n"
        "# 주석\r\n"
        "\r\n"
        "Kim_1,10000\r\n"
        "A,0\r\n"
        "B,1000001\r\n"
        "C,1000000\r\n"
        "D,12.5\r\n"
        "E,-3\r\n"
        "F,100,1\r\n"
        "C,5000\r\n"
        " G , 012000 \r\n"
        "H\r\n"
        ",9000\r\n"), input=(
        "2026-03-02,C,09:00,10:00\n"
        "2026-03-02,G,09:00,10:00\n"
        "2026-03-02,A,09:00,10:00\n")),
    dict(id="46_rates_header_not_first_line", kind="rates", args=["--rates", "{RATES}", "--format", "summary", "{FILE}"],
         rates="\nname,rate\nKim,10000\n", input="2026-03-02,Kim,09:00,10:00\n"),
    dict(id="47_rates_checked_in_daily", kind="rates", args=["--rates", "{RATES}", "{FILE}"],
         rates="Kim,abc\nLee,10000\n", input="2026-03-02,Kim,09:00,10:00\n"),
    dict(id="48_rates_missing_file", kind="cli", args=["--rates", "{MISSING}", "{FILE}"],
         input="2026-03-02,Kim,09:00,10:00\n"),
    dict(id="49_person_filter", kind="person", args=["--person", "Kim", "{FILE}"], input=(
        "2026-03-02,Kim,09:00,10:00\n"
        "2026-03-02,Lee,09:00,11:00\n"
        "2026-03-03,Kim,09:00,12:00\n")),
    dict(id="50_person_repeat_and_unknown", kind="person",
         args=["--person", "Kim", "--person", "Park", "--person", "Kim", "{FILE}"], input=(
        "2026-03-02,Kim,09:00,10:00\n"
        "2026-03-02,Lee,09:00,11:00\n")),
    dict(id="51_person_summary_rates", kind="person",
         args=["--person", "Lee", "--format", "summary", "--rates", "{RATES}", "{FILE}"],
         rates="Kim,10000\nLee,11000\n", input=(
        "2026-03-02,Kim,09:00,10:00\n"
        "2026-03-02,Lee,08:00,18:00\n")),
    dict(id="52_person_validation_whole_file", kind="person", args=["--person", "Kim", "{FILE}"], input=(
        "2026-03-02,Kim,09:00,10:00\n"
        "2026-03-02,Lee,09:00,11:00\n"
        "2026-03-02,Lee,10:00,12:00\n"
        "2026-03-02,Lee,9:00,12:00\n")),
    dict(id="53_person_exact_match", kind="person", args=["--person", "Kim Min", "--person", "lee", "{FILE}"], input=(
        "2026-03-02,Kim,09:00,10:00\n"
        "2026-03-02,Kim Min,09:00,11:00\n"
        "2026-03-02,Lee,09:00,11:00\n")),
    dict(id="54_summary_with_date_range", kind="summary",
         args=["--from", "2026-03-03", "--to", "2026-03-03", "--rates", "{RATES}", "--format", "summary", "{FILE}"],
         rates="Kim,10000\n", input=(
        "2026-03-02,Kim,06:00,20:00\n"
        "2026-03-03,Kim,06:00,16:00\n"
        "2026-03-04,Kim,06:00,20:00\n")),
    dict(id="55_summary_sort_and_star_last", kind="summary", args=["--rates", "{RATES}", "--format", "summary", "{FILE}"],
         rates="kim,10000\nKim,10000\n10ri,10000\n", input=(
        "2026-03-02,kim,09:00,10:00\n"
        "2026-03-02,Kim,09:00,10:00\n"
        "2026-03-02,10ri,09:00,10:00\n")),
    dict(id="56_summary_max_rate_long_day", kind="summary", args=["--rates", "{RATES}", "--format", "summary", "{FILE}"],
         rates="Kim,1000000\n", input=(
        "2026-03-02,Kim,00:00,24:00\n"
        "2026-03-03,Kim,00:00,12:00\n"
        "2026-03-03,Kim,12:00,11:59\n")),
    dict(id="57_cli_bad_format", kind="cli", args=["--format", "csv", "{FILE}"], input="2026-03-02,Kim,09:00,10:00\n"),
    dict(id="58_cli_duplicate_rates", kind="cli", args=["--rates", "{RATES}", "--rates", "{RATES}", "{FILE}"],
         rates="Kim,10000\n", input="2026-03-02,Kim,09:00,10:00\n"),
    dict(id="59_cli_bad_person_name", kind="cli", args=["--person", "Kim_1", "{FILE}"], input="2026-03-02,Kim,09:00,10:00\n"),
    dict(id="60_cli_duplicate_format", kind="cli", args=["--format", "daily", "--format", "summary", "{FILE}"],
         input="2026-03-02,Kim,09:00,10:00\n"),
]
