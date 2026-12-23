#!/usr/bin/env bash
set -euo pipefail

OUT_DIR="out/preflight"
mkdir -p "$OUT_DIR"

source ./sources.lock

echo "[preflight] Runner architecture & resources"
{
  echo "timestamp_utc=$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  echo "uname=$(uname -a)"
  echo "arch=$(uname -m)"
  echo "cpus=$(nproc)"
  free -h
  df -h /
} | tee "$OUT_DIR/runner-info.txt"

echo "[preflight] Checking pinned GitHub Actions SHAs"
if grep -E "uses:.*@(v[0-9]|main|master)" .github/workflows/build.yml; then
  echo "ERROR: Unpinned action tag found in workflow!" >&2
  exit 1
fi

echo "[preflight] Verifying upstream repositories & pinned AOSP mkbootimg commit ($AOSP_MKBOOTIMG_COMMIT)"
probe_git() {
  local label="$1" attempt
  shift
  for attempt in 1 2 3; do
    echo "[preflight] $label attempt $attempt" >&2
    if GIT_TERMINAL_PROMPT=0 timeout --kill-after=5s 30s git "$@"; then
      return 0
    fi
    if (( attempt < 3 )); then sleep "$((attempt * 2))"; fi
  done
  echo "ERROR: $label failed after three attempts" >&2
  return 1
}
probe_git ubuntu ls-remote "$GEZEOW_UBUNTU_REPO" HEAD >/dev/null
probe_git rootfs ls-remote "$OSILVFE_ROOTFS_REPO" HEAD >/dev/null
probe_git linux ls-remote "$OSILVFE_LINUX_REPO" HEAD >/dev/null

if [[ ! "$AOSP_MKBOOTIMG_COMMIT" =~ ^[0-9a-f]{40}$ ]]; then
  echo "ERROR: AOSP_MKBOOTIMG_COMMIT in sources.lock is not a 40-char SHA: $AOSP_MKBOOTIMG_COMMIT" >&2
  exit 1
fi

WORK_DIR="$(mktemp -d)"
trap 'rm -rf "$WORK_DIR"' EXIT
git init -q "$WORK_DIR/mkbootimg"
git -C "$WORK_DIR/mkbootimg" remote add origin "$AOSP_MKBOOTIMG_REPO"
probe_git mkbootimg -C "$WORK_DIR/mkbootimg" fetch --depth=1 origin "$AOSP_MKBOOTIMG_COMMIT"
git -C "$WORK_DIR/mkbootimg" checkout -q --detach "$AOSP_MKBOOTIMG_COMMIT"
VERIFIED_MKBOOT_SHA="$(git -C "$WORK_DIR/mkbootimg" rev-parse HEAD)"
if [[ "$VERIFIED_MKBOOT_SHA" != "$AOSP_MKBOOTIMG_COMMIT" ]]; then
  echo "ERROR: Pinned AOSP mkbootimg mismatch: expected $AOSP_MKBOOTIMG_COMMIT, got $VERIFIED_MKBOOT_SHA" >&2
  exit 1
fi
echo "AOSP_MKBOOTIMG_VERIFIED_SHA=${VERIFIED_MKBOOT_SHA}" | tee "$OUT_DIR/resolved-pins.env"

KEYRING="/usr/share/keyrings/ubuntu-archive-keyring.gpg"
if [[ ! -f "$KEYRING" ]]; then
  echo "ERROR: Ubuntu archive keyring not found at $KEYRING (install ubuntu-keyring)" >&2
  exit 1
fi

echo "[preflight] Downloading & GPG-verifying Ubuntu Ports ${UBUNTU_SUITE} pockets..."
: > "$OUT_DIR/ubuntu-inrelease-gpg.txt"
for pocket in "${UBUNTU_SUITE}" "${UBUNTU_SUITE}-updates" "${UBUNTU_SUITE}-security"; do
  INREL="$OUT_DIR/${pocket}-InRelease"
  echo "[preflight] Downloading $pocket/InRelease"
  curl --connect-timeout 10 --max-time 30 --retry 2 --retry-max-time 60 --retry-connrefused -fsSL "${UBUNTU_MIRROR}/dists/${pocket}/InRelease" -o "$INREL"
  gpgv --keyring "$KEYRING" "$INREL" 2>&1 | tee -a "$OUT_DIR/ubuntu-inrelease-gpg.txt"
  sha256sum "$INREL" >> "$OUT_DIR/resolute-InRelease.sha256"
done

echo "[preflight] Preflight passed."
