#!/usr/bin/env bash
set -euo pipefail

OUT_DIR=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --out) OUT_DIR="$2"; shift 2 ;;
    *) echo "Unknown arg: $1" >&2; exit 1 ;;
  esac
done

mkdir -p "$OUT_DIR"
OUT_DIR="$(cd "$OUT_DIR" && pwd)"
source ./sources.lock

if [[ "$(uname -m)" != "aarch64" ]]; then
  echo "ERROR: rootfs.sh requires native aarch64 runner (got $(uname -m))." >&2
  exit 1
fi

WORK_DIR="$(mktemp -d)"
ROOTFS_DIR="$WORK_DIR/rootfs"
mkdir -p "$ROOTFS_DIR"
trap 'rm -rf "$WORK_DIR"' EXIT

PKGS=(
  systemd systemd-sysv dbus udev polkitd sudo ca-certificates locales tzdata
  network-manager bluez wpasupplicant pipewire pipewire-pulse wireplumber
  libgl1-mesa-dri mesa-vulkan-drivers
  plasma-desktop plasma-workspace kwin-wayland
  dolphin konsole plasma-discover packagekit
  sddm sddm-theme-breeze powerdevil kscreen
  fcitx5 fcitx5-rime fcitx5-chinese-addons fcitx5-frontend-gtk3 fcitx5-frontend-gtk4 fcitx5-frontend-qt6
  fonts-noto-cjk fonts-ubuntu yaru-theme-icon
  systemd-zram-generator
  curl jq file less vim-tiny
)
PKG_CSV=$(IFS=,; echo "${PKGS[*]}")

echo "[rootfs] Running mmdebstrap for Ubuntu ${UBUNTU_SUITE} (${UBUNTU_ARCH})..."
mmdebstrap \
  --arch="$UBUNTU_ARCH" \
  --variant=minbase \
  --components="main,universe" \
  --include="$PKG_CSV" \
  --dpkgopt='path-exclude=/usr/share/doc/*' \
  --customize-hook='chroot "$1" locale-gen zh_CN.UTF-8 en_US.UTF-8 || true' \
  "$UBUNTU_SUITE" \
  "$ROOTFS_DIR" \
  "deb ${UBUNTU_MIRROR} ${UBUNTU_SUITE} main universe" \
  "deb ${UBUNTU_MIRROR} ${UBUNTU_SUITE}-updates main universe" \
  "deb ${UBUNTU_MIRROR} ${UBUNTU_SUITE}-security main universe"

echo "[rootfs] Applying overlay (KDE Ubuntu orange #E95420, PowerDevil, Fcitx5, First-boot, ZRAM)..."
rsync -a overlay/ "$ROOTFS_DIR/"

if [[ "${ENABLE_ZRAM_DEFAULT:-true}" != "true" ]]; then
  rm -f "$ROOTFS_DIR/etc/systemd/zram-generator.conf.d/60-caihong-8gb.conf"
fi

ln -sf /lib/systemd/system/graphical.target "$ROOTFS_DIR/etc/systemd/system/default.target"
mkdir -p "$ROOTFS_DIR/etc/systemd/system/multi-user.target.wants"
ln -sf /etc/systemd/system/caihong-firstboot.service \
  "$ROOTFS_DIR/etc/systemd/system/multi-user.target.wants/caihong-firstboot.service"

rm -f "$ROOTFS_DIR/etc/machine-id" "$ROOTFS_DIR/var/lib/dbus/machine-id"
: > "$ROOTFS_DIR/etc/machine-id"
rm -f "$ROOTFS_DIR/etc/ssh/ssh_host_"* "$ROOTFS_DIR/var/lib/systemd/random-seed"
rm -rf "$ROOTFS_DIR/var/log/"*.log "$ROOTFS_DIR/var/cache/apt/archives/"*.deb

chroot "$ROOTFS_DIR" dpkg-query -W -f='${Package}\t${Version}\t${Architecture}\n' | sort > "$OUT_DIR/packages.tsv"

python3 - "$ROOTFS_DIR" "$OUT_DIR/firmware-status.json" <<'PYEOF'
import json, sys
from pathlib import Path

rootfs = Path(sys.argv[1])
out_json = Path(sys.argv[2])
manifest = json.loads((rootfs / "usr/share/caihong/firmware-manifest.json").read_text())

results = []
for item in manifest["items"]:
    p = rootfs / item["path"].lstrip("/")
    status = "PRESENT" if p.exists() and p.stat().st_size > 0 else item.get("default_missing_status", "MISSING")
    results.append({**item, "status": status})

summary = {
    "target": "oneplus,caihong",
    "missing_count": sum(1 for r in results if r["status"] in ("MISSING", "LOCAL_ONLY")),
    "items": results,
}
out_json.write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n")
PYEOF

echo "[rootfs] Archiving clean rootfs preserving xattrs, ACLs, capabilities..."
tar --numeric-owner --xattrs --acls -C "$ROOTFS_DIR" -cf - . | zstd -T0 -9 -o "$OUT_DIR/ubuntu-rootfs.tar.zst"
(cd "$OUT_DIR" && sha256sum ubuntu-rootfs.tar.zst packages.tsv firmware-status.json > SHA256SUMS)
echo "[rootfs] Rootfs build complete."
