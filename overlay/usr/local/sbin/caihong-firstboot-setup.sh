#!/usr/bin/env bash
set -euo pipefail
# Offline first-boot interactive user creation.
# Never creates hardcoded credentials, empty passwords, or root auto-login.
if awk -F: '$3 >= 1000 && $3 < 65534 {found=1} END {exit !found}' /etc/passwd; then
  exit 0
fi

echo "=== OnePlus Pad Pro Ubuntu 26.04 KDE 首次启动用户创建 ==="
read -rp "请输入新用户名 (小写字母/数字): " NEWUSER
if [[ ! "$NEWUSER" =~ ^[a-z][a-z0-9_-]{1,31}$ ]]; then
  echo "ERROR: 非法用户名" >&2
  exit 1
fi
useradd -m -G sudo,video,audio,render,netdev,plugdev -s /bin/bash "$NEWUSER"
echo "请为用户 $NEWUSER 设置密码："
passwd "$NEWUSER"
