#!/usr/bin/env bash
# N=10,000 coverage run (plan §13): one scenario at a time so an interruption loses at most one.
# Re-running skips scenarios whose summary.json already exists.
set -u
cd /home/passd/AWSIM_launch
OUT=artifacts/coverage_final_n10000
export OMP_NUM_THREADS=1
for q in q0 q1d q2 q3 q4 q5 q1; do
  for p in ou_a_3sd_upper ou_a_3sd_two_sided ou_a_4sd_upper ou_a_4sd_two_sided ou_b_3sd_upper; do
    name="is_final_${p}_${q}_n10000"
    [ -f "$OUT/$name/summary.json" ] && { echo "$(date -Is) skip $name"; continue; }
    echo "$(date -Is) start $name"
    if python3 -m tools.validation.coverage_experiment --reps 2000 --workers 28 --seed-base 20270101 \
        --scenarios "$name" --output-dir "$OUT/$name" > "$OUT/$name.log" 2>&1; then
      echo "$(date -Is) done $name $(grep is_final "$OUT/$name.log")"
    else
      echo "$(date -Is) FAILED $name (see $OUT/$name.log)"
    fi
  done
done
echo "$(date -Is) all finished"
