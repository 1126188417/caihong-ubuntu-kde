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

echo "[preflight] Verifying upstream repositories & resolving AOSP mkbootimg HEAD"
git ls-remote "$GEZEOW_UBUNTU_REPO" >/dev/null
git ls-remote "$OSILVFE_ROOTFS_REPO" >/dev/null
git ls-remote "$OSILVFE_LINUX_REPO" >/dev/null
MKBOOTIMG_SHA=$(git ls-remote "$AOSP_MKBOOTIMG_REPO" refs/heads/main | awk '{print $1}')
if [[ ! "$MKBOOTIMG_SHA" =~ ^[0-9a-f]{40}$ ]]; then
  echo "ERROR: Failed to resolve valid 40-char SHA for AOSP mkbootimg" >&2
  exit 1
fi
echo "AOSP_MKBOOTIMG_RESOLVED_SHA=${MKBOOTIMG_SHA}" | tee "$OUT_DIR/resolved-pins.env"

echo "[preflight] Checking Ubuntu Ports resolute InRelease signature availability"
curl -fsSL "${UBUNTU_MIRROR}/dists/${UBUNTU_SUITE}/InRelease" -o "$OUT_DIR/resolute-InRelease"
sha256sum "$OUT_DIR/resolute-InRelease" | tee "$OUT_DIR/resolute-InRelease.sha256"

echo "[preflight] Preflight passed."
