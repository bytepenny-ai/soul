#!/usr/bin/env bash
# Stops and starts Soul (scripts/stop.sh, scripts/start.sh).
set -euo pipefail
DIR="$(dirname "${BASH_SOURCE[0]}")"
bash "$DIR/stop.sh"
bash "$DIR/start.sh"
