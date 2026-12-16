#!/usr/bin/env bash
# Stops the Soul started by scripts/start.sh: SIGTERM (it finishes its current steps' bookkeeping), then SIGKILL
# after 30 s. Running jobs are taken over by any other node, or resume on the next start. The vault is sealed
# again on the next start unless auto-unseal is on.
#
# Usage: bash scripts/stop.sh
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"

PID="$(soul_pid)"
if [[ -z "$PID" ]]; then
    info "Soul is not running"
    exit 0
fi

kill -TERM "$PID" 2>/dev/null || true
for _ in $(seq 1 30); do
    if ! kill -0 "$PID" 2>/dev/null; then
        rm -f "$PID_FILE"
        info "Soul stopped"
        exit 0
    fi
    sleep 1
done
warn "Soul didn't stop in 30 s: forcing it"
kill -KILL "$PID" 2>/dev/null || true
rm -f "$PID_FILE"
info "Soul stopped (forced)"
