#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
export SOURCE_DATE_EPOCH=1797768000 FORCE_SOURCE_DATE=1 MPLBACKEND=Agg
python3 -B tools/charts.py
python3 -B tools/diagrams.py windows agent
latexmk -xelatex -interaction=nonstopmode -halt-on-error -file-line-error \
  -outdir=build -jobname=Experiment_Report experiment.tex
