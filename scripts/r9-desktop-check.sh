#!/usr/bin/env bash
# Native ARM64 test only. Never start services or create accounts on the runner.
# GNOME iteration: install/wiring check inside a disposable nspawn container.
# GNOME Shell has no KWin-style --virtual headless mode, so no QEMU GUI startup
# is attempted here; this verifies the desktop is correctly installed and wired.
set -euo pipefail
if [[ "${1:-}" == "--guest" ]]; then
  echo "R9 guest pid=$$ container=${container:-unknown} detection=$(systemd-detect-virt --container || true)"
  [[ -f /r9-disposable && $$ -eq 2 && "${container:-}" == systemd-nspawn ]] || exit 23
  fail=0
  chk() { if eval "$1"; then echo "PASS: $1"; else echo "FAIL: $1"; fail=1; fi; }
  chk 'test -x /usr/bin/gnome-shell'
  chk 'test -s /usr/share/wayland-sessions/gnome.desktop'
  chk '{ test -x /usr/bin/gnome-session || test -x /usr/lib/gnome-session/gnome-session-binary; }'
  chk '{ test -f /usr/lib/systemd/system/gdm.service || test -f /lib/systemd/system/gdm.service; }'
  echo "INFO: display-manager.service -> $(readlink /etc/systemd/system/display-manager.service 2>/dev/null || echo '(missing)')"
  echo "INFO: gnome-shell version: $(/usr/bin/gnome-shell --version 2>&1 | head -1)"
  echo "INFO: ls /usr/bin/gnome-shell:"; ls -l /usr/bin/gnome-shell 2>&1 | head -2
  echo "INFO: ls /usr/share/wayland-sessions/:"; ls -l /usr/share/wayland-sessions/ 2>&1 | head -8
  echo "INFO: ls gdm.service:"; ls -l /usr/lib/systemd/system/gdm.service /lib/systemd/system/gdm.service 2>&1 | head -3
  stat -c 'STAT %a %u:%g %n' / /usr /etc /run 2>&1 || true
  getent passwd messagebus >/dev/null 2>&1 && echo "INFO: messagebus user present" || echo "INFO: messagebus user MISSING"
  [[ $fail -eq 0 ]] || { echo "R9_GNOME_DESKTOP_CHECK=FAIL"; exit 1; }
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
