#!/usr/bin/env bash
# Offline local firmware checker & optional importer (check-only by default).
# NEVER connects to the internet. NEVER writes to block devices.
set -euo pipefail

MODE="check"
SRC_DIR=""
MANIFEST="firmware-status.json"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --check) MODE="check"; shift ;;
    --src) SRC_DIR="$2"; shift 2 ;;
    --manifest) MANIFEST="$2"; shift 2 ;;
    *) echo "Usage: $0 [--check] --src <local_firmware_dir> [--manifest firmware-status.json]" >&2; exit 1 ;;
  esac
done

if [[ -z "$SRC_DIR" || ! -d "$SRC_DIR" ]]; then
  echo "ERROR: Please provide an existing local directory via --src" >&2
  exit 1
fi

python3 - "$SRC_DIR" "$MANIFEST" "$MODE" <<'PYEOF'
import json, sys
from pathlib import Path

src_dir = Path(sys.argv[1])
manifest_path = Path(sys.argv[2])
data = json.loads(manifest_path.read_text())

found, missing = [], []
for item in data["items"]:
    rel = item["path"].lstrip("/")
    candidate = src_dir / rel
    if candidate.is_file() and candidate.stat().st_size > 0:
        found.append(rel)
    else:
        missing.append(rel)

print(f"[local-firmware] Mode=CHECK-ONLY | Found={len(found)} | Missing={len(missing)}")
for f in found:
    print(f"  [OK]      {f}")
for m in missing:
    print(f"  [MISSING] {m}")
PYEOF
