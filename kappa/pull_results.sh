#!/usr/bin/env bash
# Copies each finished run's summary file from the VM into ../gdb-runs/<run>/final_results.json
set -euo pipefail
R="$(cd "$(git rev-parse --show-toplevel)/.." && pwd)/gdb-runs"; mkdir -p "$R"
gcloud compute ssh gdb-bench-cpu-1 --project noetic-rh-train --zone us-central1-a --quiet --command \
  'cd ~/gamedevbench/results && tar -czf /tmp/final_results.tgz $(ls -d */ | grep -v "^glm52\|^gpt6_astra_codex_runtime\|^opus48" | sed "s#/##" | while read d; do [ -f "$d/final_results.json" ] && echo "$d/final_results.json"; done)'
gcloud compute scp gdb-bench-cpu-1:/tmp/final_results.tgz /tmp/final_results.tgz --project noetic-rh-train --zone us-central1-a --quiet >/dev/null
tar -xzf /tmp/final_results.tgz -C "$R" && ls "$R"
