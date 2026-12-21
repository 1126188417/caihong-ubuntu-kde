#!/usr/bin/env bash
set -euo pipefail

IN_DIR=""
REPORT_DIR=""
KERNEL_REF=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --input) IN_DIR="$2"; shift 2 ;;
    --report) REPORT_DIR="$2"; shift 2 ;;
    --kernel-ref) KERNEL_REF="$2"; shift 2 ;;
    *) echo "Unknown arg: $1" >&2; exit 1 ;;
  esac
done

mkdir -p "$REPORT_DIR"
source ./sources.lock

WORK_DIR="$(mktemp -d)"
trap 'rm -rf "$WORK_DIR"' EXIT

echo "[verify] Checking out pinned AOSP mkbootimg ($AOSP_MKBOOTIMG_COMMIT)..."
git init -q "$WORK_DIR/mkbootimg"
git -C "$WORK_DIR/mkbootimg" remote add origin "$AOSP_MKBOOTIMG_REPO"
git -C "$WORK_DIR/mkbootimg" fetch --depth=1 origin "$AOSP_MKBOOTIMG_COMMIT"
git -C "$WORK_DIR/mkbootimg" checkout -q --detach "$AOSP_MKBOOTIMG_COMMIT"
ACTUAL_MKBOOT_SHA="$(git -C "$WORK_DIR/mkbootimg" rev-parse HEAD)"
if [[ "$ACTUAL_MKBOOT_SHA" != "$AOSP_MKBOOTIMG_COMMIT" ]]; then
  echo "ERROR: mkbootimg checkout SHA ($ACTUAL_MKBOOT_SHA) != pinned ($AOSP_MKBOOTIMG_COMMIT)" >&2
  exit 1
fi

EXTRA_ARGS=()
if [[ -n "$KERNEL_REF" ]]; then
  EXTRA_ARGS+=(--kernel-ref "$KERNEL_REF")
fi

python3 scripts/verify_bundle.py \
  --input "$IN_DIR" \
  --report "$REPORT_DIR" \
  --sources-lock sources.lock \
  --mkbootimg-dir "$WORK_DIR/mkbootimg" \
  --run-semantic-negatives \
  "${EXTRA_ARGS[@]}"

echo "[verify] Running full unittest suite (capturing stdout & stderr)..."
python3 -m unittest discover -s tests -v 2>&1 | tee "$REPORT_DIR/tests.txt"

echo "[verify] All offline checks PASSED."
