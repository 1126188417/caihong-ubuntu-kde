#!/usr/bin/env bash
set -euo pipefail

KCAND=""
KCTRL=""
ROOTFS_DIR=""
OUT_DIR=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --kernel-candidate) KCAND="$2"; shift 2 ;;
    --kernel-control) KCTRL="$2"; shift 2 ;;
    --rootfs) ROOTFS_DIR="$2"; shift 2 ;;
    --out) OUT_DIR="$2"; shift 2 ;;
    *) echo "Unknown arg: $1" >&2; exit 1 ;;
  esac
done

mkdir -p "$OUT_DIR/INSTALL-ONLY-DO-NOT-BOOT" "$OUT_DIR/trial-usb"
OUT_DIR="$(cd "$OUT_DIR" && pwd)"
source ./sources.lock

echo "[pack] Verifying input artifact hashes..."
(cd "$KCAND" && sha256sum -c SHA256SUMS)
(cd "$ROOTFS_DIR" && sha256sum -c SHA256SUMS)

WORK_DIR="$(mktemp -d)"
trap 'rm -rf "$WORK_DIR"' EXIT

echo "[pack] Checking out pinned AOSP mkbootimg ($AOSP_MKBOOTIMG_COMMIT)..."
git init -q "$WORK_DIR/mkbootimg"
git -C "$WORK_DIR/mkbootimg" remote add origin "$AOSP_MKBOOTIMG_REPO"
git -C "$WORK_DIR/mkbootimg" fetch --depth=1 origin "$AOSP_MKBOOTIMG_COMMIT"
git -C "$WORK_DIR/mkbootimg" checkout -q --detach "$AOSP_MKBOOTIMG_COMMIT"
MKBOOTIMG_SHA="$(git -C "$WORK_DIR/mkbootimg" rev-parse HEAD)"
if [[ "$MKBOOTIMG_SHA" != "$AOSP_MKBOOTIMG_COMMIT" ]]; then
  echo "ERROR: mkbootimg SHA mismatch: expected $AOSP_MKBOOTIMG_COMMIT, got $MKBOOTIMG_SHA" >&2
  exit 1
fi

DTB_FILE=$(find "$KCAND" -maxdepth 1 -name "*caihong*.dtb" | head -n 1)
if [[ -z "$DTB_FILE" ]]; then
  echo "ERROR: *caihong*.dtb not found in $KCAND" >&2
  exit 1
fi

echo "[pack] Auditing compiled DTB firmware-name entries against firmware-manifest.json..."
python3 scripts/audit-dtb-firmware.py \
  --dtb "$DTB_FILE" \
  --manifest overlay/usr/share/caihong/firmware-manifest.json \
  --out "$OUT_DIR/dtb-firmware-audit.json"

KREL="$(cat "$KCAND/KERNEL_RELEASE")"
# Aligned with Osilvfe/caihong-linux-rootfs@ea7880a9 config/caihong-direct-root-userdata-cmdline.txt,
# omitting Arch-specific `systemd.mask=caihong-hw-report.service` which does not exist in Ubuntu.
CMDLINE="console=tty0 fbcon=nodefer consoleblank=0 rw root=PARTLABEL=userdata rootfstype=ext4 rootwait quiet loglevel=4 panic=0 clk_ignore_unused pd_ignore_unused regulator_ignore_unused"

echo "[pack] Building Android boot header v2 (INSTALL-ONLY-DO-NOT-BOOT/boot-userdata-v2.img)..."
python3 "$WORK_DIR/mkbootimg/mkbootimg.py" \
  --header_version 2 \
  --pagesize 4096 \
  --base 0x00000000 \
  --kernel_offset 0x00008000 \
  --ramdisk_offset 0x01000000 \
  --second_offset 0x00f00000 \
  --tags_offset 0x00000100 \
  --dtb_offset 0x04000000 \
  --kernel "$KCAND/Image" \
  --dtb "$DTB_FILE" \
  --cmdline "$CMDLINE" \
  -o "$OUT_DIR/INSTALL-ONLY-DO-NOT-BOOT/boot-userdata-v2.img"

STAGE="$WORK_DIR/rootfs-stage"
mkdir -p "$STAGE"
zstd -dc "$ROOTFS_DIR/ubuntu-rootfs.tar.zst" | tar --numeric-owner --xattrs --acls -xf - -C "$STAGE"
zstd -dc "$KCAND/modules.tar.zst" | tar --numeric-owner -xf - -C "$STAGE"
depmod -b "$STAGE" "$KREL"
python3 scripts/r9-module-check.py "$STAGE" "$KREL" | tee "$OUT_DIR/r9-module-report.json"

ZRAM_ENABLED=false
if [[ -f "$STAGE/etc/systemd/zram-generator.conf.d/60-caihong-8gb.conf" ]]; then
  ZRAM_ENABLED=true
fi
USED_KB=$(du -sk "$STAGE" | awk '{print $1}')
IMG_MB=$(( (USED_KB / 1024) + 1024 ))
RAW_IMG="$WORK_DIR/ubuntu-caihong-arm64.ext4.raw"
truncate -s "${IMG_MB}M" "$RAW_IMG"
mke2fs -t ext4 -b 4096 -L "ubuntu-caihong" -d "$STAGE" -O "^metadata_csum_seed" "$RAW_IMG"

RAW_BYTES=$(stat -c%s "$RAW_IMG")
if (( RAW_BYTES >= HIST_SDA14_BYTES )); then
  echo "ERROR: ext4 image ($RAW_BYTES B) exceeds historical sda14 size ($HIST_SDA14_BYTES B)!" >&2
  exit 1
fi

echo "[pack] Converting install ext4 raw image to Android sparse + zstd..."
SPARSE_IMG="$WORK_DIR/ubuntu-caihong-arm64.ext4.sparse.img"
img2simg "$RAW_IMG" "$SPARSE_IMG" 4096
zstd -T0 -9 "$SPARSE_IMG" -o "$OUT_DIR/ubuntu-caihong-arm64.ext4.sparse.img.zst"
rm -f "$RAW_IMG" "$SPARSE_IMG"

# ------------------------------------------------------------------------------
# Paired USB Trial RootFS + Boot Candidate (strictly isolated from userdata)
# ------------------------------------------------------------------------------
TRIAL_UUID="$(python3 -c 'import uuid; print(uuid.uuid4())')"
echo "[pack] Staging paired USB trial rootfs in separate dir (TRIAL_UUID=$TRIAL_UUID)..."
TRIAL_STAGE="$WORK_DIR/trial-rootfs-stage"
mv "$STAGE" "$TRIAL_STAGE"

# Bake trial isolation policies directly into the USB trial rootfs
cat > "$TRIAL_STAGE/.caihong-ubuntu-trial-root" << EOF
TRIAL_UUID=${TRIAL_UUID}
ISOLATED_FROM_INTERNAL_UFS=1
TARGET=oneplus,caihong
EOF
chmod 0644 "$TRIAL_STAGE/.caihong-ubuntu-trial-root"

mkdir -p "$TRIAL_STAGE/etc" "$TRIAL_STAGE/etc/xdg" "$TRIAL_STAGE/etc/udev/rules.d" "$TRIAL_STAGE/etc/systemd/system-generators"
cat > "$TRIAL_STAGE/etc/fstab" << EOF
# Caihong isolated external USB trial rootfs — internal UFS / userdata strictly excluded
UUID=${TRIAL_UUID} / ext4 defaults,noatime 0 1
EOF
chmod 0644 "$TRIAL_STAGE/etc/fstab"

install -m 0644 trial-usb/policy/etc/xdg/kded_device_automounterrc "$TRIAL_STAGE/etc/xdg/kded_device_automounterrc"
install -m 0644 trial-usb/policy/etc/udev/rules.d/99-caihong-trial-hide-ufs.rules "$TRIAL_STAGE/etc/udev/rules.d/99-caihong-trial-hide-ufs.rules"
ln -sf /dev/null "$TRIAL_STAGE/etc/systemd/system-generators/systemd-gpt-auto-generator"

echo "[pack] Auditing staged USB trial rootfs isolation policies before ext4 creation..."
python3 scripts/trial_usb_guard.py audit-rootfs --expected-uuid "$TRIAL_UUID" --rootfs "$TRIAL_STAGE"

TRIAL_USED_KB=$(du -sk "$TRIAL_STAGE" | awk '{print $1}')
TRIAL_IMG_MB=$(( (TRIAL_USED_KB / 1024) + 1024 ))
TRIAL_RAW_IMG="$WORK_DIR/ubuntu-caihong-trial-usb-arm64.ext4.raw"
truncate -s "${TRIAL_IMG_MB}M" "$TRIAL_RAW_IMG"
mke2fs -t ext4 -b 4096 -U "$TRIAL_UUID" -L "caihong-trial" -d "$TRIAL_STAGE" -O "^metadata_csum_seed" "$TRIAL_RAW_IMG"
TRIAL_RAW_BYTES=$(stat -c%s "$TRIAL_RAW_IMG")

TRIAL_ROOTFS_OUT="$OUT_DIR/trial-usb/ubuntu-caihong-trial-usb-arm64.ext4.img.zst"
echo "[pack] Compressing paired USB trial ext4 image..."
zstd -T0 -9 "$TRIAL_RAW_IMG" -o "$TRIAL_ROOTFS_OUT"
rm -f "$TRIAL_RAW_IMG"
rm -rf "$TRIAL_STAGE"

cp "$ROOTFS_DIR/packages.tsv" "$OUT_DIR/packages.tsv"
cp "$ROOTFS_DIR/firmware-status.json" "$OUT_DIR/firmware-status.json"
cp sources.lock "$OUT_DIR/sources.lock"
cp README-先读.md "$OUT_DIR/README-先读.md"
cp README-先读.md "$OUT_DIR/INSTALL-ONLY-DO-NOT-BOOT/README-严禁直接启动.md"
cp docs/RECOVERY.md "$OUT_DIR/RECOVERY.md"
cp docs/KNOWN-ISSUES.md "$OUT_DIR/KNOWN-ISSUES.md"
cp docs/TRIAL-USB-DESIGN.md "$OUT_DIR/TRIAL-USB-DESIGN.md"
cp overlay/usr/share/caihong/firmware-manifest.json "$OUT_DIR/firmware-manifest.json"
cp scripts/local-firmware-import.sh "$OUT_DIR/local-firmware-import.sh"
cp scripts/firmware_tool.py "$OUT_DIR/firmware_tool.py"
cp scripts/verify.sh "$OUT_DIR/verify.sh"
cp scripts/verify_r8_dual_root.py "$OUT_DIR/verify_r8_dual_root.py"
cp scripts/verify_bundle.py "$OUT_DIR/verify_bundle.py"
cp docs/FIRMWARE-PROVENANCE.md "$OUT_DIR/FIRMWARE-PROVENANCE.md"
cp scripts/trial-usb-select.sh "$OUT_DIR/trial-usb-select.sh"
cp scripts/trial_usb_guard.py "$OUT_DIR/trial_usb_guard.py"
cp scripts/verify_trial_candidate.py "$OUT_DIR/verify_trial_candidate.py"
cp trial-usb/initramfs-trial-usb-init.sh "$OUT_DIR/trial-usb/initramfs-trial-usb-init.sh"
if [[ -d trial-usb/policy ]]; then
  cp -r trial-usb/policy "$OUT_DIR/trial-usb/policy"
fi

echo "[pack] Building paired standalone USB trial initramfs & boot candidate (UUID=$TRIAL_UUID)..."
chmod +x scripts/build-trial-initramfs.sh
./scripts/build-trial-initramfs.sh \
  --kernel-candidate "$KCAND" \
  --rootfs-tar "$ROOTFS_DIR/ubuntu-rootfs.tar.zst" \
  --mkbootimg-dir "$WORK_DIR/mkbootimg" \
  --trial-uuid "$TRIAL_UUID" \
  --trial-rootfs-img "$TRIAL_ROOTFS_OUT" \
  --out "$OUT_DIR/trial-usb"

mkdir -p "$OUT_DIR/tools/mkbootimg"
cp "$WORK_DIR/mkbootimg/mkbootimg.py" "$WORK_DIR/mkbootimg/unpack_bootimg.py" "$OUT_DIR/tools/mkbootimg/"
if [[ -d "$WORK_DIR/mkbootimg/gki" ]]; then
  cp -r "$WORK_DIR/mkbootimg/gki" "$OUT_DIR/tools/mkbootimg/gki"
fi
echo "$MKBOOTIMG_SHA" > "$OUT_DIR/tools/mkbootimg/MKBOOTIMG_COMMIT"
cp "$KCAND/ufs-source-audit.txt" "$OUT_DIR/candidate-ufs-audit.txt"
cp "$KCTRL/ufs-source-audit.txt" "$OUT_DIR/control-ufs-audit.txt"
cp "$KCAND/applied-patches.txt" "$OUT_DIR/applied-patches.txt"
cp "$KCAND/patch-equivalence-audit.txt" "$OUT_DIR/patch-equivalence-audit.txt"
if [[ -f "$KCAND/config" ]]; then
  cp "$KCAND/config" "$OUT_DIR/kernel-candidate.config"
fi

python3 - "$OUT_DIR" "$KREL" "$MKBOOTIMG_SHA" "$RAW_BYTES" "$CMDLINE" "$TRIAL_UUID" "$TRIAL_RAW_BYTES" "$ZRAM_ENABLED" <<'PYEOF'
import json, sys
from pathlib import Path

out_dir, krel, mkboot_sha, raw_bytes, cmdline, trial_uuid, trial_raw_bytes = sys.argv[1:8]
fw = json.loads((Path(out_dir) / "firmware-status.json").read_text(encoding="utf-8"))
dtb_audit = json.loads((Path(out_dir) / "dtb-firmware-audit.json").read_text(encoding="utf-8"))
manifest = {
    "target": "caihong-8gb-ubuntu-26.04-arm64-kde",
    "kernel_release": krel,
    "r8_dual_audit": True,
    "zram_enabled": sys.argv[8] == "true",
    "kernel_variant": "candidate",
    "mkbootimg_commit": mkboot_sha,
    "boot_cmdline": cmdline,
    "ext4_raw_bytes": int(raw_bytes),
    "trial_uuid": trial_uuid,
    "trial_rootfs_file": "trial-usb/ubuntu-caihong-trial-usb-arm64.ext4.img.zst",
    "trial_rootfs_raw_bytes": int(trial_raw_bytes),
    "trial_boot_file": "trial-usb/boot-trial-usb-v2.img",
    "firmware_missing_count": fw["missing_count"],
    "firmware_missing_required_count": fw["missing_required_count"],
    "firmware_verified_required_count": fw["verified_required_count"],
    "firmware_unverified_required_count": fw["unverified_required_count"],
    "firmware_strict_ready": fw["strict_ready"],
    "dtb_firmware_audit_passed": dtb_audit["passed"],
    "dev_incomplete": not fw["strict_ready"],
    "hardware_test": "NOT_TESTED",
    "trial_boot_hardware_test": "NOT_TESTED",
    "arch_restore": "NOT_VERIFIED",
    "device_write_authorized": False,
}
(Path(out_dir) / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
PYEOF

(
  cd "$OUT_DIR"
  sha256sum \
    INSTALL-ONLY-DO-NOT-BOOT/boot-userdata-v2.img \
    trial-usb/boot-trial-usb-v2.img \
    trial-usb/initramfs-trial-usb.cpio.zst \
    trial-usb/ubuntu-caihong-trial-usb-arm64.ext4.img.zst \
    trial-usb/trial-initramfs-manifest.json \
    ubuntu-caihong-arm64.ext4.sparse.img.zst \
    verify_r8_dual_root.py manifest.json sources.lock packages.tsv firmware-status.json dtb-firmware-audit.json kernel-candidate.config r9-module-report.json > SHA256SUMS
)
echo "[pack] Candidate bundle + paired USB trial images assembled successfully."
