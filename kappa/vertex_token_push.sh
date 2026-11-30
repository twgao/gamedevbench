#!/usr/bin/env bash
# Runs on the workstation. Keeps a short-lived Vertex AI access token on the benchmark VM for Gemini runs.
# Usage: vertex_token_push.sh          write one token now
#        vertex_token_push.sh loop     write one every 15 minutes until stopped
# The token belongs to a service account that holds only roles/aiplatform.user; the caller needs
# roles/iam.serviceAccountTokenCreator on it. Nothing long-lived is stored: a token lasts one hour. It travels on
# standard input, never on a command line, and lands in ~/.config/kappa-gdb/vertex_token.json (mode 600), from
# where the benchmark stages it into each solver's private home (see gamedevbench/kappa/vertex_adc.py).
set -uo pipefail
PROJECT=${VERTEX_PROJECT:-noetic-rh-train}; LOCATION=${VERTEX_LOCATION:-global}
ACCOUNT=${VERTEX_SERVICE_ACCOUNT:-kappa-gdb-gemini@$PROJECT.iam.gserviceaccount.com}
VM=${BENCH_VM:-gdb-bench-cpu-1}; ZONE=${BENCH_ZONE:-us-central1-a}
push() {
  local token
  token=$(gcloud auth print-access-token --impersonate-service-account="$ACCOUNT" 2>/dev/null) || return 1
  [ ${#token} -gt 100 ] || return 1
  PROJECT=$PROJECT LOCATION=$LOCATION ACCOUNT=$ACCOUNT python3 -c 'import json, os, sys, time
print(json.dumps({"access_token": sys.stdin.read().strip(), "expires_at": int(time.time()) + 3500,
                  "project": os.environ["PROJECT"], "location": os.environ["LOCATION"], "email": os.environ["ACCOUNT"]}))' <<<"$token" |
    gcloud compute ssh "$VM" --project "$PROJECT" --zone "$ZONE" --quiet --command \
      'umask 077; d=~/.config/kappa-gdb; mkdir -p $d && cat > $d/vertex_token.json.tmp && mv $d/vertex_token.json.tmp $d/vertex_token.json && echo "token written $(date -u +%FT%TZ)"' 2>/dev/null
}
if [ "${1:-}" = loop ]; then
  while true; do push || echo "token push failed $(date -u +%FT%TZ)" >&2; sleep 900; done
else
  push
fi
