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

mkdir -p "$OUT_DIR/INSTALL-ONLY-DO-NOT-BOOT"
OUT_DIR="$(cd "$OUT_DIR" && pwd)"
source ./sources.lock

echo "[pack] Verifying input artifact hashes..."
(cd "$KCAND" && sha256sum -c SHA256SUMS)
(cd "$ROOTFS_DIR" && sha256sum -c SHA256SUMS)

WORK_DIR="$(mktemp -d)"
trap 'rm -rf "$WORK_DIR"' EXIT

git clone --depth=1 "$AOSP_MKBOOTIMG_REPO" "$WORK_DIR/mkbootimg"
MKBOOTIMG_SHA="$(git -C "$WORK_DIR/mkbootimg" rev-parse HEAD)"

DTB_FILE=$(find "$KCAND" -maxdepth 1 -name "*caihong*.dtb" | head -n 1)
KREL="$(cat "$KCAND/KERNEL_RELEASE")"
CMDLINE="root=PARTLABEL=userdata rw rootwait console=tty0 clk_ignore_unused pd_ignore_unused"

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

echo "[pack] Converting ext4 raw image to Android sparse + zstd..."
SPARSE_IMG="$WORK_DIR/ubuntu-caihong-arm64.ext4.sparse.img"
img2simg "$RAW_IMG" "$SPARSE_IMG" 4096
zstd -T0 -9 "$SPARSE_IMG" -o "$OUT_DIR/ubuntu-caihong-arm64.ext4.sparse.img.zst"

cp "$ROOTFS_DIR/packages.tsv" "$OUT_DIR/packages.tsv"
cp "$ROOTFS_DIR/firmware-status.json" "$OUT_DIR/firmware-status.json"
cp sources.lock "$OUT_DIR/sources.lock"
cp README-先读.md "$OUT_DIR/README-先读.md"
cp README-先读.md "$OUT_DIR/INSTALL-ONLY-DO-NOT-BOOT/README-严禁直接启动.md"
cp docs/RECOVERY.md "$OUT_DIR/RECOVERY.md"
cp docs/KNOWN-ISSUES.md "$OUT_DIR/KNOWN-ISSUES.md"
cp scripts/local-firmware-import.sh "$OUT_DIR/local-firmware-import.sh"
cp "$KCAND/ufs-source-audit.txt" "$OUT_DIR/candidate-ufs-audit.txt"
cp "$KCTRL/ufs-source-audit.txt" "$OUT_DIR/control-ufs-audit.txt"
cp "$KCAND/applied-patches.txt" "$OUT_DIR/applied-patches.txt"

python3 - "$OUT_DIR" "$KREL" "$MKBOOTIMG_SHA" "$RAW_BYTES" "$CMDLINE" <<'PYEOF'
import json, sys
from pathlib import Path

out_dir, krel, mkboot_sha, raw_bytes, cmdline = sys.argv[1:6]
fw = json.loads((Path(out_dir) / "firmware-status.json").read_text())
manifest = {
    "target": "caihong-8gb-ubuntu-26.04-arm64-kde",
    "kernel_release": krel,
    "kernel_variant": "candidate",
    "mkbootimg_commit": mkboot_sha,
    "boot_cmdline": cmdline,
    "ext4_raw_bytes": int(raw_bytes),
    "firmware_missing_count": fw["missing_count"],
    "dev_incomplete": fw["missing_count"] > 0,
    "hardware_test": "NOT_TESTED",
    "device_write_authorized": False,
}
(Path(out_dir) / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n")
PYEOF

(
  cd "$OUT_DIR"
  sha256sum \
    INSTALL-ONLY-DO-NOT-BOOT/boot-userdata-v2.img \
    ubuntu-caihong-arm64.ext4.sparse.img.zst \
    manifest.json sources.lock packages.tsv firmware-status.json > SHA256SUMS
)
echo "[pack] Candidate bundle assembled successfully."
