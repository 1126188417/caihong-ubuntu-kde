#!/usr/bin/env bash
set -euo pipefail

VARIANT=""
OUT_DIR=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --variant) VARIANT="$2"; shift 2 ;;
    --out) OUT_DIR="$2"; shift 2 ;;
    *) echo "Unknown arg: $1" >&2; exit 1 ;;
  esac
done

if [[ "$VARIANT" != "control" && "$VARIANT" != "candidate" ]]; then
  echo "ERROR: --variant must be 'control' or 'candidate'" >&2
  exit 1
fi
mkdir -p "$OUT_DIR"
OUT_DIR="$(cd "$OUT_DIR" && pwd)"

source ./sources.lock

WORK_DIR="$(mktemp -d)"
trap 'rm -rf "$WORK_DIR"' EXIT

echo "[kernel:$VARIANT] Fetching upstream references..."
git clone --filter=blob:none --no-checkout "$OSILVFE_LINUX_REPO" "$WORK_DIR/linux"
git -C "$WORK_DIR/linux" fetch --depth=200 origin "$KERNEL_CONTROL_COMMIT" "$KERNEL_UFS_QDEPTH_COMMIT" "$KERNEL_UFS_TSF_COMMIT" "$KERNEL_LEGACY_REF_COMMIT" || \
  git -C "$WORK_DIR/linux" fetch --unshallow origin

for sha in "$KERNEL_CONTROL_COMMIT" "$KERNEL_UFS_QDEPTH_COMMIT" "$KERNEL_UFS_TSF_COMMIT"; do
  git -C "$WORK_DIR/linux" cat-file -e "${sha}^{commit}"
done

git -C "$WORK_DIR/linux" worktree add "$WORK_DIR/src" "$KERNEL_CONTROL_COMMIT"

echo "[kernel:$VARIANT] Auditing UFS source ancestry & msi-parent vs queue-depth separation..."
{
  echo "variant=$VARIANT"
  echo "base_commit=$KERNEL_CONTROL_COMMIT"
  echo "ufs_qdepth_is_ancestor=$(git -C "$WORK_DIR/src" merge-base --is-ancestor "$KERNEL_UFS_QDEPTH_COMMIT" HEAD && echo yes || echo no)"
  echo "ufs_tsf_is_ancestor=$(git -C "$WORK_DIR/src" merge-base --is-ancestor "$KERNEL_UFS_TSF_COMMIT" HEAD && echo yes || echo no)"
  echo "--- sm8650.dtsi msi-parent audit ---"
  git -C "$WORK_DIR/src" log -n 5 --oneline -- arch/arm64/boot/dts/qcom/sm8650.dtsi || true
  echo "--- ufshcd.c recent log ---"
  git -C "$WORK_DIR/src" log -n 5 --oneline -- drivers/ufs/core/ufshcd.c || true
} | tee "$OUT_DIR/ufs-source-audit.txt"

APPLIED_PATCHES="$OUT_DIR/applied-patches.txt"
: > "$APPLIED_PATCHES"

git clone --depth=1 "$GEZEOW_UBUNTU_REPO" "$WORK_DIR/gezeow"
git -C "$WORK_DIR/gezeow" fetch --depth=1 origin "$GEZEOW_UBUNTU_COMMIT"
git -C "$WORK_DIR/gezeow" checkout "$GEZEOW_UBUNTU_COMMIT"

echo "[kernel:$VARIANT] Auditing Gezeow kernel patch equivalence against Osilvfe/linux@$KERNEL_CONTROL_COMMIT..."
{
  echo "gezeow_commit=$GEZEOW_UBUNTU_COMMIT"
  echo "osilvfe_base_commit=$KERNEL_CONTROL_COMMIT"
  if grep -n "mutex_trylock(&sc->lock)" "$WORK_DIR/src/drivers/power/supply/sc8547.c" >/dev/null 2>&1; then
    echo "0001-sc8547-lock-order.patch=ALREADY_PRESENT_IN_BASE"
    grep -n "mutex_trylock(&sc->lock)" "$WORK_DIR/src/drivers/power/supply/sc8547.c"
  else
    echo "0001-sc8547-lock-order.patch=NOT_FOUND_IN_BASE"
  fi
  if grep -n "HFI_PROP_DECODE_ORDER_OUTPUT" "$WORK_DIR/src/drivers/media/platform/qcom/iris/iris_hfi_gen2.c" >/dev/null 2>&1 && \
     grep -n "V4L2_CID_MPEG_VIDEO_DEC_DISPLAY_DELAY_ENABLE" "$WORK_DIR/src/drivers/media/platform/qcom/iris/iris_ctrls.c" >/dev/null 2>&1; then
    echo "0002-iris-decode-order.patch=ALREADY_PRESENT_IN_BASE"
    grep -n "HFI_PROP_DECODE_ORDER_OUTPUT" "$WORK_DIR/src/drivers/media/platform/qcom/iris/iris_hfi_gen2.c"
  else
    echo "0002-iris-decode-order.patch=NOT_FOUND_IN_BASE"
  fi
  echo "0003-pogo-ble-address.patch=INTENTIONALLY_DISABLED_BY_DEFAULT"
} | tee "$OUT_DIR/patch-equivalence-audit.txt"

if [[ "$VARIANT" == "candidate" ]]; then
  if ! git -C "$WORK_DIR/src" merge-base --is-ancestor "$KERNEL_UFS_QDEPTH_COMMIT" HEAD; then
    echo "[kernel:candidate] Cherry-picking UFS queue depth fix ($KERNEL_UFS_QDEPTH_COMMIT)..."
    git -C "$WORK_DIR/src" -c user.name="CI Builder" -c user.email="ci@localhost" \
      cherry-pick -x "$KERNEL_UFS_QDEPTH_COMMIT"
    echo "cherry-pick:$KERNEL_UFS_QDEPTH_COMMIT (ufshcd_lu_init queue depth)" >> "$APPLIED_PATCHES"
  else
    echo "already-in-base:$KERNEL_UFS_QDEPTH_COMMIT" >> "$APPLIED_PATCHES"
  fi
fi

grep -n "ufshcd_lu_init" "$WORK_DIR/src/drivers/ufs/core/ufshcd.c" > "$OUT_DIR/ufshcd_lu_init.grep.txt"

DEFCONFIG_PATH="$WORK_DIR/src/arch/arm64/configs/caihong_defconfig"
GEZEOW_CFG="$WORK_DIR/gezeow/kernel/opd2404.config"
if [[ -f "$DEFCONFIG_PATH" && -f "$GEZEOW_CFG" ]]; then
  diff -u "$DEFCONFIG_PATH" "$GEZEOW_CFG" > "$OUT_DIR/config-diff-caihong-vs-gezeow.patch" || true
fi

export ARCH=arm64
export CROSS_COMPILE=aarch64-linux-gnu-
export CC="ccache aarch64-linux-gnu-gcc"
export KBUILD_BUILD_USER="caihong-ci"
export KBUILD_BUILD_HOST="github-actions"

LOCALVER="-caihong-${VARIANT}"
cd "$WORK_DIR/src"
make caihong_defconfig
./scripts/config --set-str CONFIG_LOCALVERSION "$LOCALVER"
make olddefconfig

NPROC="$(nproc)"
make -j"$NPROC" Image dtbs modules

KREL="$(make -s kernelrelease)"
echo "$KREL" > "$OUT_DIR/KERNEL_RELEASE"
aarch64-linux-gnu-gcc --version | head -n 1 > "$OUT_DIR/toolchain.txt"

MOD_STAGE="$WORK_DIR/mod-stage"
mkdir -p "$MOD_STAGE"
make INSTALL_MOD_PATH="$MOD_STAGE" INSTALL_MOD_STRIP=1 modules_install
depmod -b "$MOD_STAGE" "$KREL"

DTB_PATH=$(find arch/arm64/boot/dts/qcom -name "*caihong*.dtb" | head -n 1)
if [[ -z "$DTB_PATH" ]]; then
  echo "ERROR: caihong DTB not found!" >&2
  exit 1
fi

cp arch/arm64/boot/Image "$OUT_DIR/Image"
cp "$DTB_PATH" "$OUT_DIR/$(basename "$DTB_PATH")"
cp .config "$OUT_DIR/config"
cp System.map "$OUT_DIR/System.map"
cp Module.symvers "$OUT_DIR/Module.symvers"
tar -C "$MOD_STAGE" -cf - lib/modules | zstd -T0 -9 -o "$OUT_DIR/modules.tar.zst"

(cd "$OUT_DIR" && sha256sum Image "$(basename "$DTB_PATH")" modules.tar.zst KERNEL_RELEASE config patch-equivalence-audit.txt > SHA256SUMS)
echo "[kernel:$VARIANT] Built $KREL successfully."
