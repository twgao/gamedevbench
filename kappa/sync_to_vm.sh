#!/usr/bin/env bash
# Copies this branch's changed and new files to the development checkout on the benchmark VM (~/gdb-dev)
# without publishing them. Runs never execute from ~/gdb-dev: each run copies it first (see run_arms.sh),
# so syncing cannot change the code of a run that is already in progress.
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
files=$( { git diff --name-only --diff-filter=d main; git ls-files --others --exclude-standard; } | sort -u )
[ -n "$files" ] || { echo "nothing to sync"; exit 0; }
echo "$files" | COPYFILE_DISABLE=1 tar --no-xattrs -czf /tmp/kappa_sync.tgz -T - 2>/dev/null || echo "$files" | COPYFILE_DISABLE=1 tar -czf /tmp/kappa_sync.tgz -T -
gcloud compute scp /tmp/kappa_sync.tgz gdb-bench-cpu-1:/tmp/kappa_sync.tgz --project noetic-rh-train --zone us-central1-a --quiet >/dev/null
gcloud compute ssh gdb-bench-cpu-1 --project noetic-rh-train --zone us-central1-a --quiet --command \
  'cd ~/gdb-dev && tar --unlink-first --warning=no-unknown-keyword -xzf /tmp/kappa_sync.tgz && echo "synced $(tar -tzf /tmp/kappa_sync.tgz 2>/dev/null | wc -l) files to ~/gdb-dev"'
