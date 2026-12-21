#!/usr/bin/env bash
set -euo pipefail

IN_DIR=""
REPORT_DIR=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --input) IN_DIR="$2"; shift 2 ;;
    --report) REPORT_DIR="$2"; shift 2 ;;
    *) echo "Unknown arg: $1" >&2; exit 1 ;;
  esac
done

mkdir -p "$REPORT_DIR"
source ./sources.lock

echo "[verify] 1. Verifying SHA256SUMS..."
(cd "$IN_DIR" && sha256sum -c SHA256SUMS)

WORK_DIR="$(mktemp -d)"
trap 'rm -rf "$WORK_DIR"' EXIT

echo "[verify] 2. Verifying boot-userdata-v2.img bounds & structure..."
BOOT_IMG="$IN_DIR/INSTALL-ONLY-DO-NOT-BOOT/boot-userdata-v2.img"
BOOT_BYTES=$(stat -c%s "$BOOT_IMG")
if (( BOOT_BYTES == 0 || BOOT_BYTES >= HIST_BOOT_B_BYTES )); then
  echo "ERROR: Invalid boot image size: $BOOT_BYTES B" >&2
  exit 1
fi

git clone --depth=1 "$AOSP_MKBOOTIMG_REPO" "$WORK_DIR/mkbootimg"
mkdir -p "$WORK_DIR/unpacked"
python3 "$WORK_DIR/mkbootimg/unpack_bootimg.py" --boot_img "$BOOT_IMG" --out "$WORK_DIR/unpacked" > "$REPORT_DIR/unpack_bootimg.txt"

grep -q "boot image header version: 2" "$REPORT_DIR/unpack_bootimg.txt"
grep -q "page size: 4096" "$REPORT_DIR/unpack_bootimg.txt"
grep -q "ramdisk size: 0" "$REPORT_DIR/unpack_bootimg.txt"
grep -q "root=PARTLABEL=userdata" "$REPORT_DIR/unpack_bootimg.txt"

file "$WORK_DIR/unpacked/kernel" | grep -qi "ARM64"
fdtget "$WORK_DIR/unpacked/dtb" / compatible | grep -q "oneplus,caihong"

echo "[verify] 3. Verifying zstd integrity, simg2img restore & read-only e2fsck -fn..."
SPARSE_ZST="$IN_DIR/ubuntu-caihong-arm64.ext4.sparse.img.zst"
zstd -t "$SPARSE_ZST"
zstd -dc "$SPARSE_ZST" -o "$WORK_DIR/restored.sparse.img"
simg2img "$WORK_DIR/restored.sparse.img" "$WORK_DIR/restored.ext4"

RESTORED_BYTES=$(stat -c%s "$WORK_DIR/restored.ext4")
if (( RESTORED_BYTES >= HIST_SDA14_BYTES )); then
  echo "ERROR: Restored ext4 ($RESTORED_BYTES B) exceeds historical sda14 ($HIST_SDA14_BYTES B)" >&2
  exit 1
fi
e2fsck -fn "$WORK_DIR/restored.ext4" > "$REPORT_DIR/e2fsck.txt"

echo "[verify] 4. Running unit & negative verification tests..."
python3 -m unittest discover -s tests -v | tee "$REPORT_DIR/tests.txt"

cat > "$REPORT_DIR/tests.json" <<EOF
{
  "offline_verification": "PASSED",
  "boot_img_bytes": ${BOOT_BYTES},
  "ext4_restored_bytes": ${RESTORED_BYTES},
  "hardware_test": "NOT_TESTED",
  "trial_isolation": "UNIT_TESTED_ONLY"
}
EOF
echo "[verify] All offline checks PASSED."
