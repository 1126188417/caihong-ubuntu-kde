#!/usr/bin/env bash
set -euo pipefail
umask 077
# Offline first-boot interactive user creation on TTY1.
# NOTE: Because the tablet has a single USB-C port (occupied by the trial USB root),
# use either a USB-C hub with a wired USB keyboard coexisting on the same USB bus
# or the OnePlus Pogo wired keyboard on TTY1. Bluetooth and SDDM virtual keyboards
# are NOT assumed available on TTY1.
# Never creates hardcoded credentials, empty passwords, root auto-login, or password logs.

PASSWD_FILE="${CAIHONG_PASSWD_FILE:-/etc/passwd}"
USERADD_CMD="${CAIHONG_USERADD_CMD:-useradd}"
PASSWD_CMD="${CAIHONG_PASSWD_CMD:-passwd}"
USERDEL_CMD="${CAIHONG_USERDEL_CMD:-userdel}"
MAX_ATTEMPTS="${CAIHONG_MAX_ATTEMPTS:-5}"

if awk -F: '$3 >= 1000 && $3 < 65534 {found=1} END {exit !found}' "$PASSWD_FILE"; then
  exit 0
fi

echo "=== OnePlus Pad Pro Ubuntu 26.04 GNOME 首次启动用户创建 ==="
echo "提示：TTY1 首次向导需要通过 USB-C 扩展坞外接有线键盘或 Pogo 触点键盘输入；不依赖蓝牙或触控软键盘。"

attempt=0
while (( attempt < MAX_ATTEMPTS )); do
  attempt=$((attempt + 1))
  if ! read -rp "请输入新用户名 (小写字母开头，2-32位字母/数字/_/-): " NEWUSER; then
    echo "ERROR: 输入流结束，无法创建用户。" >&2
    exit 1
  fi

  if [[ ! "$NEWUSER" =~ ^[a-z][a-z0-9_-]{1,31}$ ]]; then
    echo "WARN: 非法用户名 '$NEWUSER'，请重试 (${attempt}/${MAX_ATTEMPTS})。" >&2
    continue
  fi

  if ! "$USERADD_CMD" -m -G sudo,video,audio,render,netdev,plugdev -s /bin/bash "$NEWUSER"; then
    echo "WARN: useradd 创建 '$NEWUSER' 失败，请重试 (${attempt}/${MAX_ATTEMPTS})。" >&2
    continue
  fi

  pw_ok=0
  for pw_try in 1 2 3; do
    echo "请为用户 $NEWUSER 设置密码 (尝试 ${pw_try}/3)："
    if "$PASSWD_CMD" "$NEWUSER"; then
      pw_ok=1
      break
    fi
    echo "WARN: 密码设置失败或两次输入不一致，请重试。" >&2
  done

  if (( pw_ok == 1 )); then
    echo "用户 $NEWUSER 创建并设置密码成功。"
    exit 0
  fi

  # Roll back passwordless/locked account so the system is never left in an unbootable lockout state.
  echo "ERROR: 密码连续 3 次设置失败，正在回滚未完成账号 $NEWUSER..." >&2
  "$USERDEL_CMD" -r "$NEWUSER" >/dev/null 2>&1 || true
done

echo "ERROR: 超过最大尝试次数 ($MAX_ATTEMPTS)，首次用户创建未完成。" >&2
exit 1
