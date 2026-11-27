#!/usr/bin/env bash
# Runs on the VM. Usage: run_arms.sh <queue-name> <spec>...   spec = kappa:<profile> | base:<suffix>
# Environment: MODEL, EFFORT, SPLIT (dev|val|test|holdout), PARALLEL, BASE_AGENT (vendor solver for base: runs).
# Every run executes from its own frozen copy of ~/gdb-dev, so later edits cannot change a run in progress.
export PATH=$HOME/.local/bin:$PATH
MODEL=${MODEL:-gpt-6.2-sol}; EFFORT=${EFFORT:-xhigh}; SPLIT=${SPLIT:-dev}; PARALLEL=${PARALLEL:-8}; BASE_AGENT=${BASE_AGENT:-codex}
TAG="$(echo "$MODEL" | tr -d '.-')_${EFFORT}_${SPLIT}"
mkdir -p ~/runs ~/src
queue=$1; shift
for spec in "$@"; do
  kind=${spec%%:*}; arg=${spec#*:}
  suffix=""; case "$arg" in *@*) suffix="_${arg#*@}"; arg=${arg%@*};; esac
  if [ "$kind" = kappa ]; then name="kappa_${arg//+/_}_${TAG}${suffix}"; export KAPPA_PROFILE="$arg"; agent=kappa
  else name="base_${BASE_AGENT//-/}_${TAG}_${arg}"; unset KAPPA_PROFILE; agent=$BASE_AGENT; fi
  src=~/src/$name
  rm -rf "$src" && cp -al ~/gdb-dev "$src" && rm -rf "$src/.venv" "$src/tasks/test_result" && mkdir -p "$src/tasks/test_result"
  cd "$src" && uv sync -q
  git -C ~/gdb-dev rev-parse --short HEAD > "$src/KAPPA_SNAPSHOT" 2>/dev/null; sha256sum gamedevbench/kappa/prompts.py gamedevbench/src/kappa_solver.py >> "$src/KAPPA_SNAPSHOT"
  echo "$(date -u +%FT%TZ) start $name [$queue]" >> ~/runs/status.txt
  uv run gamedevbench --agent $agent --model "$MODEL" --effort "$EFFORT" --use-runtime-video --parallel "$PARALLEL" --run-name "$name" run --task-list "kappa/splits/$SPLIT.yaml" > ~/runs/$name.log 2>&1
  echo "$(date -u +%FT%TZ) done $name exit $? [$queue]" >> ~/runs/status.txt
done
echo "$(date -u +%FT%TZ) QUEUE_DONE $queue" >> ~/runs/status.txt
