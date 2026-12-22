#!/bin/sh
# ==============================================================================
# Caihong External USB Trial Initramfs Entrypoint (/init)
# STATUS: OFFLINE_BOOT_CANDIDATE_NOT_HARDWARE_TESTED
#
# Strictly separate from INSTALL-ONLY-DO-NOT-BOOT/boot-userdata-v2.img.
# Guarantees fail-closed isolation from internal UFS / Arch Linux (userdata):
#   1. Checks all required runtime dependencies upfront (fail-closed if missing).
#   2. Refuses to boot if /proc/cmdline contains root=PARTLABEL=userdata.
#   3. Requires a UNIQUE, valid RFC-4122 caihong.trial_uuid=<UUID> kernel parameter
#      (rejects missing, duplicate, or malformed UUID before touching any device).
#   4. Loads required early-boot modular drivers listed in
#      /etc/trial-initramfs-modules.list BEFORE USB enumeration; fails closed if
#      modprobe, modules.dep, or any required module fails to load (built-in
#      drivers require no list entry and skip modprobe cleanly).
#   5. Uses sysfs-first USB bus filtering (zero blkid reads on internal UFS),
#      handles delayed USB enumeration, and rejects duplicate UUID / non-USB.
#   6. Mounts verified USB root strictly READ-ONLY with ext4 `ro,noload` FIRST
#      (zero journal replay writes) and audits marker, fstab, KDE automount,
#      udev/udisks UFS-hide rule, systemd GPT auto-generator mask, and /sbin/init
#      (with rootfs-confined symlink resolution).
#   7. Unmounts `ro,noload`, re-verifies exact medium identity (major:minor,
#      sysfs USB path, and UUID) to catch hot-swap or device-name reuse, then
#      mounts `rw,noatime` ONLY on that exact verified USB device.
#   8. Migrates /proc, /sys, /dev into /newroot and executes switch_root.
#   9. On ANY failure: NEVER falls back to internal UFS / PARTLABEL=userdata,
#      and NEVER drops to an unsupervised writable rescue shell.
# ==============================================================================
set -eu

export PATH="${TRIAL_PATH:-/usr/sbin:/usr/bin:/sbin:/bin}"
PROC_ROOT="${TRIAL_PROC_ROOT:-/proc}"
SYSFS_ROOT="${TRIAL_SYSFS_ROOT:-/sys}"
DEV_ROOT="${TRIAL_DEV_ROOT:-/dev}"
NEWROOT="${TRIAL_NEWROOT:-/newroot}"
GUARD_BIN="${TRIAL_GUARD_BIN:-/usr/local/sbin/trial_usb_guard.py}"
PYTHON_BIN="${TRIAL_PYTHON_BIN:-python3}"
BLKID_CMD="${TRIAL_BLKID_CMD:-blkid}"
MOUNT_CMD="${TRIAL_MOUNT_CMD:-mount}"
UMOUNT_CMD="${TRIAL_UMOUNT_CMD:-umount}"
SWITCH_ROOT_CMD="${TRIAL_SWITCH_ROOT_CMD:-switch_root}"
MODPROBE_CMD="${TRIAL_MODPROBE_CMD:-modprobe}"
MODULES_LIST="${TRIAL_MODULES_LIST:-/etc/trial-initramfs-modules.list}"
MODULES_ROOT="${TRIAL_MODULES_ROOT:-/lib/modules}"
KREL_OVERRIDE="${TRIAL_KREL:-}"
MAX_WAIT="${TRIAL_MAX_WAIT:-15}"
SLEEP_SECS="${TRIAL_SLEEP_SECS:-1}"
TEST_MODE="${TRIAL_TEST_MODE:-0}"
ERR_LOG="${TRIAL_ERR_LOG:-/tmp/trial-guard.err}"

MOUNTED_NEWROOT=0

fail_closed() {
  CODE="$1"
  MSG="$2"
  echo "[caihong-trial-init] FAIL-CLOSED [$CODE]: $MSG" >&2
  echo "[caihong-trial-init] Refusing fallback to internal UFS / PARTLABEL=userdata and refusing writable rescue shell." >&2
  if [ "$MOUNTED_NEWROOT" -eq 1 ]; then
    $UMOUNT_CMD "$NEWROOT" 2>/dev/null || true
    MOUNTED_NEWROOT=0
  fi
  if [ "$TEST_MODE" = "1" ]; then
    exit 1
  fi
  # PID 1 fail-closed halt without spawning an unsupervised writable shell
  if command -v poweroff >/dev/null 2>&1; then
    poweroff -f 2>/dev/null || true
  fi
  while :; do
    sleep 60
  done
}

# Step 0: Mount virtual API filesystems in real initramfs mode
if [ "$TEST_MODE" != "1" ]; then
  mkdir -p "$PROC_ROOT" "$SYSFS_ROOT" "$DEV_ROOT" /tmp /run
  $MOUNT_CMD -t proc proc "$PROC_ROOT" 2>/dev/null || true
  $MOUNT_CMD -t sysfs sysfs "$SYSFS_ROOT" 2>/dev/null || true
  $MOUNT_CMD -t devtmpfs devtmpfs "$DEV_ROOT" 2>/dev/null || true
  echo "[caihong-trial-init] PID=$$ starting in real initramfs mode"
fi

# Step 1: Verify required runtime dependencies exist
for req_cmd in "$PYTHON_BIN" "$BLKID_CMD" "$MOUNT_CMD" "$UMOUNT_CMD" "$SWITCH_ROOT_CMD"; do
  BIN_NAME="$(printf '%s' "$req_cmd" | awk '{print $1}')"
  if ! command -v "$BIN_NAME" >/dev/null 2>&1 && [ ! -x "$BIN_NAME" ]; then
    fail_closed "MISSING_DEPENDENCY" "Required runtime command not found or not executable: $BIN_NAME"
  fi
done

if [ ! -f "$GUARD_BIN" ]; then
  fail_closed "MISSING_GUARD" "Missing trial isolation guard at $GUARD_BIN"
fi

# Step 2: Inspect /proc/cmdline (hard reject userdata; require unique valid caihong.trial_uuid)
CMDLINE="$(cat "$PROC_ROOT/cmdline" 2>/dev/null || true)"
case " $CMDLINE " in
  *" root=PARTLABEL=userdata "*|*" PARTLABEL=userdata "*)
    fail_closed "FORBIDDEN_USERDATA_CMDLINE" "Forbidden userdata reference detected in cmdline"
    ;;
esac

TRIAL_UUID=""
UUID_COUNT=0
for tok in $CMDLINE; do
  case "$tok" in
    caihong.trial_uuid=*)
      UUID_COUNT=$((UUID_COUNT + 1))
      TRIAL_UUID="${tok#caihong.trial_uuid=}"
      ;;
  esac
done

if [ "$UUID_COUNT" -eq 0 ] || [ -z "$TRIAL_UUID" ]; then
  fail_closed "MISSING_TRIAL_UUID" "Missing required caihong.trial_uuid=<UUID> kernel parameter"
fi

if [ "$UUID_COUNT" -gt 1 ]; then
  fail_closed "DUPLICATE_TRIAL_UUID_PARAM" "Duplicate caihong.trial_uuid parameters detected in cmdline ($UUID_COUNT occurrences)"
fi

if ! printf '%s\n' "$TRIAL_UUID" | grep -Eq '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$'; then
  fail_closed "INVALID_TRIAL_UUID" "Malformed caihong.trial_uuid value: $TRIAL_UUID"
fi

# Step 2b: Load required early-boot modular drivers BEFORE USB enumeration (fail-closed on any error)
# Built-in drivers leave MODULES_LIST empty and skip modprobe cleanly.
if [ -f "$MODULES_LIST" ]; then
  REQ_MODS=""
  while IFS= read -r raw_mod; do
    mod_name="$(printf '%s' "$raw_mod" | awk '{print $1}')"
    case "$mod_name" in
      ""|\#*) continue ;;
    esac
    REQ_MODS="${REQ_MODS} ${mod_name}"
  done < "$MODULES_LIST"

  if [ -n "$REQ_MODS" ]; then
    MODPROBE_BIN="$(printf '%s' "$MODPROBE_CMD" | awk '{print $1}')"
    if ! command -v "$MODPROBE_BIN" >/dev/null 2>&1 && [ ! -x "$MODPROBE_BIN" ]; then
      fail_closed "MODPROBE_MISSING" "Required modular early-boot drivers listed ($REQ_MODS) but modprobe not found: $MODPROBE_BIN"
    fi
    if [ -n "$KREL_OVERRIDE" ]; then
      ACTIVE_KREL="$KREL_OVERRIDE"
    elif [ -r "$PROC_ROOT/sys/kernel/osrelease" ]; then
      IFS= read -r ACTIVE_KREL < "$PROC_ROOT/sys/kernel/osrelease" || ACTIVE_KREL=""
    elif command -v uname >/dev/null 2>&1; then
      ACTIVE_KREL="$(uname -r 2>/dev/null || true)"
    else
      ACTIVE_KREL=""
    fi
    if [ -z "$ACTIVE_KREL" ] || [ ! -f "$MODULES_ROOT/$ACTIVE_KREL/modules.dep" ]; then
      fail_closed "MODULES_DEP_MISSING" "Missing kernel module index $MODULES_ROOT/$ACTIVE_KREL/modules.dep for required modules:$REQ_MODS"
    fi
    for mod_name in $REQ_MODS; do
      if ! $MODPROBE_CMD "$mod_name" 2>"$ERR_LOG"; then
        fail_closed "MODULE_LOAD_FAILED" "Failed to load required early-boot module '$mod_name': $(cat "$ERR_LOG" 2>/dev/null || true)"
      fi
    done
  fi
fi

# Step 3: Sysfs-first USB enumeration + ro,noload marker probe (with bounded retry for delayed USB)
SELECTED_DEV=""
DEV_NAME=""
DEV_MAJOR_MINOR=""
RESOLVED_SYSFS=""
ATTEMPT=0

while [ "$ATTEMPT" -lt "$MAX_WAIT" ]; do
  ATTEMPT=$((ATTEMPT + 1))
  if OUT_JSON="$("$PYTHON_BIN" "$GUARD_BIN" enumerate-select \
      --expected-uuid "$TRIAL_UUID" \
      --sysfs-root "$SYSFS_ROOT" \
      --dev-root "$DEV_ROOT" \
      --blkid-cmd "$BLKID_CMD -o export" \
      --mount-cmd "$MOUNT_CMD -o ro,noload,nosuid,nodev,noexec" \
      --umount-cmd "$UMOUNT_CMD" 2>"$ERR_LOG")"; then
    SELECTED_DEV="$(printf '%s' "$OUT_JSON" | "$PYTHON_BIN" -c 'import json,sys; print(json.load(sys.stdin)["selected_device"])')"
    DEV_NAME="$(printf '%s' "$OUT_JSON" | "$PYTHON_BIN" -c 'import json,sys; print(json.load(sys.stdin)["dev_name"])')"
    DEV_MAJOR_MINOR="$(printf '%s' "$OUT_JSON" | "$PYTHON_BIN" -c 'import json,sys; print(json.load(sys.stdin)["dev_major_minor"])')"
    RESOLVED_SYSFS="$(printf '%s' "$OUT_JSON" | "$PYTHON_BIN" -c 'import json,sys; print(json.load(sys.stdin)["resolved_sysfs_path"])')"
    break
  fi
  if grep -Eq "UUID_DUPLICATE|UUID_INVALID|INTERNAL_USERDATA_FORBIDDEN|MARKER_" "$ERR_LOG" 2>/dev/null; then
    fail_closed "ISOLATION_REJECTED" "$(cat "$ERR_LOG")"
  fi
  if [ "$ATTEMPT" -lt "$MAX_WAIT" ]; then
    sleep "$SLEEP_SECS"
  fi
done

if [ -z "$SELECTED_DEV" ]; then
  fail_closed "USB_NOT_FOUND" "Timed out waiting for verified USB trial root UUID=$TRIAL_UUID: $(cat "$ERR_LOG" 2>/dev/null || true)"
fi

# Step 4: Mount verified USB root strictly READ-ONLY with ext4 noload FIRST (zero journal replay writes)
mkdir -p "$NEWROOT"
$MOUNT_CMD -o ro,noload,nosuid,nodev "$SELECTED_DEV" "$NEWROOT" \
  || fail_closed "RO_MOUNT_FAILED" "Failed to mount $SELECTED_DEV read-only (noload)"
MOUNTED_NEWROOT=1

# Step 5: Audit full trial rootfs isolation policies + marker + /sbin/init WHILE STRICTLY READ-ONLY
if ! "$PYTHON_BIN" "$GUARD_BIN" audit-rootfs --expected-uuid "$TRIAL_UUID" --rootfs "$NEWROOT" 2>"$ERR_LOG"; then
  fail_closed "ROOTFS_AUDIT_FAILED" "$(cat "$ERR_LOG" 2>/dev/null || echo 'Trial rootfs failed isolation audit')"
fi

# Step 6: Unmount ro,noload (ext4 cannot remount rw directly from noload), then re-verify exact medium identity
$UMOUNT_CMD "$NEWROOT" || fail_closed "RO_UMOUNT_FAILED" "Failed to unmount ro,noload $NEWROOT"
MOUNTED_NEWROOT=0

if ! "$PYTHON_BIN" "$GUARD_BIN" verify-medium \
    --dev-name "$DEV_NAME" \
    --expected-uuid "$TRIAL_UUID" \
    --expected-sysfs-path "$RESOLVED_SYSFS" \
    --expected-major-minor "$DEV_MAJOR_MINOR" \
    --sysfs-root "$SYSFS_ROOT" \
    --dev-root "$DEV_ROOT" \
    --blkid-cmd "$BLKID_CMD -o export" 2>"$ERR_LOG"; then
  fail_closed "MEDIUM_IDENTITY_CHANGED" "$(cat "$ERR_LOG" 2>/dev/null || echo 'USB medium changed before rw mount')"
fi

# Step 7: Mount exact verified USB medium rw,noatime ONLY after all ro,noload audits & identity checks pass
$MOUNT_CMD -o rw,noatime "$SELECTED_DEV" "$NEWROOT" \
  || fail_closed "RW_MOUNT_FAILED" "Failed to mount verified USB root $SELECTED_DEV rw"
MOUNTED_NEWROOT=1

# Step 8: Migrate API mounts and switch_root into isolated USB Ubuntu rootfs
mkdir -p "$NEWROOT/proc" "$NEWROOT/sys" "$NEWROOT/dev" "$NEWROOT/run"
$MOUNT_CMD --move "$PROC_ROOT" "$NEWROOT/proc" || fail_closed "MOUNT_MOVE_FAILED" "Failed to move /proc"
$MOUNT_CMD --move "$SYSFS_ROOT" "$NEWROOT/sys" || fail_closed "MOUNT_MOVE_FAILED" "Failed to move /sys"
$MOUNT_CMD --move "$DEV_ROOT" "$NEWROOT/dev" || fail_closed "MOUNT_MOVE_FAILED" "Failed to move /dev"

if [ "$TEST_MODE" != "1" ]; then
  echo "[caihong-trial-init] PID=$$ verified USB root=$SELECTED_DEV dev=$DEV_NAME uuid=$TRIAL_UUID sysfs=$RESOLVED_SYSFS; executing switch_root -> /sbin/init"
fi
exec $SWITCH_ROOT_CMD "$NEWROOT" /sbin/init
