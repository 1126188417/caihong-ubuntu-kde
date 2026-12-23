#!/usr/bin/env bash
# Native ARM64 test only. Never start services or create accounts on the runner.
set -euo pipefail
if [[ "${1:-}" == "--guest" ]]; then
  echo "R9 guest pid=$$ container=${container:-unknown} detection=$(systemd-detect-virt --container || true)"
  [[ -f /r9-disposable && $$ -eq 2 && "${container:-}" == systemd-nspawn ]] || exit 23
  test -x /usr/bin/startplasma-wayland
  test -s /usr/share/sddm/themes/breeze/Main.qml
  test -e /etc/systemd/system/display-manager.service
  test "$(basename "$(readlink /etc/systemd/system/display-manager.service)")" = sddm.service
  grep -qs '^TryExec=/usr/bin/startplasma-wayland$' /usr/share/wayland-sessions/*.desktop
  stat -c '%a %u:%g %n' / /usr /etc /etc/dbus-1 /run
  getent passwd messagebus
  ls -ld /usr/bin/dbus-* /etc/machine-id /usr/bin/kwin*
  export LC_ALL=C
  if [[ ! -s /etc/machine-id ]]; then dbus-uuidgen > /etc/machine-id; fi
  mkdir -p /run/dbus
  test ! -e /dev/dri
  mkdir /dev/dri
  echo R9_TEST_DRI_DIRECTORY=EMPTY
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
      XDG_SESSION_TYPE=wayland \
      LIBGL_ALWAYS_SOFTWARE=1 QT_QUICK_BACKEND=software KWIN_COMPOSE=Q \
      dbus-run-session -- bash /r9-check.sh --session
fi
if [[ "${1:-}" == "--session" ]]; then
  [[ $(id -un) == r9guest && -f /r9-disposable ]] || exit 24
  trap 'for log in /tmp/r9-*.log; do test ! -f "$log" || tail -35 "$log"; done' EXIT
  conf=/etc/sddm.conf.d/10-caihong-wayland.conf
  grep -qx DisplayServer=wayland "$conf"
  grep -qx Current=breeze "$conf"
  command_line=$(sed -n 's/^CompositorCommand=//p' "$conf")
  [[ "$command_line" == '/usr/bin/kwin_wayland --no-lockscreen --no-global-shortcuts' ]]
  read -r -a compositor <<< "$command_line"
  echo "R9_SDDM_WAYLAND=$command_line"
  "${compositor[@]}" --virtual --width 1280 --height 800 --socket wayland-r9 >/tmp/r9-kwin.log 2>&1 &
  kwin=$!
  export WAYLAND_DISPLAY=wayland-r9
  for i in {1..45}; do
    kill -0 "$kwin"
    [[ ! -S "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY" ]] || break
    sleep 1
  done
  test -S "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY"
  export QT_QPA_PLATFORM=wayland
  export XDG_CURRENT_DESKTOP=KDE KDE_SESSION_VERSION=6 KDE_FULL_SESSION=true
  dbus-update-activation-environment KDE_SESSION_VERSION KDE_FULL_SESSION WAYLAND_DISPLAY QT_QPA_PLATFORM XDG_RUNTIME_DIR XDG_SESSION_TYPE XDG_CURRENT_DESKTOP
  cat /usr/share/sddm/themes/breeze/SessionButton.qml
  ls -la /usr/share/wayland-sessions/
  cp -r /usr/share/sddm/themes/breeze /tmp/test-breeze
  python3 - <<'PY2'
from pathlib import Path
p=Path('/tmp/test-breeze/Main.qml')
s=p.read_text()
i=s.rindex('}')
p.write_text(s[:i]+"""
    Timer {
        running: true
        interval: 3500
        onTriggered: {
           console.log("R9_SESSION_LAST", sessionModel.lastIndex)
           console.log("R9_SESSION_ROWS", sessionModel.rowCount())
        }
    }
"""+s[i:])
PY2
  greeter=$(command -v sddm-greeter-qt6 || command -v sddm-greeter)
  QT_QPA_PLATFORM=wayland "$greeter" --test-mode --theme /tmp/test-breeze >/tmp/r9-greeter.log 2>&1 &
  pid=$!
  sleep 8
  tail -25 /tmp/r9-greeter.log
  kill -0 "$pid"
  grep -q 'breeze/Main.qml' /tmp/r9-greeter.log
  if grep -Ei 'failed to load|module .* is not installed|is unavailable|fallback theme|cannot load' /tmp/r9-greeter.log; then exit 28; fi
  echo R9_BREEZE_TEST_PROCESS=ALIVE
  kill "$pid"
  wait "$pid" || true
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
  busctl --user --timeout=15s call org.freedesktop.impl.portal.desktop.kde /org/freedesktop/portal/desktop org.freedesktop.DBus.Peer Ping
  echo R9_KDE_PORTAL=PASS
  kscreen-doctor -j > /tmp/r9-outputs.json
  python3 - <<'PY'
import json
outputs=json.load(open('/tmp/r9-outputs.json'))['outputs']
assert any(o.get('enabled') and o.get('connected') for o in outputs), 'No enabled virtual display'
print('R9_VIRTUAL_OUTPUTS', len(outputs))
PY
  echo R9_KWIN_PLASMASHELL_DBUS=PASS
  trap - EXIT
  exit 0
fi
[[ "$(uname -m)" == aarch64 && -n "${RUNNER_TEMP:-}" && "${GITHUB_ACTIONS:-}" == true ]] || exit 25
base=$(realpath "${1:?rootfs artifact directory required}")
(cd "$base" && sha256sum -c SHA256SUMS)
scratch=$(mktemp -d "$RUNNER_TEMP/r9-session.XXXXXXXX")
trap 'sudo rm -rf --one-file-system -- "$scratch"' EXIT
sudo tar --xattrs --acls --numeric-owner --zstd -xf "$base/ubuntu-rootfs.tar.zst" -C "$scratch"
sudo install -m 0644 scripts/r9-sddm.conf "$scratch/etc/sddm.conf.d/10-caihong-wayland.conf"
sudo touch "$scratch/r9-disposable"
sudo install -m 0755 "$0" "$scratch/r9-check.sh"
sudo install -m 0644 scripts/r9-user-test.py "$scratch/r9-user-test.py"
sudo timeout -k 15 240 systemd-nspawn --quiet --register=no --as-pid2 --private-network --console=pipe \
  --directory="$scratch" /bin/bash /r9-check.sh --guest
