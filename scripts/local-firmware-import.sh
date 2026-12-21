#!/usr/bin/env bash
set -euo pipefail
# Safe offline wrapper around scripts/firmware_tool.py.
# Default: read-only check; never touches network, host /lib/firmware, or block devices.
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec python3 "${SCRIPT_DIR}/firmware_tool.py" "$@"
