#!/usr/bin/env bash
# Is Soul running, answering, and is its vault open?
#
# Usage: bash scripts/status.sh
set -uo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"

PID="$(soul_pid)"
if [[ -z "$PID" ]]; then
    err "Soul: not running (start it: bash scripts/start.sh)"
    exit 1
fi
HEALTH="$(curl -s -m 3 "http://127.0.0.1:$PORT/api/health")"
if [[ -z "$HEALTH" ]]; then
    err "Soul: running (pid $PID), but not answering on port $PORT; see $LOG_FILE"
    exit 1
fi
VAULT="$(printf '%s' "$HEALTH" | sed -n 's/.*"vault":"\([a-z]*\)".*/\1/p')"
info "Soul: running (pid $PID), answering on port $PORT, vault $VAULT"
[[ "$VAULT" == "sealed" ]] && warn "Sealed: it takes no work until unsealed (pAIring > Soul > Overview)"
exit 0
