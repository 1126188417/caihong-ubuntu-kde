#!/usr/bin/env bash
# Native ARM64 test only. Never start services or create accounts on the runner.
set -euo pipefail
if [[ "${1:-}" == "--guest" ]]; then
  echo "R9 guest pid=$$ container=${container:-unknown} detection=$(systemd-detect-virt --container || true)"
  [[ -f /r9-disposable && $$ -eq 2 && "${container:-}" == systemd-nspawn ]] || exit 23
  ls -l /etc/systemd/system/{dbus,display-manager,default.target}* /etc/systemd/user/dbus* || true
  cat /etc/X11/default-display-manager || true
  cat /usr/share/wayland-sessions/*.desktop | grep -E '^(Exec|TryExec)=' || true
  ls -l /usr/bin/{weston,kwin_wayland,sddm*,startplasma*,Xwayland} /usr/share/sddm/themes || true
  grep -hE '^(CompositorCommand|DisplayServer|Current|GreeterEnvironment|InputMethod)=' /usr/lib/sddm/sddm.conf.d/* /etc/sddm.conf.d/* /etc/sddm.conf 2>/dev/null || true
  sddm --example-config 2>/dev/null | grep -E '^(CompositorCommand|DisplayServer|Current|GreeterEnvironment|InputMethod)=' || true
  stat -c '%a %u:%g %n' / /usr /etc /etc/dbus-1 /run
  getent passwd messagebus
  ls -ld /usr/bin/dbus-* /etc/machine-id /usr/bin/kwin*
  export LC_ALL=C
  if [[ ! -s /etc/machine-id ]]; then dbus-uuidgen > /etc/machine-id; fi
  mkdir -p /run/dbus
  dbus-daemon --system --fork --nopidfile
  busctl --system --no-pager list >/dev/null
  echo 'R9_SYSTEM_BUS_CONTAINER=PASS'
  # Only in a private-network, disposable runner container. No password is saved or logged.
  python3 /r9-user-test.py
  uid=$(id -u r9guest)
  install -d -m 0700 -o r9guest -g r9guest /run/user/"$uid"
  cd /home/r9guest
  exec runuser -u r9guest -- env -i HOME=/home/r9guest USER=r9guest LOGNAME=r9guest \
      LANG=C.UTF-8 PATH=/usr/local/bin:/usr/bin:/bin XDG_RUNTIME_DIR=/run/user/"$uid" \
      XDG_SESSION_TYPE=wayland XDG_CURRENT_DESKTOP=KDE KDE_SESSION_VERSION=6 KDE_FULL_SESSION=true \
      LIBGL_ALWAYS_SOFTWARE=1 QT_QUICK_BACKEND=software KWIN_COMPOSE=Q \
      dbus-run-session -- bash /r9-check.sh --session
fi
if [[ "${1:-}" == "--session" ]]; then
  [[ $(id -un) == r9guest && -f /r9-disposable ]] || exit 24
  trap 'for log in /tmp/r9-*.log; do test ! -f "$log" || tail -35 "$log"; done' EXIT
  kwin_wayland --version
  kwin_wayland --help | grep -E 'virtual|width|height|socket'
  kwin_wayland --virtual --width 1280 --height 800 --socket wayland-r9 >/tmp/r9-kwin.log 2>&1 &
  kwin=$!
  export WAYLAND_DISPLAY=wayland-r9
  for i in {1..45}; do
    kill -0 "$kwin"
    [[ ! -S "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY" ]] || break
    sleep 1
  done
  test -S "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY"
  export QT_QPA_PLATFORM=wayland
  dbus-update-activation-environment WAYLAND_DISPLAY QT_QPA_PLATFORM XDG_RUNTIME_DIR XDG_SESSION_TYPE XDG_CURRENT_DESKTOP
  plasmashell --version
  plasmashell >/tmp/r9-plasma.log 2>&1 &
  shellpid=$!
  for i in {1..60}; do
    kill -0 "$kwin" "$shellpid"
    if busctl --user --timeout=3s call org.kde.plasmashell /PlasmaShell org.freedesktop.DBus.Peer Ping 2>/dev/null; then break; fi
    sleep 1
  done
  sleep 5
  kill -0 "$kwin" "$shellpid"
  busctl --user --timeout=10s call org.kde.KWin /KWin org.freedesktop.DBus.Peer Ping
  busctl --user --timeout=10s call org.kde.plasmashell /PlasmaShell org.freedesktop.DBus.Peer Ping
  busctl --user --timeout=15s call org.kde.ActivityManager /ActivityManager org.freedesktop.DBus.Peer Ping
  echo R9_ACTIVITY_MANAGER=PASS
  kscreen-doctor -j > /tmp/r9-outputs.json
  python3 - <<'PY'
import json
outputs=json.load(open('/tmp/r9-outputs.json'))['outputs']
assert any(o.get('enabled') and o.get('connected') for o in outputs), 'No enabled virtual display'
print('R9_VIRTUAL_OUTPUTS', len(outputs))
PY
  echo R9_KWIN_PLASMASHELL_DBUS=PASS
  greeter=$(command -v sddm-greeter-qt6 || command -v sddm-greeter)
  QT_QPA_PLATFORM=wayland "$greeter" --test-mode --theme /usr/share/sddm/themes/breeze >/tmp/r9-greeter.log 2>&1 &
  pid=$!
  sleep 10
  tail -30 /tmp/r9-greeter.log
  kill -0 "$pid"
  if grep -Ei 'failed to load|module .* is not installed|is unavailable|fallback theme|cannot load' /tmp/r9-greeter.log; then exit 28; fi
  echo R9_GREETER_PROCESS=ALIVE
  trap - EXIT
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
sudo install -m 0644 scripts/r9-user-test.py "$scratch/r9-user-test.py"
sudo timeout -k 15 240 systemd-nspawn --quiet --register=no --as-pid2 --private-network --console=pipe \
  --directory="$scratch" /bin/bash /r9-check.sh --guest
