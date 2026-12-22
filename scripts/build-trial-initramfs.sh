#!/usr/bin/env bash
# Build standalone offline-verifiable USB trial initramfs (initramfs-trial-usb.cpio.zst)
# and boot-trial-usb-v2.img strictly separate from INSTALL-ONLY-DO-NOT-BOOT/boot-userdata-v2.img.
set -euo pipefail

KERNEL_CAND=""
ROOTFS_TAR=""
MKBOOTIMG_DIR=""
OUT_DIR=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --kernel-candidate) KERNEL_CAND="$2"; shift 2 ;;
    --rootfs-tar) ROOTFS_TAR="$2"; shift 2 ;;
    --mkbootimg-dir) MKBOOTIMG_DIR="$2"; shift 2 ;;
    --out) OUT_DIR="$2"; shift 2 ;;
    *) echo "Unknown arg: $1" >&2; exit 1 ;;
  esac
done

[[ -n "$KERNEL_CAND" && -n "$MKBOOTIMG_DIR" && -n "$OUT_DIR" ]] || {
  echo "Usage: $0 --kernel-candidate <dir> --mkbootimg-dir <dir> --out <dir> [--rootfs-tar <tar.zst>]" >&2
  exit 1
}

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
mkdir -p "$OUT_DIR"

WORK_DIR="$(mktemp -d)"
trap 'rm -rf "$WORK_DIR"' EXIT

INITRAMFS_ROOT="$WORK_DIR/initramfs-root"
mkdir -p \
  "$INITRAMFS_ROOT/bin" \
  "$INITRAMFS_ROOT/sbin" \
  "$INITRAMFS_ROOT/usr/bin" \
  "$INITRAMFS_ROOT/usr/sbin" \
  "$INITRAMFS_ROOT/usr/local/sbin" \
  "$INITRAMFS_ROOT/etc/udev/rules.d" \
  "$INITRAMFS_ROOT/etc/xdg" \
  "$INITRAMFS_ROOT/proc" \
  "$INITRAMFS_ROOT/sys" \
  "$INITRAMFS_ROOT/dev" \
  "$INITRAMFS_ROOT/newroot" \
  "$INITRAMFS_ROOT/run" \
  "$INITRAMFS_ROOT/tmp" \
  "$INITRAMFS_ROOT/lib"

# 1. Install executable /init and production trial_usb_guard.py + trial isolation policy templates
install -m 0755 "$REPO_ROOT/trial-usb/initramfs-trial-usb-init.sh" "$INITRAMFS_ROOT/init"
install -m 0755 "$REPO_ROOT/scripts/trial_usb_guard.py" "$INITRAMFS_ROOT/usr/local/sbin/trial_usb_guard.py"
if [[ -f "$REPO_ROOT/trial-usb/policy/etc/udev/rules.d/99-caihong-trial-hide-ufs.rules" ]]; then
  install -m 0644 "$REPO_ROOT/trial-usb/policy/etc/udev/rules.d/99-caihong-trial-hide-ufs.rules" \
    "$INITRAMFS_ROOT/etc/udev/rules.d/99-caihong-trial-hide-ufs.rules"
fi
if [[ -f "$REPO_ROOT/trial-usb/policy/etc/xdg/kded_device_automounterrc" ]]; then
  install -m 0644 "$REPO_ROOT/trial-usb/policy/etc/xdg/kded_device_automounterrc" \
    "$INITRAMFS_ROOT/etc/xdg/kded_device_automounterrc"
fi

# 2. Extract real ARM64 userland binaries & dynamic linker/libs from rootfs-base.tar.zst when provided
ARM64_USERLAND_POPULATED="false"
MISSING_BINS=()
if [[ -n "$ROOTFS_TAR" && -f "$ROOTFS_TAR" ]]; then
  RFS_EX="$WORK_DIR/rfs-extract"
  mkdir -p "$RFS_EX"
  tar --zstd -xf "$ROOTFS_TAR" -C "$RFS_EX"

  # Copy required ARM64 binaries and their ELF DT_NEEDED shared libraries from the ARM64 rootfs
  python3 - "$RFS_EX" "$INITRAMFS_ROOT" << 'PYEOF'
import os, re, shutil, subprocess, sys
from pathlib import Path

rfs = Path(sys.argv[1])
dst = Path(sys.argv[2])

# Prefer dash/sh, util-linux mount/umount/blkid/switch_root, coreutils cat/grep/awk/sleep/mkdir, python3
wanted_bins = [
    ("usr/bin/dash", "bin/sh"),
    ("usr/bin/awk", "usr/bin/awk"),
    ("usr/bin/mawk", "usr/bin/awk"),
    ("usr/bin/cat", "bin/cat"),
    ("usr/bin/grep", "bin/grep"),
    ("usr/bin/sleep", "bin/sleep"),
    ("usr/bin/mkdir", "bin/mkdir"),
    ("usr/bin/mount", "bin/mount"),
    ("usr/bin/umount", "bin/umount"),
    ("usr/sbin/blkid", "sbin/blkid"),
    ("usr/sbin/switch_root", "sbin/switch_root"),
    ("usr/sbin/poweroff", "sbin/poweroff"),
    ("usr/bin/python3", "usr/bin/python3"),
]

# Build lookup of all shared libraries inside ARM64 rootfs
lib_index = {}
for lib_dir in ("usr/lib/aarch64-linux-gnu", "lib/aarch64-linux-gnu", "usr/lib", "lib"):
    d = rfs / lib_dir
    if d.is_dir():
        for p in d.iterdir():
            if p.name not in lib_index:
                lib_index[p.name] = p

copied_libs = set()

def copy_with_symlink_chain(src_rel: str, dst_rel: str) -> Path | None:
    src = rfs / src_rel
    if not src.exists() and not src.is_symlink():
        return None
    target = src.resolve()
    if not target.is_file():
        return None
    out = dst / dst_rel
    out.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(target, out)
    out.chmod(0o755)
    return target

def collect_elf_deps(elf_path: Path):
    proc = subprocess.run(["readelf", "-d", "-l", str(elf_path)], capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        return
    # Copy PT_INTERP (e.g. /lib/ld-linux-aarch64.so.1)
    for m in re.finditer(r"Requesting program interpreter:\s*([^\]]+)\]", proc.stdout):
        interp = m.group(1).strip().lstrip("/")
        if interp not in copied_libs:
            copied_libs.add(interp)
            src = rfs / interp
            if not src.exists():
                src = rfs / "usr" / interp
            if src.exists():
                real = src.resolve()
                out = dst / interp
                out.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(real, out)
                out.chmod(0o755)
    # Copy DT_NEEDED libraries recursively
    for m in re.finditer(r"\(NEEDED\)\s+Shared library:\s*\[([^\]]+)\]", proc.stdout):
        libname = m.group(1).strip()
        if libname in copied_libs:
            continue
        copied_libs.add(libname)
        src = lib_index.get(libname)
        if src is not None:
            real = src.resolve()
            out_dir = dst / "usr/lib/aarch64-linux-gnu"
            out_dir.mkdir(parents=True, exist_ok=True)
            out = out_dir / libname
            if not out.exists():
                shutil.copy2(real, out)
                out.chmod(0o755)
            # Also expose under /lib/aarch64-linux-gnu
            out2 = dst / "lib/aarch64-linux-gnu" / libname
            out2.parent.mkdir(parents=True, exist_ok=True)
            if not out2.exists():
                shutil.copy2(real, out2)
                out2.chmod(0o755)
            collect_elf_deps(real)

seen_dst = set()
for src_rel, dst_rel in wanted_bins:
    if dst_rel in seen_dst:
        continue
    real = copy_with_symlink_chain(src_rel, dst_rel)
    if real is not None:
        seen_dst.add(dst_rel)
        collect_elf_deps(real)

# Copy minimal Python stdlib for trial_usb_guard.py (stdlib .py + lib-dynload)
py_lib_candidates = sorted((rfs / "usr/lib").glob("python3.*"))
for py_dir in py_lib_candidates:
    if py_dir.is_dir() and (py_dir / "os.py").is_file():
        dst_py = dst / "usr/lib" / py_dir.name
        shutil.copytree(
            py_dir,
            dst_py,
            symlinks=True,
            ignore=shutil.ignore_patterns("__pycache__", "test", "tests", "idlelib", "tkinter", "turtle*", "ensurepip", "distutils", "pydoc_data"),
        )
        # Collect deps for core lib-dynload extensions if present
        dyn = dst_py / "lib-dynload"
        if dyn.is_dir():
            for so in dyn.glob("*.so"):
                collect_elf_deps(so)
        break
PYEOF
  # Ubuntu 26.04 minbase omits util-linux-extra (switch_root); populate pinned ARM64 busybox-static
  if [[ ! -x "$INITRAMFS_ROOT/sbin/switch_root" ]]; then
    BB_URL="http://ports.ubuntu.com/ubuntu-ports/pool/main/b/busybox/busybox-static_1.37.0-7ubuntu1_arm64.deb"
    BB_SHA="fcf50794faf920455895d7ef103d1c54b9ebf7f18d2e52982dbf3903b7769592"
    BB_DEB="$WORK_DIR/busybox-static_arm64.deb"
    curl -fsSL "$BB_URL" -o "$BB_DEB"
    echo "${BB_SHA}  ${BB_DEB}" | sha256sum -c -
    BB_EX="$WORK_DIR/busybox-ex"
    mkdir -p "$BB_EX"
    dpkg-deb -x "$BB_DEB" "$BB_EX"
    BB_BIN="$(find "$BB_EX" -type f -name busybox | head -n1)"
    [[ -n "$BB_BIN" ]] || { echo "ERROR: busybox binary not found in busybox-static deb" >&2; exit 1; }
    install -m 0755 "$BB_BIN" "$INITRAMFS_ROOT/bin/busybox"
    ln -sf ../bin/busybox "$INITRAMFS_ROOT/sbin/switch_root"
    [[ -x "$INITRAMFS_ROOT/sbin/poweroff" ]] || ln -sf ../bin/busybox "$INITRAMFS_ROOT/sbin/poweroff"
  fi
  ARM64_USERLAND_POPULATED="true"
fi

# 3. Audit candidate kernel USB host & ext4 driver readiness (built-in =y vs module =m)
KREL="$(cat "$KERNEL_CAND/KERNEL_RELEASE")"
KCONFIG="$KERNEL_CAND/kernel.config"
[[ -f "$KCONFIG" ]] || KCONFIG="$KERNEL_CAND/.config"

# Copy USB/ext4 kernel modules if modular and present
if [[ -f "$KERNEL_CAND/modules.tar.zst" ]]; then
  MOD_EX="$WORK_DIR/mods"
  mkdir -p "$MOD_EX"
  tar --zstd -xf "$KERNEL_CAND/modules.tar.zst" -C "$MOD_EX"
  if [[ -d "$MOD_EX/lib/modules/$KREL" ]]; then
    mkdir -p "$INITRAMFS_ROOT/lib/modules/$KREL"
    for pat in "dwc3" "xhci" "usb-storage" "uas" "ext4" "jbd2" "mbcache" "nls_utf8" "phy-qcom-qmp-usb" "phy-qcom-snps-femto-v2"; do
      find "$MOD_EX/lib/modules/$KREL" -name "*${pat}*.ko*" -exec cp -a --parents {} "$WORK_DIR/mod-copy/" \; 2>/dev/null || true
    done
    if [[ -d "$WORK_DIR/mod-copy" ]]; then
      cp -a "$WORK_DIR/mod-copy/$MOD_EX/lib/modules/$KREL/." "$INITRAMFS_ROOT/lib/modules/$KREL/" 2>/dev/null || true
    fi
    for meta in modules.dep modules.alias modules.builtin modules.order; do
      [[ -f "$MOD_EX/lib/modules/$KREL/$meta" ]] && cp -a "$MOD_EX/lib/modules/$KREL/$meta" "$INITRAMFS_ROOT/lib/modules/$KREL/"
    done
  fi
fi

# 4. Pack cpio newc + zstd initramfs
INITRAMFS_CPIO_ZST="$OUT_DIR/initramfs-trial-usb.cpio.zst"
(
  cd "$INITRAMFS_ROOT"
  find . -print0 | LC_ALL=C sort -z | cpio --null -ov --format=newc 2>/dev/null | zstd -T0 -9 -f -o "$INITRAMFS_CPIO_ZST"
)

# 5. Build standalone trial boot image (strictly separate from install boot-userdata-v2.img)
TRIAL_CMDLINE="console=tty0 ro caihong.trial_usb=1 systemd.gpt_auto=0 rd.fstab=0"
TRIAL_BOOT_IMG="$OUT_DIR/boot-trial-usb-v2.img"
KERNEL_IMG="$KERNEL_CAND/Image"
[[ -f "$KERNEL_IMG" ]] || KERNEL_IMG="$KERNEL_CAND/Image.gz"
DTB_IMG="$(find "$KERNEL_CAND" -maxdepth 2 -name '*caihong*.dtb' | head -n1)"
[[ -f "$KERNEL_IMG" ]] || { echo "ERROR: Kernel Image not found in $KERNEL_CAND" >&2; exit 1; }
[[ -f "$DTB_IMG" ]] || { echo "ERROR: caihong DTB not found in $KERNEL_CAND" >&2; exit 1; }

python3 "$MKBOOTIMG_DIR/mkbootimg.py" \
  --header_version 2 \
  --pagesize 4096 \
  --base 0x00000000 \
  --kernel_offset 0x00008000 \
  --ramdisk_offset 0x01000000 \
  --second_offset 0x00f00000 \
  --tags_offset 0x00000100 \
  --dtb_offset 0x04000000 \
  --kernel "$KERNEL_IMG" \
  --ramdisk "$INITRAMFS_CPIO_ZST" \
  --dtb "$DTB_IMG" \
  --cmdline "$TRIAL_CMDLINE" \
  -o "$TRIAL_BOOT_IMG"

# 6. Emit machine-readable trial candidate manifest
python3 - "$OUT_DIR" "$KREL" "$TRIAL_CMDLINE" "$ARM64_USERLAND_POPULATED" "$KCONFIG" "$INITRAMFS_ROOT" << 'PYEOF'
import hashlib, json, os, sys
from pathlib import Path

out_dir = Path(sys.argv[1])
krel = sys.argv[2]
cmdline = sys.argv[3]
arm64_pop = sys.argv[4] == "true"
kconfig_path = Path(sys.argv[5])
initramfs_root = Path(sys.argv[6])

def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()

driver_keys = [
    "CONFIG_USB_DWC3",
    "CONFIG_USB_DWC3_QCOM",
    "CONFIG_USB_XHCI_HCD",
    "CONFIG_USB_XHCI_PLATFORM",
    "CONFIG_USB_STORAGE",
    "CONFIG_USB_UAS",
    "CONFIG_EXT4_FS",
    "CONFIG_BLK_DEV_SD",
    "CONFIG_PHY_QCOM_QMP_USB",
]
driver_status = {}
if kconfig_path.is_file():
    cfg_lines = kconfig_path.read_text(encoding="utf-8", errors="replace").splitlines()
    for k in driver_keys:
        val = "unset"
        for ln in cfg_lines:
            if ln.startswith(f"{k}="):
                val = ln.split("=", 1)[1].strip()
                break
        driver_status[k] = val
else:
    driver_status = {k: "config_unavailable" for k in driver_keys}

req_bins = ["init", "bin/sh", "bin/mount", "bin/umount", "sbin/blkid", "sbin/switch_root", "usr/bin/python3", "usr/local/sbin/trial_usb_guard.py"]
bins_present = {b: (initramfs_root / b).exists() and os.access(initramfs_root / b, os.X_OK) for b in req_bins}

manifest = {
    "status": "OFFLINE_BOOT_CANDIDATE_NOT_HARDWARE_TESTED",
    "hardware_test": "NOT_TESTED",
    "trial_boot_hardware_test": "NOT_TESTED",
    "arch_restore": "NOT_VERIFIED",
    "kernel_release": krel,
    "cmdline": cmdline,
    "arm64_userland_populated": arm64_pop,
    "required_binaries_executable": bins_present,
    "kernel_usb_ext4_drivers": driver_status,
    "initramfs_file": "initramfs-trial-usb.cpio.zst",
    "initramfs_bytes": (out_dir / "initramfs-trial-usb.cpio.zst").stat().st_size,
    "initramfs_sha256": sha256(out_dir / "initramfs-trial-usb.cpio.zst"),
    "boot_image_file": "boot-trial-usb-v2.img",
    "boot_image_bytes": (out_dir / "boot-trial-usb-v2.img").stat().st_size,
    "boot_image_sha256": sha256(out_dir / "boot-trial-usb-v2.img"),
    "note": "Offline-verified trial boot candidate ONLY. Real SM8650 USB-C host/VBUS bring-up and fastboot boot memory layout remain hardware-untested.",
}
(out_dir / "trial-initramfs-manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
PYEOF

echo "[trial-initramfs] Built $INITRAMFS_CPIO_ZST and $TRIAL_BOOT_IMG"
