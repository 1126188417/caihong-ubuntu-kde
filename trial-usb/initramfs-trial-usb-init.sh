#!/bin/sh
# ==============================================================================
# Caihong External USB Trial Initramfs Entrypoint
# STATUS: OFFLINE_AUDIT_CANDIDATE_NOT_BOOT_TESTED
#
# Strictly separate from INSTALL-ONLY-DO-NOT-BOOT/boot-userdata-v2.img.
# Guarantees fail-closed isolation from internal UFS / Arch Linux (userdata):
#   1. Refuses to boot if /proc/cmdline contains root=PARTLABEL=userdata.
#   2. Requires explicit caihong.trial_uuid=<UUID> kernel parameter.
#   3. Enumerates /sys/class/block & blkid via trial_usb_guard.py enumerate-select,
#      enforcing USB bus topology, unique UUID, and marker bound to the exact /dev node.
#   4. Audits trial /etc/fstab and KDE automount policy BEFORE switch_root.
#   5. NEVER falls back to internal UFS or PARTLABEL=userdata on any error.
# ==============================================================================
set -eu

export PATH="/usr/sbin:/usr/bin:/sbin:/bin"
GUARD_BIN="/usr/local/sbin/trial_usb_guard.py"

fail_closed() {
  echo "[caihong-trial-init] FAIL-CLOSED: $1" >&2
  echo "[caihong-trial-init] Refusing fallback to internal UFS / PARTLABEL=userdata." >&2
  exec /bin/sh
}

mount -t proc proc /proc 2>/dev/null || true
mount -t sysfs sysfs /sys 2>/dev/null || true
mount -t devtmpfs devtmpfs /dev 2>/dev/null || true

CMDLINE="$(cat /proc/cmdline 2>/dev/null || true)"

# Hard safety gate: trial initramfs MUST reject any userdata root parameter
case " $CMDLINE " in
  *" root=PARTLABEL=userdata "*|*" PARTLABEL=userdata "*)
    fail_closed "Forbidden userdata reference detected in /proc/cmdline"
    ;;
esac

TRIAL_UUID=""
for tok in $CMDLINE; do
  case "$tok" in
    caihong.trial_uuid=*)
      TRIAL_UUID="${tok#caihong.trial_uuid=}"
      ;;
  esac
done

if [ -z "$TRIAL_UUID" ]; then
  fail_closed "Missing required caihong.trial_uuid=<UUID> kernel parameter"
fi

if [ ! -f "$GUARD_BIN" ]; then
  fail_closed "Missing trial isolation guard at $GUARD_BIN"
fi

SELECTED_DEV=""
ATTEMPT=0
MAX_WAIT=15
while [ "$ATTEMPT" -lt "$MAX_WAIT" ]; do
  ATTEMPT=$((ATTEMPT + 1))
  if OUT_JSON="$(python3 "$GUARD_BIN" enumerate-select --expected-uuid "$TRIAL_UUID" 2>/tmp/trial-guard.err)"; then
    SELECTED_DEV="$(printf '%s' "$OUT_JSON" | python3 -c 'import json,sys; print(json.load(sys.stdin)["selected_device"])')"
    break
  fi
  # Duplicate UUID or internal UFS collision must fail immediately without retrying
  if grep -Eq "UUID_DUPLICATE|INTERNAL_USERDATA_FORBIDDEN|NON_USB_TRANSPORT|MARKER_" /tmp/trial-guard.err 2>/dev/null; then
    fail_closed "$(cat /tmp/trial-guard.err)"
  fi
  sleep 1
done

if [ -z "$SELECTED_DEV" ]; then
  fail_closed "Timed out waiting for verified USB trial root UUID=$TRIAL_UUID: $(cat /tmp/trial-guard.err 2>/dev/null || true)"
fi

mkdir -p /newroot
mount -o rw,noatime "$SELECTED_DEV" /newroot || fail_closed "Failed to mount verified USB root $SELECTED_DEV"

# Audit trial rootfs fstab & KDE automount policy before switching root
python3 "$GUARD_BIN" audit-fstab --expected-uuid "$TRIAL_UUID" --fstab /newroot/etc/fstab \
  || { umount /newroot 2>/dev/null || true; fail_closed "Trial /etc/fstab failed isolation audit"; }

python3 "$GUARD_BIN" audit-automount --rootfs /newroot \
  || { umount /newroot 2>/dev/null || true; fail_closed "Trial automount policy failed isolation audit"; }

exec switch_root /newroot /sbin/init
