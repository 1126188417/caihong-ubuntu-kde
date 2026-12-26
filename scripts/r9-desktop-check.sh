#!/usr/bin/env bash
# Native ARM64 test only. Never start services or create accounts on the runner.
# GNOME iteration: install/wiring check inside a disposable nspawn container.
# GNOME Shell has no KWin-style --virtual headless mode, so no QEMU GUI startup
# is attempted here; this verifies the desktop is correctly installed and wired.
set -euo pipefail
if [[ "${1:-}" == "--guest" ]]; then
  echo "R9 guest pid=$$ container=${container:-unknown} detection=$(systemd-detect-virt --container || true)"
  [[ -f /r9-disposable && $$ -eq 2 && "${container:-}" == systemd-nspawn ]] || exit 23
  test -x /usr/bin/gnome-shell
  test -s /usr/share/wayland-sessions/gnome.desktop
  test -e /etc/systemd/system/display-manager.service
  test "$(basename "$(readlink /etc/systemd/system/display-manager.service)")" = gdm.service
  grep -qs '^Exec=gnome-session$' /usr/share/wayland-sessions/gnome.desktop
  { test -x /usr/bin/gnome-session || test -x /usr/lib/gnome-session/gnome-session-binary; }
  gnome-shell --version 2>/dev/null || true
  stat -c '%a %u:%g %n' / /usr /etc /etc/dbus-1 /run
  getent passwd messagebus
  ls -ld /usr/bin/dbus-* /etc/machine-id
  echo R9_GNOME_DESKTOP_CHECK=PASS
  exit 0
fi
[[ "$(uname -m)" == aarch64 && -n "${RUNNER_TEMP:-}" && "${GITHUB_ACTIONS:-}" == true ]] || exit 25
base=$(realpath "${1:?rootfs artifact directory required}")
(cd "$base" && sha256sum -c SHA256SUMS)
scratch=$(mktemp -d "$RUNNER_TEMP/r9-session.XXXXXXXX")
trap 'sudo rm -rf --one-file-system -- "$scratch"' EXIT
sudo tar --xattrs --acls --numeric-owner --zstd -xf "$base/ubuntu-rootfs.tar.zst" -C "$scratch"
sudo touch "$scratch/r9-disposable"
sudo install -m 0755 "$0" "$scratch/r9-check.sh"
sudo timeout -k 15 240 systemd-nspawn --quiet --register=no --as-pid2 --private-network --console=pipe \
  --directory="$scratch" /bin/bash /r9-check.sh --guest
