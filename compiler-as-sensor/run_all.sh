#!/usr/bin/env bash
# 본 실험: 배치 5개 × 세 조건 동시. 배치가 끝날 때마다 채점·로그 분석·사후 검사.
#   bash run_all.sh <runs 폴더> [시작 회차] [끝 회차]
set -u
R="$1"; FROM="${2:-1}"; TO="${3:-5}"
cd "$(dirname "$0")"
for n in $(seq "$FROM" "$TO"); do
  for c in rust python mypy; do python run.py "$c" "$n" "$R" & done
  wait
  for c in rust python mypy; do
    python grader/grade.py "$R/${c}_$n"
    python analyze.py "$R/${c}_$n.jsonl"
    python post.py "$R/${c}_$n" > /dev/null
  done
done
