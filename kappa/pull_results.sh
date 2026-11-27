#!/usr/bin/env bash
# Copies each finished run's summary file from the VM into ../gdb-runs/<run>/final_results.json
set -euo pipefail
R="$(cd "$(git rev-parse --show-toplevel)/.." && pwd)/gdb-runs"; mkdir -p "$R"
gcloud compute ssh gdb-bench-cpu-1 --project noetic-rh-train --zone us-central1-a --quiet --command \
  'rm -rf /tmp/fr && mkdir -p /tmp/fr && for f in ~/gamedevbench/results/*/final_results.json ~/src/*/results/*/final_results.json; do d=$(basename $(dirname $f)); case $d in glm52*|gpt6_astra_codex_runtime*|opus48*) continue;; esac; mkdir -p /tmp/fr/$d && cp $f /tmp/fr/$d/; done; tar -czf /tmp/final_results.tgz -C /tmp/fr .'
gcloud compute scp gdb-bench-cpu-1:/tmp/final_results.tgz /tmp/final_results.tgz --project noetic-rh-train --zone us-central1-a --quiet >/dev/null
tar -xzf /tmp/final_results.tgz -C "$R" && ls "$R" | wc -l
