#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
check_output() {
  local log="build/$1.log"
  test -s "build/$1.pdf"
  grep -Fq "Output written on" "$log" || { echo "Incomplete LaTeX output" >&2; exit 1; }
  if grep -Ei 'Missing character|Overfull|undefined (references|citations)|reference .* undefined|citation .* undefined|font .*substituted|rerun to get|Label.s. may have changed' "$log"; then
    echo "Check layout, fonts and references in $log" >&2
    exit 1
  fi
}
export SOURCE_DATE_EPOCH=1797768000 FORCE_SOURCE_DATE=1 MPLBACKEND=Agg
for item in 09-agent 09-school 09-cases 10-summary 11-appendix; do
  grep -Fqx "\input{experiment/$item.tex}" experiment.tex || { echo "Missing chapter $item" >&2; exit 1; }
done
grep -Fq '\bibitem{fees}' experiment/10-summary.tex || { echo "Missing fee reference in experiment/10-summary.tex" >&2; exit 1; }
for table in q5_tools q5_values case_rows; do
  grep -Fq "\input{figures/$table.tex}" experiment/09-*.tex || { echo "Missing table $table" >&2; exit 1; }
done
python3 -B tools/charts.py
python3 -B tools/agent_tables.py
python3 -B tools/diagrams.py windows agent
latexmk -norc -g -xelatex -interaction=nonstopmode -halt-on-error -file-line-error \
-outdir=build -jobname=Experiment_Report experiment.tex
check_output Experiment_Report
