#!/usr/bin/env bash
set -euo pipefail

IN_DIR=""
REPORT_DIR=""
KERNEL_REF=""
MKBOOTIMG_DIR=""
OFFLINE_ONLY=0
LIMITED_LOCAL=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --input) IN_DIR="$2"; shift 2 ;;
    --report) REPORT_DIR="$2"; shift 2 ;;
    --kernel-ref) KERNEL_REF="$2"; shift 2 ;;
    --mkbootimg-dir) MKBOOTIMG_DIR="$2"; shift 2 ;;
    --offline) OFFLINE_ONLY=1; shift ;;
    --limited-local) LIMITED_LOCAL=1; shift ;;
    *) echo "Unknown arg: $1" >&2; exit 1 ;;
  esac
done

mkdir -p "$REPORT_DIR"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if [[ -f "$IN_DIR/sources.lock" ]]; then
  LOCK_FILE="$IN_DIR/sources.lock"
elif [[ -f "./sources.lock" ]]; then
  LOCK_FILE="./sources.lock"
else
  echo "ERROR: sources.lock not found in $IN_DIR or current directory" >&2
  exit 1
fi
source "$LOCK_FILE"

WORK_DIR="$(mktemp -d)"
trap 'rm -rf "$WORK_DIR"' EXIT

if [[ -z "$MKBOOTIMG_DIR" && -f "$IN_DIR/tools/mkbootimg/unpack_bootimg.py" ]]; then
  MKBOOTIMG_DIR="$IN_DIR/tools/mkbootimg"
fi

if [[ -n "$MKBOOTIMG_DIR" ]]; then
  echo "[verify] Using local offline pinned mkbootimg at $MKBOOTIMG_DIR"
  if [[ ! -f "$MKBOOTIMG_DIR/unpack_bootimg.py" || ! -f "$MKBOOTIMG_DIR/mkbootimg.py" ]]; then
    echo "ERROR: Local mkbootimg directory incomplete: $MKBOOTIMG_DIR" >&2
    exit 1
  fi
  if [[ -f "$MKBOOTIMG_DIR/MKBOOTIMG_COMMIT" ]]; then
    LOCAL_SHA="$(tr -d '[:space:]' < "$MKBOOTIMG_DIR/MKBOOTIMG_COMMIT")"
    if [[ "$LOCAL_SHA" != "$AOSP_MKBOOTIMG_COMMIT" ]]; then
      echo "ERROR: Local mkbootimg commit ($LOCAL_SHA) != pinned ($AOSP_MKBOOTIMG_COMMIT)" >&2
      exit 1
    fi
  fi
else
  if (( OFFLINE_ONLY == 1 )); then
    echo "ERROR: --offline requested but no local pinned mkbootimg found in $IN_DIR/tools/mkbootimg" >&2
    exit 1
  fi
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
  MKBOOTIMG_DIR="$WORK_DIR/mkbootimg"
fi

VERIFY_PY="$SCRIPT_DIR/verify_bundle.py"
if [[ ! -f "$VERIFY_PY" && -f "$IN_DIR/verify_bundle.py" ]]; then
  VERIFY_PY="$IN_DIR/verify_bundle.py"
fi
if [[ ! -f "$VERIFY_PY" ]]; then
  echo "ERROR: verify_bundle.py not found; refusing to skip verification." >&2
  exit 1
fi

EXTRA_ARGS=()
if [[ -n "$KERNEL_REF" ]]; then
  EXTRA_ARGS+=(--kernel-ref "$KERNEL_REF")
fi

python3 "$VERIFY_PY" \
  --input "$IN_DIR" \
  --report "$REPORT_DIR" \
  --sources-lock "$LOCK_FILE" \
  --mkbootimg-dir "$MKBOOTIMG_DIR" \
  --run-semantic-negatives \
  "${EXTRA_ARGS[@]}"

TRIAL_VER_PY="$SCRIPT_DIR/verify_trial_candidate.py"
if [[ ! -f "$TRIAL_VER_PY" && -f "$IN_DIR/verify_trial_candidate.py" ]]; then
  TRIAL_VER_PY="$IN_DIR/verify_trial_candidate.py"
fi

if [[ -d "$IN_DIR/trial-usb" && ! -f "$IN_DIR/trial-usb/boot-trial-usb-v2.img" ]]; then
  echo "ERROR: trial-usb directory exists but boot-trial-usb-v2.img is missing; refusing to skip verification." >&2
  exit 1
fi

if [[ -f "$IN_DIR/trial-usb/boot-trial-usb-v2.img" ]]; then
  echo "[verify] 5. Independently unpacking & verifying standalone USB trial boot candidate..."
  if [[ ! -f "$TRIAL_VER_PY" ]]; then
    echo "ERROR: verify_trial_candidate.py missing; refusing to skip trial candidate verification." >&2
    exit 1
  fi
  TRIAL_EXTRA=()
  if [[ -n "$KERNEL_REF" ]]; then
    TRIAL_EXTRA+=(--kernel-ref "$KERNEL_REF")
  elif [[ -f "$IN_DIR/kernel-candidate.config" ]]; then
    TRIAL_EXTRA+=(--kernel-ref "$IN_DIR/kernel-candidate.config")
  fi
  if (( LIMITED_LOCAL == 1 )); then
    TRIAL_EXTRA+=(--limited-local)
  else
    TRIAL_EXTRA+=(--strict-delivery --run-trial-negatives --negatives-out "$REPORT_DIR/trial-negative-tests.json" --run-boot-repack-proof --repack-proof-out "$REPORT_DIR/boot-repack-synthetic-diff.json")
  fi
  python3 "$TRIAL_VER_PY" \
    --trial-dir "$IN_DIR/trial-usb" \
    --mkbootimg-dir "$MKBOOTIMG_DIR" \
    --install-boot-img "$IN_DIR/INSTALL-ONLY-DO-NOT-BOOT/boot-userdata-v2.img" \
    --require-trial-rootfs \
    --report-out "$REPORT_DIR/trial-candidate-verify.json" \
    "${TRIAL_EXTRA[@]}"
fi

if [[ -s "$IN_DIR/r9-module-report.json" ]]; then
  cp "$IN_DIR/r9-module-report.json" "$REPORT_DIR/"
fi
R8_DUAL_PY="$SCRIPT_DIR/verify_r8_dual_root.py"
# Legacy standalone bundles predate this contract. CI explicitly requires it.
R8_REQUIRED="$(python3 -c 'import json,sys; print(int(json.load(open(sys.argv[1])).get("r8_dual_audit") is True))' "$IN_DIR/manifest.json")"
if [[ "$R8_REQUIRED" == 1 || -n "${R8_EXPECT_ZRAM:-}" ]]; then
  echo "[verify] 6. Independently auditing installed and USB roots..."
  r8_args=()
  if [[ -n "${R8_EXPECT_ZRAM:-}" ]]; then
    r8_args+=(--zram "$R8_EXPECT_ZRAM")
  fi
  python3 "$R8_DUAL_PY" --bundle-dir "$IN_DIR" "${r8_args[@]}" \
    --report-out "$REPORT_DIR/r8-desktop-hardware-audit.json"
fi

if [[ -d "tests" ]]; then
  echo "[verify] Running full unittest suite (capturing stdout & stderr)..."
  python3 -m unittest discover -s tests -v 2>&1 | tee "$REPORT_DIR/tests.txt"
fi

echo "[verify] All offline checks PASSED."
