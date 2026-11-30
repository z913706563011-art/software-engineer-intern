#!/usr/bin/env bash
set -euo pipefail
repo=$(cd "$(dirname "$0")/../../.." && pwd)
repo=${AUDIT_VALIDATION_REPO:-$repo}
mkdir -p "$repo/.superpowers/sdd/audit-handoff"
runtime=$(mktemp -d "$repo/.superpowers/sdd/audit-handoff/linux.XXXXXXXX")
version=${1:-3.10}
image=${2:-python:$version-slim}
mkdir -p "$runtime/evidence"
docker run --rm --name "audit-linux-$(basename "$runtime" | tr '[:upper:].' '[:lower:]-')" \
  -v "$repo:/source:ro" -v "$runtime:/source/.local" -w /source \
  "$image" sh -c '
    python -m pip install --disable-pip-version-check -r requirements.txt > /source/.local/evidence/install.log 2>&1
    python -m pytest q1_api/ -q -p no:cacheprovider > /source/.local/evidence/tests.log 2>&1
    result=$?; tail -n 12 /source/.local/evidence/tests.log
    if [ "$result" -ne 0 ]; then exit "$result"; fi
    python q1_api/tests/live_acceptance.py --evidence-dir /source/.local/evidence/live > /source/.local/evidence/native.log 2>&1
    result=$?; tail -n 12 /source/.local/evidence/native.log
    exit "$result"
  '
printf '%s\n' "$runtime" > "$repo/.superpowers/sdd/audit-handoff/linux-$version-path.txt"
