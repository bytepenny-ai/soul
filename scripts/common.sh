#!/usr/bin/env bash
# Shared by Soul's scripts: paths, messages, and "is the saved PID really this Soul?" (after a crash a stale PID can
# belong to another program, which must never be stopped or mistaken for Soul).

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PID_FILE="${SOUL_PID_FILE:-$APP_DIR/data/soul.pid}"
LOG_FILE="${SOUL_LOG_FILE:-$APP_DIR/data/logs/soul.log}"
PORT="${SOUL_PORT:-8430}"

if [ -t 1 ]; then G=$'\033[32m'; Y=$'\033[33m'; R=$'\033[31m'; N=$'\033[0m'; else G=""; Y=""; R=""; N=""; fi
info() { printf '%sINFO:%s %s\n' "$G" "$N" "$*"; }
warn() { printf '%sWARN:%s %s\n' "$Y" "$N" "$*"; }
err() { printf '%sERROR:%s %s\n' "$R" "$N" "$*"; }

# True when PID runs this install's run.py (its working directory is APP_DIR).
is_soul_pid() {
    local pid="$1"
    [[ -n "$pid" ]] && kill -0 "$pid" 2>/dev/null || return 1
    tr '\0' ' ' < "/proc/$pid/cmdline" 2>/dev/null | grep -q "run.py" || return 1
    [[ "$(readlink "/proc/$pid/cwd" 2>/dev/null)" == "$APP_DIR" ]]
}

# The running Soul's PID, or nothing. Clears a stale PID file.
soul_pid() {
    [[ -f "$PID_FILE" ]] || return 0
    local pid
    pid="$(cat "$PID_FILE")"
    if is_soul_pid "$pid"; then
        echo "$pid"
    else
        rm -f "$PID_FILE"
    fi
}
