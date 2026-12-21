#!/usr/bin/env bash
set -euo pipefail
# Production wrapper for isolated USB trial-root selection & fstab/automount auditing.
# Fail-closed: never falls back to internal UFS / PARTLABEL=userdata.
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec python3 "$SCRIPT_DIR/trial_usb_guard.py" "$@"
