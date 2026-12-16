#!/usr/bin/env bash
# Starts Soul in the background (log: data/logs/soul.log, PID: data/soul.pid). Settings come from data/.env.
# With auto-unseal on (Soul > Overview) it unseals itself; otherwise unseal it in pAIring's Soul > Overview.
#
# Usage: bash scripts/start.sh
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
cd "$APP_DIR"

if [[ -n "$(soul_pid)" ]]; then
    info "Soul is already running (pid $(soul_pid))"
    exit 0
fi
if [[ ! -x .venv/bin/python ]]; then
    err "No .venv: python3 -m venv .venv && .venv/bin/pip install -r requirements.txt"
    exit 1
fi

mkdir -p "$(dirname "$LOG_FILE")"
nohup .venv/bin/python run.py >> "$LOG_FILE" 2>&1 &
echo $! > "$PID_FILE"

for _ in $(seq 1 30); do
    if curl -s -m 2 "http://127.0.0.1:$PORT/api/health" > /dev/null 2>&1; then
        info "Soul started (pid $(cat "$PID_FILE")), http://127.0.0.1:$PORT, log $LOG_FILE"
        exit 0
    fi
    if ! is_soul_pid "$(cat "$PID_FILE")"; then
        rm -f "$PID_FILE"
        err "Soul stopped while starting; the end of $LOG_FILE:"
        tail -n 15 "$LOG_FILE"
        exit 1
    fi
    sleep 1
done
warn "Soul is running (pid $(cat "$PID_FILE")) but not answering yet; see $LOG_FILE"
