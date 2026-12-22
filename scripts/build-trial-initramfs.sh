#!/usr/bin/env bash
# Build standalone offline-verifiable USB trial initramfs (initramfs-trial-usb.cpio.zst)
# and boot-trial-usb-v2.img strictly separate from INSTALL-ONLY-DO-NOT-BOOT/boot-userdata-v2.img,
# bound to the exact paired USB trial rootfs UUID (--trial-uuid).
set -euo pipefail

KERNEL_CAND=""
ROOTFS_TAR=""
MKBOOTIMG_DIR=""
OUT_DIR=""
TRIAL_UUID=""
TRIAL_ROOTFS_IMG=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --kernel-candidate) KERNEL_CAND="$2"; shift 2 ;;
    --rootfs-tar) ROOTFS_TAR="$2"; shift 2 ;;
    --mkbootimg-dir) MKBOOTIMG_DIR="$2"; shift 2 ;;
    --out) OUT_DIR="$2"; shift 2 ;;
    --trial-uuid) TRIAL_UUID="$2"; shift 2 ;;
    --trial-rootfs-img) TRIAL_ROOTFS_IMG="$2"; shift 2 ;;
    *) echo "Unknown arg: $1" >&2; exit 1 ;;
  esac
done

[[ -n "$KERNEL_CAND" && -n "$MKBOOTIMG_DIR" && -n "$OUT_DIR" && -n "$TRIAL_UUID" ]] || {
  echo "Usage: $0 --kernel-candidate <dir> --mkbootimg-dir <dir> --out <dir> --trial-uuid <uuid> [--rootfs-tar <tar.zst>] [--trial-rootfs-img <img.zst>]" >&2
  exit 1
}

if ! printf '%s\n' "$TRIAL_UUID" | grep -Eq '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$'; then
  echo "ERROR: Invalid --trial-uuid format: '$TRIAL_UUID'" >&2
  exit 1
fi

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
if [[ -n "$ROOTFS_TAR" && -f "$ROOTFS_TAR" ]]; then
  RFS_EX="$WORK_DIR/rfs-extract"
  mkdir -p "$RFS_EX"
  tar --zstd -xf "$ROOTFS_TAR" -C "$RFS_EX"

  python3 - "$RFS_EX" "$INITRAMFS_ROOT" << 'PYEOF'
import os, re, shutil, subprocess, sys
from pathlib import Path

rfs = Path(sys.argv[1])
dst = Path(sys.argv[2])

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
    ("usr/sbin/modprobe", "sbin/modprobe"),
    ("usr/bin/python3", "usr/bin/python3"),
]

lib_index = {}
for lib_dir in ("usr/lib/aarch64-linux-gnu", "lib/aarch64-linux-gnu", "usr/lib", "lib"):
    d = rfs / lib_dir
    if d.is_dir():
        for p in d.iterdir():
            if p.name not in lib_index:
                lib_index[p.name] = p

copied_libs = set()

def resolve_in_rfs(src_rel: str) -> Path | None:
    cur = rfs / src_rel.lstrip("/")
    for _ in range(16):
        if not cur.exists() and not cur.is_symlink():
            return None
        if cur.is_symlink():
            target = os.readlink(cur)
            if target.startswith("/"):
                cur = rfs / target.lstrip("/")
            else:
                cur = (cur.parent / target)
        else:
            break
    return cur if cur.is_file() else None

def copy_with_symlink_chain(src_rel: str, dst_rel: str) -> Path | None:
    target = resolve_in_rfs(src_rel)
    if target is None:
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
    for m in re.finditer(r"Requesting program interpreter:\s*([^\]]+)\]", proc.stdout):
        interp = m.group(1).strip().lstrip("/")
        if interp not in copied_libs:
            copied_libs.add(interp)
            real = resolve_in_rfs(interp) or resolve_in_rfs("usr/" + interp)
            if real is not None:
                out = dst / interp
                out.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(real, out)
                out.chmod(0o755)
    for m in re.finditer(r"\(NEEDED\)\s+Shared library:\s*\[([^\]]+)\]", proc.stdout):
        libname = m.group(1).strip()
        if libname in copied_libs:
            continue
        copied_libs.add(libname)
        src = lib_index.get(libname)
        if src is not None:
            real = resolve_in_rfs(str(src.relative_to(rfs)))
            if real is None:
                continue
            for out_dir in (dst / "usr/lib/aarch64-linux-gnu", dst / "lib/aarch64-linux-gnu"):
                out_dir.mkdir(parents=True, exist_ok=True)
                out = out_dir / libname
                if not out.exists():
                    shutil.copy2(real, out)
                    out.chmod(0o755)
            collect_elf_deps(real)

seen_dst = set()
for src_rel, dst_rel in wanted_bins:
    if dst_rel in seen_dst:
        continue
    real = copy_with_symlink_chain(src_rel, dst_rel)
    if real is not None:
        seen_dst.add(dst_rel)
        collect_elf_deps(real)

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
        dyn = dst_py / "lib-dynload"
        if dyn.is_dir():
            for so in dyn.glob("*.so"):
                collect_elf_deps(so)
        break
PYEOF

  # Ubuntu 26.04 minbase omits util-linux-extra (switch_root); populate pinned ARM64 busybox-static
  if [[ ! -x "$INITRAMFS_ROOT/sbin/switch_root" || ! -x "$INITRAMFS_ROOT/sbin/modprobe" ]]; then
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
    [[ -x "$INITRAMFS_ROOT/sbin/switch_root" ]] || ln -sf ../bin/busybox "$INITRAMFS_ROOT/sbin/switch_root"
    [[ -x "$INITRAMFS_ROOT/sbin/poweroff" ]] || ln -sf ../bin/busybox "$INITRAMFS_ROOT/sbin/poweroff"
    [[ -x "$INITRAMFS_ROOT/sbin/modprobe" ]] || ln -sf ../bin/busybox "$INITRAMFS_ROOT/sbin/modprobe"
    [[ -x "$INITRAMFS_ROOT/sbin/insmod" ]] || ln -sf ../bin/busybox "$INITRAMFS_ROOT/sbin/insmod"
    [[ -x "$INITRAMFS_ROOT/bin/uname" ]] || ln -sf busybox "$INITRAMFS_ROOT/bin/uname"
    [[ -x "$INITRAMFS_ROOT/bin/tr" ]] || ln -sf busybox "$INITRAMFS_ROOT/bin/tr"
  fi
  ARM64_USERLAND_POPULATED="true"
fi

# 3. Audit candidate kernel USB host, PHY, SCSI, ext4 & initramfs decompression config + copy modular closure
KREL="$(cat "$KERNEL_CAND/KERNEL_RELEASE")"
KCONFIG=""
for cand in "$KERNEL_CAND/config" "$KERNEL_CAND/kernel.config" "$KERNEL_CAND/.config"; do
  if [[ -f "$cand" ]]; then
    KCONFIG="$cand"
    break
  fi
done

MOD_LIST_FILE="$INITRAMFS_ROOT/etc/trial-initramfs-modules.list"
: > "$MOD_LIST_FILE"
BUNDLED_MODULES_JSON="$WORK_DIR/bundled-modules.json"

python3 - "$KERNEL_CAND" "$KREL" "$KCONFIG" "$INITRAMFS_ROOT" "$MOD_LIST_FILE" "$BUNDLED_MODULES_JSON" "$WORK_DIR" << 'PYEOF'
import json, shutil, subprocess, sys
from pathlib import Path

kcand = Path(sys.argv[1])
krel = sys.argv[2]
kconfig_str = sys.argv[3]
initramfs_root = Path(sys.argv[4])
mod_list_file = Path(sys.argv[5])
out_json = Path(sys.argv[6])
work_dir = Path(sys.argv[7])

# Board-matched sm8650-oneplus-caihong.dts USB-C / PHY / Storage / ext4 / Type-C / GLINK / ADSP symbols
# Only board-required early-boot USB/PHY/SCSI/ext4 symbols trigger modprobe bundling when =m.
required_early_configs = {
    "CONFIG_USB",
    "CONFIG_USB_DWC3",
    "CONFIG_USB_DWC3_QCOM",
    "CONFIG_USB_XHCI_HCD",
    "CONFIG_USB_XHCI_PLATFORM",
    "CONFIG_PHY_QCOM_QMP_COMBO",
    "CONFIG_PHY_SNPS_EUSB2",
    "CONFIG_PHY_QCOM_EUSB2_REPEATER",
    "CONFIG_SCSI",
    "CONFIG_BLK_DEV_SD",
    "CONFIG_USB_STORAGE",
    "CONFIG_EXT4_FS",
}
config_to_mod_stems = {
    "CONFIG_USB": ["usbcore", "usb-common"],
    "CONFIG_USB_DWC3": ["dwc3"],
    "CONFIG_USB_DWC3_QCOM": ["dwc3-qcom"],
    "CONFIG_USB_XHCI_HCD": ["xhci-hcd"],
    "CONFIG_USB_XHCI_PLATFORM": ["xhci-plat-hcd"],
    "CONFIG_PHY_QCOM_QMP_COMBO": ["phy-qcom-qmp-combo"],
    "CONFIG_PHY_SNPS_EUSB2": ["phy-snps-eusb2"],
    "CONFIG_PHY_QCOM_EUSB2_REPEATER": ["phy-qcom-eusb2-repeater"],
    "CONFIG_SCSI": ["scsi_mod", "scsi_common"],
    "CONFIG_BLK_DEV_SD": ["sd_mod"],
    "CONFIG_USB_STORAGE": ["usb-storage"],
    "CONFIG_EXT4_FS": ["ext4", "jbd2", "mbcache"],
}

driver_keys = [
    "CONFIG_BLK_DEV_INITRD",
    "CONFIG_RD_ZSTD",
    "CONFIG_USB",
    "CONFIG_USB_OTG",
    "CONFIG_USB_DWC3",
    "CONFIG_USB_DWC3_DUAL_ROLE",
    "CONFIG_USB_DWC3_QCOM",
    "CONFIG_USB_XHCI_HCD",
    "CONFIG_USB_XHCI_PLATFORM",
    "CONFIG_PHY_QCOM_QMP",
    "CONFIG_PHY_QCOM_QMP_COMBO",
    "CONFIG_PHY_QCOM_QMP_USB",
    "CONFIG_PHY_SNPS_EUSB2",
    "CONFIG_PHY_QCOM_EUSB2_REPEATER",
    "CONFIG_SPMI",
    "CONFIG_SPMI_MSM_PMIC_ARB",
    "CONFIG_MFD_SPMI_PMIC",
    "CONFIG_REGULATOR_QCOM_SPMI",
    "CONFIG_REGULATOR_QCOM_RPMH",
    "CONFIG_TYPEC",
    "CONFIG_TYPEC_UCSI",
    "CONFIG_UCSI_PMIC_GLINK",
    "CONFIG_TYPEC_MUX_WCD939X_USBSS",
    "CONFIG_QCOM_PMIC_GLINK",
    "CONFIG_RPMSG_QCOM_GLINK",
    "CONFIG_RPMSG_QCOM_GLINK_SMEM",
    "CONFIG_REMOTEPROC",
    "CONFIG_QCOM_Q6V5_PAS",
    "CONFIG_QCOM_Q6V5_ADSP",
    "CONFIG_SCSI",
    "CONFIG_BLK_DEV_SD",
    "CONFIG_USB_STORAGE",
    "CONFIG_USB_UAS",
    "CONFIG_EXT4_FS",
]

driver_status = {}
if kconfig_str and Path(kconfig_str).is_file():
    cfg_lines = Path(kconfig_str).read_text(encoding="utf-8", errors="replace").splitlines()
    for k in driver_keys:
        val = "unset"
        for ln in cfg_lines:
            if ln.startswith(f"{k}="):
                val = ln.split("=", 1)[1].strip()
                break
            if ln.strip() == f"# {k} is not set":
                val = "n"
                break
        driver_status[k] = val
else:
    driver_status = {k: "config_unavailable" for k in driver_keys}

modular_configs = [k for k, v in driver_status.items() if k in required_early_configs and v == "m"]
copied_mods = []
modprobe_order = []
missing_modular_deps = []

mods_tar = kcand / "modules.tar.zst"
if mods_tar.is_file() and modular_configs:
    mod_ex = work_dir / "mods"
    mod_ex.mkdir(parents=True, exist_ok=True)
    subprocess.run(["tar", "--zstd", "-xf", str(mods_tar), "-C", str(mod_ex)], check=True)
    src_mod_root = mod_ex / "lib/modules" / krel
    dst_mod_root = initramfs_root / "lib/modules" / krel
    if src_mod_root.is_dir():
        dst_mod_root.mkdir(parents=True, exist_ok=True)
        for meta in ("modules.dep", "modules.dep.bin", "modules.alias", "modules.alias.bin", "modules.builtin", "modules.order", "modules.symbols", "modules.symbols.bin"):
            mp = src_mod_root / meta
            if mp.is_file():
                shutil.copy2(mp, dst_mod_root / meta)

        # Parse modules.dep for exact transitive dependency closure
        dep_map = {}
        stem_to_rel = {}
        dep_file = src_mod_root / "modules.dep"
        if dep_file.is_file():
            for ln in dep_file.read_text(encoding="utf-8", errors="replace").splitlines():
                if ":" not in ln:
                    continue
                lhs, rhs = ln.split(":", 1)
                lhs = lhs.strip()
                deps = [d.strip() for d in rhs.split() if d.strip()]
                dep_map[lhs] = deps
                name = Path(lhs).name
                stem = name.split(".ko", 1)[0]
                stem_to_rel[stem] = lhs
                stem_to_rel[stem.replace("-", "_")] = lhs
                stem_to_rel[stem.replace("_", "-")] = lhs

        wanted_rels = []
        visited = set()

        def add_with_deps(rel: str):
            if rel in visited:
                return
            visited.add(rel)
            for d in dep_map.get(rel, []):
                add_with_deps(d)
            wanted_rels.append(rel)

        for cfg in modular_configs:
            stems = config_to_mod_stems.get(cfg, [])
            matched_any = False
            for st in stems:
                rel = stem_to_rel.get(st) or stem_to_rel.get(st.replace("-", "_"))
                if rel:
                    add_with_deps(rel)
                    matched_any = True
                    mod_name = Path(rel).name.split(".ko", 1)[0]
                    if mod_name not in modprobe_order:
                        modprobe_order.append(mod_name)
            if not matched_any:
                missing_modular_deps.append(cfg)

        for rel in wanted_rels:
            src_f = src_mod_root / rel
            if src_f.is_file():
                dst_f = dst_mod_root / rel
                dst_f.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src_f, dst_f)
                copied_mods.append(rel)
            else:
                missing_modular_deps.append(f"missing_file:{rel}")

if modprobe_order:
    mod_list_file.write_text("\n".join(modprobe_order) + "\n", encoding="utf-8")

out_json.write_text(json.dumps({
    "kconfig_path": kconfig_str or None,
    "driver_status": driver_status,
    "modular_configs": modular_configs,
    "modprobe_order": modprobe_order,
    "bundled_modules": copied_mods,
    "missing_modular_deps": missing_modular_deps,
}, indent=2), encoding="utf-8")
PYEOF

# 4. Pack cpio newc + zstd initramfs
INITRAMFS_CPIO_ZST="$OUT_DIR/initramfs-trial-usb.cpio.zst"
(
  cd "$INITRAMFS_ROOT"
  find . -print0 | LC_ALL=C sort -z | cpio --null -ov --format=newc 2>/dev/null | zstd -T0 -9 -f -o "$INITRAMFS_CPIO_ZST"
)

# 5. Build standalone trial boot image (strictly separate from install boot-userdata-v2.img, bound to TRIAL_UUID)
TRIAL_CMDLINE="console=tty0 ro caihong.trial_usb=1 caihong.trial_uuid=${TRIAL_UUID} systemd.gpt_auto=0 rd.fstab=0"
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
python3 - "$OUT_DIR" "$KREL" "$TRIAL_UUID" "$TRIAL_CMDLINE" "$ARM64_USERLAND_POPULATED" "$BUNDLED_MODULES_JSON" "$INITRAMFS_ROOT" "$TRIAL_ROOTFS_IMG" << 'PYEOF'
import hashlib, json, os, sys
from pathlib import Path

out_dir = Path(sys.argv[1])
krel = sys.argv[2]
trial_uuid = sys.argv[3]
cmdline = sys.argv[4]
arm64_pop = sys.argv[5] == "true"
mod_info = json.loads(Path(sys.argv[6]).read_text(encoding="utf-8"))
initramfs_root = Path(sys.argv[7])
trial_rootfs_img_str = sys.argv[8]

def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()

req_bins = [
    "init",
    "bin/sh",
    "usr/bin/awk",
    "bin/cat",
    "bin/grep",
    "bin/sleep",
    "bin/mkdir",
    "bin/mount",
    "bin/umount",
    "sbin/blkid",
    "sbin/switch_root",
    "usr/bin/python3",
    "usr/local/sbin/trial_usb_guard.py",
]
bins_present = {b: (initramfs_root / b).exists() and os.access(initramfs_root / b, os.X_OK) for b in req_bins}

manifest = {
    "status": "OFFLINE_BOOT_CANDIDATE_NOT_HARDWARE_TESTED",
    "hardware_test": "NOT_TESTED",
    "trial_boot_hardware_test": "NOT_TESTED",
    "arch_restore": "NOT_VERIFIED",
    "kernel_release": krel,
    "trial_uuid": trial_uuid,
    "cmdline": cmdline,
    "arm64_userland_populated": arm64_pop,
    "required_binaries_executable": bins_present,
    "kernel_usb_ext4_drivers": mod_info["driver_status"],
    "modular_configs": mod_info["modular_configs"],
    "modprobe_order": mod_info["modprobe_order"],
    "bundled_modules": mod_info["bundled_modules"],
    "missing_modular_deps": mod_info["missing_modular_deps"],
    "initramfs_file": "initramfs-trial-usb.cpio.zst",
    "initramfs_bytes": (out_dir / "initramfs-trial-usb.cpio.zst").stat().st_size,
    "initramfs_sha256": sha256(out_dir / "initramfs-trial-usb.cpio.zst"),
    "boot_image_file": "boot-trial-usb-v2.img",
    "boot_image_bytes": (out_dir / "boot-trial-usb-v2.img").stat().st_size,
    "boot_image_sha256": sha256(out_dir / "boot-trial-usb-v2.img"),
    "note": "Offline-verified paired USB trial boot + rootfs candidate ONLY. Real SM8650 USB-C host/VBUS bring-up and fastboot boot memory layout remain hardware-untested.",
}

if trial_rootfs_img_str and Path(trial_rootfs_img_str).is_file():
    trp = Path(trial_rootfs_img_str)
    manifest["trial_rootfs_file"] = trp.name
    manifest["trial_rootfs_bytes"] = trp.stat().st_size
    manifest["trial_rootfs_sha256"] = sha256(trp)

(out_dir / "trial-initramfs-manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
PYEOF

echo "[trial-initramfs] Built $INITRAMFS_CPIO_ZST and $TRIAL_BOOT_IMG (UUID=$TRIAL_UUID)"
