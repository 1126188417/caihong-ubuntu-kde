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
  apt ubuntu-keyring kmod python3 systemd systemd-sysv systemd-oomd dbus dbus-daemon dbus-user-session dbus-bin dbus-broker udev polkitd sudo ca-certificates locales tzdata
  network-manager bluez wpasupplicant pipewire pipewire-pulse wireplumber alsa-ucm-conf
  iio-sensor-proxy upower
  libgl1-mesa-dri mesa-vulkan-drivers
  gnome-session gnome-shell gnome-settings-daemon mutter
  yaru-theme-icon yaru-theme-gtk yaru-theme-gnome-shell
  nautilus gnome-console gnome-text-editor network-manager-gnome
  gnome-control-center gnome-software packagekit xdg-desktop-portal xdg-desktop-portal-gnome
  gdm3 gnome-power-manager gnome-shell-extension-ubuntu-dock
  fcitx5 fcitx5-rime fcitx5-chinese-addons fcitx5-config-qt
  fcitx5-frontend-gtk3 fcitx5-frontend-gtk4 fcitx5-frontend-qt6
  language-pack-zh-hans language-pack-gnome-zh-hans fonts-noto-cjk fonts-ubuntu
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
  --customize-hook='chroot "$1" apt-cache show --no-all-versions jq:arm64 > "$1/caihong-apt-check.txt"' \
  "$UBUNTU_SUITE" \
  "$ROOTFS_DIR" \
  "deb ${UBUNTU_MIRROR} ${UBUNTU_SUITE} main universe" \
  "deb ${UBUNTU_MIRROR} ${UBUNTU_SUITE}-updates main universe" \
  "deb ${UBUNTU_MIRROR} ${UBUNTU_SUITE}-security main universe"

echo "[rootfs] Applying overlay (GNOME Ubuntu orange #E95420, Fcitx5, First-boot, ZRAM)..."
rsync -a overlay/ "$ROOTFS_DIR/"

if [[ "${ENABLE_ZRAM_DEFAULT:-true}" != "true" ]]; then
  rm -f "$ROOTFS_DIR/etc/systemd/zram-generator.conf.d/60-caihong-8gb.conf"
fi

# Enable zh_CN.UTF-8 and en_US.UTF-8 cleanly in /etc/locale.gen before locale-gen
if [[ -f "$ROOTFS_DIR/etc/locale.gen" ]]; then
  sed -i 's/^# *zh_CN.UTF-8 UTF-8/zh_CN.UTF-8 UTF-8/' "$ROOTFS_DIR/etc/locale.gen"
  sed -i 's/^# *en_US.UTF-8 UTF-8/en_US.UTF-8 UTF-8/' "$ROOTFS_DIR/etc/locale.gen"
  chroot "$ROOTFS_DIR" locale-gen
fi
chroot "$ROOTFS_DIR" locale -a | grep -ix 'zh_CN.utf8'
chroot "$ROOTFS_DIR" update-locale LANG=zh_CN.UTF-8
# These groups must exist before firstboot runs useradd.
for grp in sudo video audio render netdev plugdev; do
  chroot "$ROOTFS_DIR" getent group "$grp" >/dev/null || chroot "$ROOTFS_DIR" groupadd --system "$grp"
done

# Query from within the target before mmdebstrap cleans package lists.
test -x "$ROOTFS_DIR/usr/bin/apt-cache"
test -x "$ROOTFS_DIR/usr/bin/apt-get"
mv "$ROOTFS_DIR/caihong-apt-check.txt" "$OUT_DIR/apt-arm64-query-sample.txt"
grep -Fx 'Architecture: arm64' "$OUT_DIR/apt-arm64-query-sample.txt"
grep -E '^(Package|Version|Architecture):' "$OUT_DIR/apt-arm64-query-sample.txt"
chroot "$ROOTFS_DIR" dpkg-query -W apt bluez packagekit gnome-shell gnome-control-center gnome-power-manager fcitx5
# Use the packaged broker for the system bus. Retain dbus-run-session
# for non-systemd clients and the disposable ARM container check.
test -s "$ROOTFS_DIR/usr/lib/systemd/system/dbus-broker.service"
ln -sfn /usr/lib/systemd/system/dbus-broker.service "$ROOTFS_DIR/etc/systemd/system/dbus.service"
chroot "$ROOTFS_DIR" dpkg-query -W dbus-broker xdg-desktop-portal xdg-desktop-portal-gnome
ln -sf /lib/systemd/system/graphical.target "$ROOTFS_DIR/etc/systemd/system/default.target"
mkdir -p "$ROOTFS_DIR/etc/systemd/system/multi-user.target.wants"
ln -sf /etc/systemd/system/caihong-firstboot.service \
  "$ROOTFS_DIR/etc/systemd/system/multi-user.target.wants/caihong-firstboot.service"

rm -f "$ROOTFS_DIR/etc/machine-id" "$ROOTFS_DIR/var/lib/dbus/machine-id"
: > "$ROOTFS_DIR/etc/machine-id"
rm -f "$ROOTFS_DIR/etc/ssh/ssh_host_"* "$ROOTFS_DIR/var/lib/systemd/random-seed"
rm -rf "$ROOTFS_DIR/var/log/"*.log "$ROOTFS_DIR/var/cache/apt/archives/"*.deb

chroot "$ROOTFS_DIR" dpkg-query -W -f='${Package}\t${Version}\t${Architecture}\n' | sort > "$OUT_DIR/packages.tsv"

echo "[rootfs] Generating firmware-status.json via scripts/firmware_tool.py (read-only check)..."
python3 scripts/firmware_tool.py \
  --check \
  --target "$ROOTFS_DIR" \
  --manifest "$ROOTFS_DIR/usr/share/caihong/firmware-manifest.json" \
  > "$OUT_DIR/firmware-status.json"

echo "[rootfs] Archiving clean rootfs preserving xattrs, ACLs, capabilities..."
tar --numeric-owner --xattrs --acls -C "$ROOTFS_DIR" -cf - . | zstd -T0 -9 -o "$OUT_DIR/ubuntu-rootfs.tar.zst"
(cd "$OUT_DIR" && sha256sum ubuntu-rootfs.tar.zst packages.tsv firmware-status.json > SHA256SUMS)
echo "[rootfs] Rootfs build complete."
