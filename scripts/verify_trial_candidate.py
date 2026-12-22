#!/usr/bin/env python3
"""Independent offline verifier for the paired standalone USB trial boot + rootfs candidates.

R6 hardening:
- Distinguishes `--strict-delivery` (default in CI; requires kernel .config, manifest,
  standalone initramfs cpio, paired trial ext4, and ARM64 QEMU execution) from
  `--limited-local` (explicitly marked `LIMITED_LOCAL_INCOMPLETE`).
- Board-accurate SM8650 (`sm8650-oneplus-caihong.dts`) USB-C dependency audit driven by
  the unpacked final DTB + final kernel `.config` + unpacked initramfs `modules.dep` and
  `.ko*` vermagic checks:
  * Checks `CONFIG_PHY_QCOM_QMP_COMBO`, `CONFIG_PHY_SNPS_EUSB2`, `CONFIG_PHY_QCOM_EUSB2_REPEATER`
    (not unrelated `CONFIG_PHY_QCOM_QMP_USB`).
  * Verifies every module in `/etc/trial-initramfs-modules.list` actually exists in
    `/lib/modules/<KREL>/`, has its full transitive `modules.dep` closure present, and
    matches `vermagic == <KREL>`.
  * Emits full `enabled_node -> compatible -> driver -> config -> builtin/module -> first_available_stage`
    table and explicit `usb_c_bootstrap_analysis` (ADSP/PMIC_GLINK/UCSI/adsp.mbn cycle risk).
- Fail-closed gate: ANY `kernel_driver_blockers` sets `trial_candidate_verified=False`,
  writes the failure report if `--report-out` is set, and raises `TrialCandidateError`
  (non-zero CLI exit, preventing CI from publishing PASSED).
- Supports `--run-trial-negatives` to run semantic negative tests on disposable copies of
  the REAL bundle and record every case's exit code, error code, reason, and release-blocking status.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import struct
import stat
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Dict, List, Optional, Tuple

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))
import trial_usb_guard as tug  # noqa: E402
import verify_bundle as vb  # noqa: E402

UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")

# SM8650 OnePlus Pad Pro (caihong) USB-C dependency specification grounded in Osilvfe/linux@bbe2bb2e
CAIHONG_USB_DEPENDENCY_SPEC = [
    {
        "component": "Early initramfs & zstd",
        "dtb_compatibles": [],
        "driver_file": "init/initramfs.c, lib/decompress_unzstd.c",
        "configs": ["CONFIG_BLK_DEV_INITRD", "CONFIG_RD_ZSTD"],
        "required_for_usb_mount": True,
        "notes": "Kernel decompression of initramfs-trial-usb.cpio.zst",
    },
    {
        "component": "USB Controller (DWC3 OTG + xHCI)",
        "dtb_compatibles": ["qcom,sm8650-dwc3", "qcom,snps-dwc3", "snps,dwc3"],
        "driver_file": "drivers/usb/dwc3/dwc3-qcom.c, drivers/usb/dwc3/core.c, drivers/usb/host/xhci-plat.c",
        "configs": ["CONFIG_USB", "CONFIG_USB_DWC3", "CONFIG_USB_DWC3_QCOM", "CONFIG_USB_XHCI_HCD", "CONFIG_USB_XHCI_PLATFORM"],
        "required_for_usb_mount": True,
        "notes": "usb_1 enabled with dr_mode=otg and usb-role-switch",
    },
    {
        "component": "USB3 + DP Combo PHY",
        "dtb_compatibles": ["qcom,sm8650-qmp-usb3-dp-phy"],
        "driver_file": "drivers/phy/qualcomm/phy-qcom-qmp-combo.c",
        "configs": ["CONFIG_PHY_QCOM_QMP_COMBO"],
        "required_for_usb_mount": True,
        "notes": "Board-matched USB3+DP combo PHY (distinct from CONFIG_PHY_QCOM_QMP_USB)",
    },
    {
        "component": "USB2 eUSB2 PHY + PM8550B Repeater",
        "dtb_compatibles": ["qcom,sm8550-snps-eusb2-phy", "qcom,pm8550b-eusb2-repeater"],
        "driver_file": "drivers/phy/phy-snps-eusb2.c, drivers/phy/qualcomm/phy-qcom-eusb2-repeater.c",
        "configs": ["CONFIG_PHY_SNPS_EUSB2", "CONFIG_PHY_QCOM_EUSB2_REPEATER"],
        "required_for_usb_mount": True,
        "notes": "USB2 high-speed PHY + SPMI PM8550B eUSB2 repeater",
    },
    {
        "component": "SPMI PMIC & RPMH Regulators",
        "dtb_compatibles": ["qcom,spmi-pmic-arb", "qcom,pm8550b"],
        "driver_file": "drivers/spmi/spmi-pmic-arb.c, drivers/regulator/qcom-rpmh-regulator.c",
        "configs": ["CONFIG_SPMI", "CONFIG_SPMI_MSM_PMIC_ARB", "CONFIG_REGULATOR_QCOM_RPMH"],
        "required_for_usb_mount": False,
        "notes": "Power rails & SPMI bus for PM8550B eUSB2 repeater",
    },
    {
        "component": "USB Mass Storage + SCSI Disk + ext4",
        "dtb_compatibles": [],
        "driver_file": "drivers/usb/storage/usb.c, drivers/scsi/sd.c, fs/ext4/super.c",
        "configs": ["CONFIG_SCSI", "CONFIG_BLK_DEV_SD", "CONFIG_USB_STORAGE", "CONFIG_EXT4_FS"],
        "required_for_usb_mount": True,
        "notes": "USB block enumeration and ext4 trial rootfs mounting",
    },
    {
        "component": "Type-C / UCSI / PMIC GLINK",
        "dtb_compatibles": ["qcom,sm8650-pmic-glink", "qcom,pmic-glink"],
        "driver_file": "drivers/soc/qcom/pmic_glink.c, drivers/usb/typec/ucsi/ucsi_glink.c",
        "configs": ["CONFIG_TYPEC", "CONFIG_TYPEC_UCSI", "CONFIG_UCSI_PMIC_GLINK", "CONFIG_QCOM_PMIC_GLINK", "CONFIG_RPMSG_QCOM_GLINK_SMEM"],
        "required_for_usb_mount": False,
        "notes": "USB-C CC/role-switch/VBUS control via ADSP PMIC GLINK service",
    },
    {
        "component": "ADSP Remoteproc (adsp.mbn + adsp_dtb.mbn)",
        "dtb_compatibles": ["qcom,sm8650-adsp-pas"],
        "driver_file": "drivers/remoteproc/qcom_q6v5_pas.c",
        "configs": ["CONFIG_REMOTEPROC", "CONFIG_QCOM_Q6V5_PAS"],
        "required_for_usb_mount": False,
        "notes": "Requires proprietary adsp.mbn & adsp_dtb.mbn if Linux must boot/restart ADSP before USB host switch",
    },
]


class TrialCandidateError(RuntimeError):
    def __init__(self, code: str, message: str):
        super().__init__(f"[{code}] {message}")
        self.code = code
        self.message = message


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _find_bin(name: str) -> str:
    found = shutil.which(name)
    if found:
        return found
    for prefix in ("/usr/sbin", "/sbin", "/usr/bin", "/bin"):
        cand = Path(prefix) / name
        if cand.is_file() and os.access(cand, os.X_OK):
            return str(cand)
    raise TrialCandidateError("TOOL_MISSING", f"Required verification tool not found: {name}")


def _is_aarch64_elf(path: Path) -> bool:
    try:
        hdr = path.read_bytes()[:20]
    except OSError:
        return False
    return len(hdr) >= 20 and hdr[:4] == b"\x7fELF" and hdr[18:20] == b"\xb7\x00"


def _check_elf_deps_in_root(elf_path: Path, root: Path) -> List[str]:
    missing: List[str] = []
    if not shutil.which("readelf"):
        return missing
    with elf_path.open("rb") as f:
        if f.read(4) != b"\x7fELF":
            return missing
    proc = subprocess.run(["readelf", "-d", "-l", str(elf_path)], capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        return missing
    for m in re.finditer(r"Requesting program interpreter:\s*([^\]]+)\]", proc.stdout):
        interp = m.group(1).strip().lstrip("/")
        if not (root / interp).exists() and not (root / "usr" / interp).exists():
            missing.append(f"PT_INTERP:/{interp}")
    search_dirs = [
        root / "lib/aarch64-linux-gnu",
        root / "usr/lib/aarch64-linux-gnu",
        root / "lib",
        root / "usr/lib",
    ]
    for m in re.finditer(r"\(NEEDED\)\s+Shared library:\s*\[([^\]]+)\]", proc.stdout):
        lib = m.group(1).strip()
        if not any((d / lib).exists() for d in search_dirs):
            missing.append(f"DT_NEEDED:{lib}")
    return missing


def extract_cmdline_trial_uuid(cmdline: str) -> str:
    """Validate trial boot cmdline tokens and return the unique RFC-4122 caihong.trial_uuid."""
    if "userdata" in cmdline.lower():
        raise TrialCandidateError("TRIAL_CMDLINE_USERDATA", f"Trial cmdline MUST NOT reference userdata: {cmdline!r}")
    tok_list = cmdline.split()
    tokens = set(tok_list)
    for req_tok in ("caihong.trial_usb=1", "systemd.gpt_auto=0", "rd.fstab=0", "ro"):
        if req_tok not in tokens:
            raise TrialCandidateError("TRIAL_CMDLINE_MISSING_TOKEN", f"Trial cmdline missing required token '{req_tok}': {cmdline!r}")
    uuid_toks = [t for t in tok_list if t.startswith("caihong.trial_uuid=")]
    if len(uuid_toks) == 0:
        raise TrialCandidateError("TRIAL_CMDLINE_MISSING_UUID", f"Trial cmdline missing required caihong.trial_uuid=<UUID>: {cmdline!r}")
    if len(uuid_toks) > 1:
        raise TrialCandidateError("TRIAL_CMDLINE_DUPLICATE_UUID", f"Trial cmdline contains duplicate caihong.trial_uuid tokens: {uuid_toks!r}")
    val = uuid_toks[0].split("=", 1)[1].strip()
    if not UUID_RE.match(val):
        raise TrialCandidateError("TRIAL_CMDLINE_INVALID_UUID", f"Trial cmdline has malformed caihong.trial_uuid={val!r}")
    return val


def verify_unpacked_initramfs(initramfs_root: Path, require_userland_bins: bool = True) -> Dict[str, object]:
    """Verify unpacked initramfs directory structure, /init invariants, and binary/library completeness."""
    init_path = initramfs_root / "init"
    if not init_path.is_file():
        raise TrialCandidateError("INIT_MISSING", f"Unpacked initramfs missing /init at {init_path}")
    mode = stat.S_IMODE(init_path.stat().st_mode)
    if (mode & 0o111) == 0:
        raise TrialCandidateError("INIT_NOT_EXECUTABLE", f"/init is not executable (mode={oct(mode)})")

    init_text = init_path.read_text(encoding="utf-8", errors="replace")
    if not init_text.startswith("#!/bin/sh"):
        raise TrialCandidateError("INIT_BAD_SHEBANG", "/init must begin with #!/bin/sh")
    if "ro,noload" not in init_text:
        raise TrialCandidateError("INIT_NO_RO_NOLOAD", "/init must mount USB root with ro,noload before auditing")
    if "audit-rootfs" not in init_text or "verify-medium" not in init_text:
        raise TrialCandidateError("INIT_MISSING_AUDIT_OR_MEDIUM_CHECK", "/init must invoke audit-rootfs and verify-medium")
    if "exec /bin/sh" in init_text:
        raise TrialCandidateError("INIT_WRITABLE_RESCUE_SHELL", "/init must not spawn an unsupervised writable /bin/sh rescue shell")
    ro_pos = init_text.find("ro,noload,nosuid,nodev")
    audit_pos = init_text.find("audit-rootfs")
    rw_pos = init_text.find("-o rw,noatime")
    if not (0 < ro_pos < audit_pos < rw_pos):
        raise TrialCandidateError(
            "INIT_MOUNT_ORDER_INVALID",
            f"/init must audit under ro,noload before rw mount (ro={ro_pos}, audit={audit_pos}, rw={rw_pos})",
        )

    guard_path = initramfs_root / "usr/local/sbin/trial_usb_guard.py"
    if not guard_path.is_file():
        raise TrialCandidateError("GUARD_MISSING", "Unpacked initramfs missing /usr/local/sbin/trial_usb_guard.py")

    req_dirs = ["proc", "sys", "dev", "newroot", "run", "tmp"]
    missing_dirs = [d for d in req_dirs if not (initramfs_root / d).is_dir()]
    if missing_dirs:
        raise TrialCandidateError("RUNTIME_DIRS_MISSING", f"Initramfs missing runtime directories: {missing_dirs}")

    req_bins = ["bin/sh", "bin/mount", "bin/umount", "sbin/blkid", "sbin/switch_root", "usr/bin/python3"]
    bin_report: Dict[str, object] = {}
    missing_bins: List[str] = []
    missing_libs: Dict[str, List[str]] = {}
    for b in req_bins:
        bp = initramfs_root / b
        ok = bp.exists() and (stat.S_IMODE(bp.stat().st_mode) & 0o111) != 0
        bin_report[b] = ok
        if not ok:
            missing_bins.append(b)
        else:
            deps = _check_elf_deps_in_root(bp, initramfs_root)
            if deps:
                missing_libs[b] = deps

    if require_userland_bins and missing_bins:
        raise TrialCandidateError("INITRAMFS_BINS_MISSING", f"Initramfs missing required executable binaries: {missing_bins}")
    if require_userland_bins and missing_libs:
        raise TrialCandidateError("INITRAMFS_LIBS_MISSING", f"Initramfs binaries missing shared libraries: {missing_libs}")

    return {
        "init_executable": True,
        "init_mode": oct(mode),
        "runtime_dirs_verified": req_dirs,
        "binaries_verified": bin_report,
        "missing_shared_libs": missing_libs,
        "ro_noload_before_audit_before_rw": True,
        "writable_rescue_shell_absent": True,
    }


def _debugfs_stat(raw_ext4: Path, ext4_path: str) -> Optional[Dict[str, str]]:
    debugfs = _find_bin("debugfs")
    proc = subprocess.run([debugfs, "-R", f"stat {ext4_path}", str(raw_ext4)], capture_output=True, text=True, check=False)
    if proc.returncode != 0 or "File not found" in proc.stderr or "Inode:" not in proc.stdout:
        return None
    out = proc.stdout
    info: Dict[str, str] = {"raw": out}
    m_type = re.search(r"Type:\s*(\S+)\s+Mode:\s*([0-7]+)", out)
    if m_type:
        info["type"] = m_type.group(1).lower()
        info["mode"] = m_type.group(2)
    m_link = re.search(r"Fast link dest:\s*\"([^\"]+)\"", out)
    if m_link:
        info["symlink_target"] = m_link.group(1)
    elif info.get("type") == "symlink":
        cat_p = subprocess.run([debugfs, "-R", f"cat {ext4_path}", str(raw_ext4)], capture_output=True, text=True, check=False)
        if cat_p.returncode == 0 and cat_p.stdout.strip():
            info["symlink_target"] = cat_p.stdout.strip()
    return info


def _resolve_ext4_symlink(raw_ext4: Path, ext4_path: str, max_hops: int = 16) -> Tuple[str, Dict[str, str]]:
    parts = [p for p in ext4_path.lstrip("/").split("/") if p and p != "."]
    cur_parts: List[str] = []
    hops = 0
    idx = 0
    last_stat: Optional[Dict[str, str]] = None

    while idx < len(parts):
        part = parts[idx]
        if part == "..":
            if cur_parts:
                cur_parts.pop()
            idx += 1
            continue
        test_path = "/" + "/".join(cur_parts + [part])
        st = _debugfs_stat(raw_ext4, test_path)
        if st is None:
            raise TrialCandidateError("EXT4_PATH_MISSING", f"Path {test_path} not found inside trial ext4 image (resolving {ext4_path})")
        if st.get("type") == "symlink":
            hops += 1
            if hops > max_hops:
                raise TrialCandidateError("EXT4_SYMLINK_LOOP", f"Symlink loop resolving {ext4_path}")
            target = st.get("symlink_target", "")
            if not target:
                raise TrialCandidateError("EXT4_SYMLINK_EMPTY", f"Empty symlink target at {test_path}")
            rem = parts[idx + 1:]
            if target.startswith("/"):
                cur_parts = []
                parts = [p for p in target.lstrip("/").split("/") if p and p != "."] + rem
            else:
                parts = [p for p in target.split("/") if p and p != "."] + rem
            idx = 0
            continue
        cur_parts.append(part)
        last_stat = st
        idx += 1

    resolved = "/" + "/".join(cur_parts)
    if last_stat is None:
        last_stat = _debugfs_stat(raw_ext4, resolved)
    if last_stat is None:
        raise TrialCandidateError("EXT4_PATH_MISSING", f"Resolved path {resolved} not found in trial ext4")
    return resolved, last_stat


def _debugfs_cat(raw_ext4: Path, ext4_path: str) -> str:
    debugfs = _find_bin("debugfs")
    proc = subprocess.run([debugfs, "-R", f"cat {ext4_path}", str(raw_ext4)], capture_output=True, text=True, check=False)
    if proc.returncode != 0 or "File not found" in proc.stderr:
        raise TrialCandidateError("EXT4_FILE_MISSING", f"Failed to read {ext4_path} from trial ext4: {proc.stderr.strip()}")
    return proc.stdout


def verify_trial_rootfs_image(
    trial_rootfs_zst: Path,
    expected_uuid: str,
    expected_krel: Optional[str],
    extract_policy_dir: Path,
) -> Dict[str, object]:
    """Read-only inspect final USB trial ext4 image, cross-check UUIDs, and extract real policy tree."""
    if not trial_rootfs_zst.is_file():
        raise TrialCandidateError("TRIAL_ROOTFS_MISSING", f"Missing paired USB trial rootfs image: {trial_rootfs_zst}")

    zstd_bin = _find_bin("zstd")
    e2fsck_bin = _find_bin("e2fsck")
    dumpe2fs_bin = _find_bin("dumpe2fs")

    with tempfile.TemporaryDirectory(prefix="caihong-trial-ext4-") as td:
        raw_ext4 = Path(td) / "trial.ext4"
        subprocess.run([zstd_bin, "-dc", str(trial_rootfs_zst), "-o", str(raw_ext4)], check=True, capture_output=True)

        fsck = subprocess.run([e2fsck_bin, "-fn", str(raw_ext4)], capture_output=True, text=True, check=False)
        if fsck.returncode != 0:
            raise TrialCandidateError("TRIAL_EXT4_FSCK_FAILED", f"e2fsck -fn failed on trial ext4: {fsck.stdout}\n{fsck.stderr}")

        sb = subprocess.run([dumpe2fs_bin, "-h", str(raw_ext4)], capture_output=True, text=True, check=False)
        if sb.returncode != 0:
            raise TrialCandidateError("TRIAL_EXT4_SUPERBLOCK_FAILED", f"dumpe2fs -h failed: {sb.stderr.strip()}")
        m_uuid = re.search(r"Filesystem UUID:\s*([0-9a-fA-F-]+)", sb.stdout)
        if not m_uuid:
            raise TrialCandidateError("TRIAL_EXT4_NO_UUID", "Could not parse Filesystem UUID from trial ext4 superblock")
        sb_uuid = m_uuid.group(1).strip()
        if sb_uuid.lower() != expected_uuid.lower():
            raise TrialCandidateError(
                "TRIAL_UUID_MISMATCH_SUPERBLOCK",
                f"Trial ext4 superblock UUID ({sb_uuid}) != boot cmdline UUID ({expected_uuid})",
            )

        extract_policy_dir.mkdir(parents=True, exist_ok=True)
        marker_txt = _debugfs_cat(raw_ext4, f"/{tug.MARKER_FILENAME}")
        (extract_policy_dir / tug.MARKER_FILENAME).write_text(marker_txt, encoding="utf-8")

        fstab_txt = _debugfs_cat(raw_ext4, "/etc/fstab")
        (extract_policy_dir / "etc").mkdir(parents=True, exist_ok=True)
        (extract_policy_dir / "etc/fstab").write_text(fstab_txt, encoding="utf-8")

        kde_txt = _debugfs_cat(raw_ext4, "/etc/xdg/kded_device_automounterrc")
        (extract_policy_dir / "etc/xdg").mkdir(parents=True, exist_ok=True)
        (extract_policy_dir / "etc/xdg/kded_device_automounterrc").write_text(kde_txt, encoding="utf-8")

        udev_txt = _debugfs_cat(raw_ext4, "/etc/udev/rules.d/99-caihong-trial-hide-ufs.rules")
        (extract_policy_dir / "etc/udev/rules.d").mkdir(parents=True, exist_ok=True)
        (extract_policy_dir / "etc/udev/rules.d/99-caihong-trial-hide-ufs.rules").write_text(udev_txt, encoding="utf-8")

        gen_st = _debugfs_stat(raw_ext4, "/etc/systemd/system-generators/systemd-gpt-auto-generator")
        if not gen_st or gen_st.get("type") != "symlink" or gen_st.get("symlink_target") != "/dev/null":
            raise TrialCandidateError(
                "TRIAL_EXT4_GPT_GEN_UNMASKED",
                f"/etc/systemd/system-generators/systemd-gpt-auto-generator is not -> /dev/null in trial ext4: {gen_st}",
            )
        gen_dst = extract_policy_dir / "etc/systemd/system-generators/systemd-gpt-auto-generator"
        gen_dst.parent.mkdir(parents=True, exist_ok=True)
        if gen_dst.exists() or gen_dst.is_symlink():
            gen_dst.unlink()
        os.symlink("/dev/null", gen_dst)

        init_resolved, init_st = _resolve_ext4_symlink(raw_ext4, "/sbin/init")
        if init_st.get("type") != "regular":
            raise TrialCandidateError("TRIAL_EXT4_BAD_INIT", f"Resolved /sbin/init ({init_resolved}) is not a regular file: {init_st}")
        init_mode_int = int(init_st.get("mode", "0"), 8)
        if (init_mode_int & 0o111) == 0:
            raise TrialCandidateError("TRIAL_EXT4_INIT_NOT_EXEC", f"Resolved /sbin/init ({init_resolved}) is not executable (mode={init_st.get('mode')})")

        (extract_policy_dir / "sbin").mkdir(parents=True, exist_ok=True)
        sim_init = extract_policy_dir / "sbin/init"
        sim_init.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        sim_init.chmod(0o755)

        modules_dep_present = None
        if expected_krel:
            mod_resolved, mod_st = _resolve_ext4_symlink(raw_ext4, f"/lib/modules/{expected_krel}/modules.dep")
            if mod_st.get("type") != "regular":
                raise TrialCandidateError("TRIAL_EXT4_MODULES_MISSING", f"/lib/modules/{expected_krel}/modules.dep not regular file")
            modules_dep_present = mod_resolved

        audit_res = tug.audit_trial_rootfs_policies(extract_policy_dir, expected_uuid)
        marker_uuid = audit_res["marker"].get("TRIAL_UUID", "")

        return {
            "trial_rootfs_verified": True,
            "ext4_raw_bytes": raw_ext4.stat().st_size,
            "e2fsck_passed": True,
            "superblock_uuid": sb_uuid,
            "marker_uuid": marker_uuid,
            "fstab_uuid": expected_uuid,
            "marker_isolated_flag": audit_res["marker"].get("ISOLATED_FROM_INTERNAL_UFS"),
            "sbin_init_resolved_in_ext4": init_resolved,
            "sbin_init_mode": init_st.get("mode"),
            "modules_dep_verified": modules_dep_present,
            "policy_audit": audit_res,
        }


def run_end_to_end_init_simulation(
    unpacked_initramfs: Path,
    cmdline: str,
    expected_uuid: str,
    extracted_policy_root: Path,
) -> Dict[str, object]:
    """Run unpacked /init with the EXACT unpacked cmdline and real extracted trial policy files."""
    init_script = unpacked_initramfs / "init"
    guard_script = unpacked_initramfs / "usr/local/sbin/trial_usb_guard.py"

    def _run_case(case_cmdline: str, attach_usb: bool) -> Tuple[int, str, str, List[str]]:
        with tempfile.TemporaryDirectory(prefix="caihong-e2e-sim-") as td:
            sim = Path(td)
            proc_dir = sim / "proc"
            sys_dir = sim / "sys"
            dev_dir = sim / "dev"
            newroot = sim / "newroot"
            bin_dir = sim / "bin"
            for d in (proc_dir, sys_dir / "class/block", dev_dir, bin_dir):
                d.mkdir(parents=True, exist_ok=True)

            ufs_blk = sys_dir / "class/block/sda14"
            ufs_blk.mkdir(parents=True, exist_ok=True)
            (ufs_blk / "dev").write_text("8:14\n", encoding="utf-8")
            (ufs_blk / "uevent").write_text("DEVNAME=sda14\nPARTNAME=userdata\n", encoding="utf-8")
            ufs_dev = sys_dir / "devices/platform/soc@0/1d84000.ufshc/host0/target0:0:0/0:0:0:0"
            ufs_dev.mkdir(parents=True, exist_ok=True)
            os.symlink(ufs_dev, ufs_blk / "device")

            if attach_usb:
                usb_blk = sys_dir / "class/block/sdb1"
                usb_blk.mkdir(parents=True, exist_ok=True)
                (usb_blk / "dev").write_text("8:17\n", encoding="utf-8")
                (usb_blk / "uevent").write_text("DEVNAME=sdb1\nPARTNAME=caihong-trial\n", encoding="utf-8")
                usb_dev = sys_dir / "devices/platform/soc@0/a600000.usb/xhci-hcd.0.auto/usb2/2-1/2-1:1.0/host1/target1:0:0/1:0:0:0"
                usb_dev.mkdir(parents=True, exist_ok=True)
                os.symlink(usb_dev, usb_blk / "device")

            (proc_dir / "cmdline").write_text(case_cmdline + "\n", encoding="utf-8")
            event_log = sim / "events.log"

            (bin_dir / "blkid").write_text(
                f"#!/usr/bin/env python3\nimport sys\n"
                f"open({str(event_log)!r}, 'a').write('BLKID ' + ' '.join(sys.argv[1:]) + '\\n')\n"
                f"if {attach_usb!r}:\n"
                f"    print('DEVNAME=/dev/sdb1\\nUUID={expected_uuid}\\nPARTLABEL=caihong-trial\\nTYPE=ext4\\n')\n",
                encoding="utf-8",
            )
            (bin_dir / "blkid").chmod(0o755)

            (bin_dir / "mount").write_text(
                f"#!/usr/bin/env python3\nimport pathlib, shutil, sys\n"
                f"open({str(event_log)!r}, 'a').write('MOUNT ' + ' '.join(sys.argv[1:]) + '\\n')\n"
                f"if '--move' in sys.argv:\n    sys.exit(0)\n"
                f"target = pathlib.Path(sys.argv[-1])\n"
                f"if target.exists():\n    shutil.rmtree(target)\n"
                f"shutil.copytree({str(extracted_policy_root)!r}, target, symlinks=True)\n",
                encoding="utf-8",
            )
            (bin_dir / "mount").chmod(0o755)

            (bin_dir / "umount").write_text(
                f"#!/usr/bin/env python3\nimport pathlib, shutil, sys\n"
                f"open({str(event_log)!r}, 'a').write('UMOUNT ' + ' '.join(sys.argv[1:]) + '\\n')\n"
                f"target = pathlib.Path(sys.argv[-1])\n"
                f"if target.exists() and target == pathlib.Path({str(newroot)!r}):\n"
                f"    shutil.rmtree(target)\n    target.mkdir(parents=True, exist_ok=True)\n",
                encoding="utf-8",
            )
            (bin_dir / "umount").chmod(0o755)

            (bin_dir / "switch_root").write_text(
                f"#!/usr/bin/env python3\nimport sys\n"
                f"open({str(event_log)!r}, 'a').write('SWITCH_ROOT ' + ' '.join(sys.argv[1:]) + '\\n')\n",
                encoding="utf-8",
            )
            (bin_dir / "switch_root").chmod(0o755)

            (bin_dir / "modprobe").write_text(
                f"#!/usr/bin/env python3\nimport sys\n"
                f"open({str(event_log)!r}, 'a').write('MODPROBE ' + ' '.join(sys.argv[1:]) + '\\n')\n",
                encoding="utf-8",
            )
            (bin_dir / "modprobe").chmod(0o755)

            env = os.environ.copy()
            env.update({
                "TRIAL_TEST_MODE": "1",
                "TRIAL_PROC_ROOT": str(proc_dir),
                "TRIAL_SYSFS_ROOT": str(sys_dir),
                "TRIAL_DEV_ROOT": str(dev_dir),
                "TRIAL_NEWROOT": str(newroot),
                "TRIAL_GUARD_BIN": str(guard_script),
                "TRIAL_PYTHON_BIN": sys.executable,
                "TRIAL_BLKID_CMD": str(bin_dir / "blkid"),
                "TRIAL_MOUNT_CMD": str(bin_dir / "mount"),
                "TRIAL_UMOUNT_CMD": str(bin_dir / "umount"),
                "TRIAL_SWITCH_ROOT_CMD": str(bin_dir / "switch_root"),
                "TRIAL_MODPROBE_CMD": str(bin_dir / "modprobe"),
                "TRIAL_MODULES_LIST": str(unpacked_initramfs / "etc/trial-initramfs-modules.list"),
                "TRIAL_MODULES_ROOT": str(unpacked_initramfs / "lib/modules"),
                "TRIAL_MAX_WAIT": "2",
                "TRIAL_SLEEP_SECS": "0",
                "TRIAL_ERR_LOG": str(sim / "guard.err"),
            })
            # Pass exact KREL from unpacked initramfs if lib/modules has a single release dir
            mod_root = unpacked_initramfs / "lib/modules"
            if mod_root.is_dir():
                krels = [p.name for p in mod_root.iterdir() if p.is_dir()]
                if len(krels) == 1:
                    env["TRIAL_KREL"] = krels[0]

            proc = subprocess.run(["/bin/sh", str(init_script)], env=env, capture_output=True, text=True, check=False)
            events = event_log.read_text(encoding="utf-8").splitlines() if event_log.exists() else []
            return proc.returncode, proc.stdout, proc.stderr, events

    rc, _, err, events = _run_case(cmdline, attach_usb=True)
    if rc != 0:
        raise TrialCandidateError("E2E_SIM_FAILED", f"Unpacked /init simulation failed (rc={rc}): {err}\nevents={events}")

    ufs_blkid = sum(1 for e in events if e.startswith("BLKID ") and "sda14" in e)
    ufs_mount = sum(1 for e in events if e.startswith("MOUNT ") and "sda14" in e)
    ufs_write = sum(1 for e in events if "sda14" in e and ("rw" in e or "WRITE" in e))
    if ufs_blkid or ufs_mount or ufs_write:
        raise TrialCandidateError("E2E_SIM_UFS_TOUCHED", f"Internal UFS touched during simulation: {events}")

    ro_idxs = [i for i, e in enumerate(events) if e.startswith("MOUNT -o ro,noload,nosuid,nodev ")]
    umount_idxs = [i for i, e in enumerate(events) if e.startswith("UMOUNT ") and "newroot" in e]
    blkid_idxs = [i for i, e in enumerate(events) if e.startswith("BLKID ")]
    rw_idxs = [i for i, e in enumerate(events) if e.startswith("MOUNT -o rw,noatime ")]
    sr_idxs = [i for i, e in enumerate(events) if e.startswith("SWITCH_ROOT ")]
    if not (ro_idxs and umount_idxs and len(blkid_idxs) >= 2 and rw_idxs and sr_idxs):
        raise TrialCandidateError("E2E_SIM_SEQUENCE_INCOMPLETE", f"Incomplete /init call sequence: {events}")
    if not (ro_idxs[-1] < umount_idxs[-1] < blkid_idxs[-1] < rw_idxs[0] < sr_idxs[0]):
        raise TrialCandidateError("E2E_SIM_SEQUENCE_ORDER_INVALID", f"Invalid /init call order: {events}")

    r4_cmdline = "console=tty0 ro caihong.trial_usb=1 systemd.gpt_auto=0 rd.fstab=0"
    r4_rc, _, r4_err, r4_events = _run_case(r4_cmdline, attach_usb=True)
    if r4_rc == 0 or "MISSING_TRIAL_UUID" not in r4_err or len(r4_events) != 0:
        raise TrialCandidateError(
            "E2E_R4_NEGATIVE_FAILED",
            f"R4 cmdline regression failed: rc={r4_rc}, err={r4_err!r}, events={r4_events}",
        )

    return {
        "simulation_only": True,
        "positive_passed": True,
        "cmdline_used": cmdline,
        "call_sequence": events,
        "internal_ufs_blkid_count": ufs_blkid,
        "internal_ufs_mount_count": ufs_mount,
        "internal_ufs_write_count": ufs_write,
        "r4_missing_uuid_regression_rejected": True,
        "r4_missing_uuid_call_count": len(r4_events),
    }


def run_arm64_userland_qemu_checks(
    unpacked_initramfs: Path,
    expected_uuid: Optional[str] = None,
    extracted_policy_root: Optional[Path] = None,
) -> Dict[str, object]:
    """Execute unpacked ARM64 binaries inside isolated chroot+qemu-aarch64-static (zero host lib fallback)."""
    qemu_bin = shutil.which("qemu-aarch64-static")
    sh_bin = unpacked_initramfs / "bin/sh"
    if not qemu_bin:
        return {"executed": False, "reason": "qemu-aarch64-static not installed on host"}
    if not sh_bin.is_file() or not _is_aarch64_elf(sh_bin):
        return {"executed": False, "reason": "unpacked /bin/sh is not an AArch64 ELF binary"}

    can_chroot = os.geteuid() == 0
    use_sudo = False
    if not can_chroot and shutil.which("sudo"):
        sp = subprocess.run(["sudo", "-n", "true"], capture_output=True, check=False)
        if sp.returncode == 0:
            can_chroot = True
            use_sudo = True

    results: Dict[str, object] = {
        "executed": True,
        "isolation_mode": "chroot_qemu_aarch64" if can_chroot else "qemu_aarch64_L_prefix",
        "checks": {},
    }

    with tempfile.TemporaryDirectory(prefix="caihong-arm64-qemu-") as td:
        work_root = Path(td) / "root"
        shutil.copytree(unpacked_initramfs, work_root, symlinks=True)
        if extracted_policy_root and extracted_policy_root.is_dir():
            shutil.copytree(extracted_policy_root, work_root / "tmp/extracted-trial-root", symlinks=True)

        if can_chroot:
            qemu_in = work_root / "usr/bin/qemu-aarch64-static"
            qemu_in.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(qemu_bin, qemu_in)
            qemu_in.chmod(0o755)

            def _exec(cmd: List[str]) -> subprocess.CompletedProcess:
                prefix = (["sudo", "-n"] if use_sudo else []) + [
                    "chroot",
                    str(work_root),
                    "/usr/bin/qemu-aarch64-static",
                    "-E",
                    "LD_LIBRARY_PATH=/lib/aarch64-linux-gnu:/usr/lib/aarch64-linux-gnu",
                    "-E",
                    "PYTHONDONTWRITEBYTECODE=1",
                ]
                return subprocess.run(prefix + cmd, capture_output=True, text=True, check=False, timeout=30)
        else:
            def _exec(cmd: List[str]) -> subprocess.CompletedProcess:
                rel_bin = str(work_root / cmd[0].lstrip("/"))
                return subprocess.run(
                    [qemu_bin, "-L", str(work_root), "-E", "PYTHONDONTWRITEBYTECODE=1", rel_bin] + cmd[1:],
                    capture_output=True,
                    text=True,
                    check=False,
                    timeout=30,
                )

        checks_spec = [
            ("bin_sh", ["/bin/sh", "-c", "echo SH_OK"], "SH_OK"),
            ("usr_bin_awk", ["/usr/bin/awk", "BEGIN { print \"AWK_OK\" }"], "AWK_OK"),
            ("busybox_switch_root", ["/bin/busybox", "--list"], "switch_root")
            if (work_root / "bin/busybox").is_file()
            else ("sbin_switch_root", ["/sbin/switch_root", "--help"], "switch_root"),
            (
                "python3_stdlib",
                [
                    "/usr/bin/python3",
                    "-B",
                    "-I",
                    "-c",
                    "import argparse, json, os, re, subprocess, sys, tempfile, pathlib, typing; print('PY_STDLIB_OK', sys.version.split()[0])",
                ],
                "PY_STDLIB_OK",
            ),
            (
                "guard_help",
                ["/usr/bin/python3", "-B", "-I", "/usr/local/sbin/trial_usb_guard.py", "--help"],
                "enumerate-select",
            ),
        ]
        if expected_uuid and extracted_policy_root and extracted_policy_root.is_dir():
            policy_arg = "/tmp/extracted-trial-root" if can_chroot else str(work_root / "tmp/extracted-trial-root")
            checks_spec.append((
                "guard_audit_real_rootfs",
                [
                    "/usr/bin/python3",
                    "-B",
                    "-I",
                    "/usr/local/sbin/trial_usb_guard.py",
                    "audit-rootfs",
                    "--expected-uuid",
                    expected_uuid,
                    "--rootfs",
                    policy_arg,
                ],
                "trial_rootfs_isolated",
            ))

        try:
            for name, cmd, expect_substr in checks_spec:
                proc = _exec(cmd)
                ok = proc.returncode == 0 and expect_substr in proc.stdout
                results["checks"][name] = {
                    "passed": ok,
                    "returncode": proc.returncode,
                    "stdout_sample": proc.stdout.strip()[:200],
                    "stderr_sample": proc.stderr.strip()[:200],
                }
                if not ok:
                    raise TrialCandidateError(
                        "ARM64_USERLAND_RUNTIME_FAILED",
                        f"ARM64 QEMU check '{name}' failed (rc={proc.returncode}): stdout={proc.stdout!r}, stderr={proc.stderr!r}",
                    )
        finally:
            if use_sudo and work_root.exists():
                subprocess.run(["sudo", "-n", "rm", "-rf", str(work_root)], check=False)

    return results


FDT_MAGIC = 0xD00DFEED
FDT_BEGIN_NODE = 1
FDT_END_NODE = 2
FDT_PROP = 3
FDT_NOP = 4
FDT_END = 9


def _parse_fdt_stringlist(raw: bytes) -> List[str]:
    parts = [s.decode("utf-8", errors="replace") for s in raw.split(b"\x00") if s]
    return parts


def parse_fdt_binary(dtb_path: Path) -> Dict[str, object]:
    """Pure-Python Flattened Device Tree (FDT v17) parser: full paths, multi-string lists, ancestor status propagation, phandle/phys/firmware-name."""
    data = dtb_path.read_bytes()
    if len(data) < 40:
        raise TrialCandidateError("DTB_INVALID", f"DTB too small ({len(data)} bytes): {dtb_path}")
    magic, totalsize, off_struct, off_strings, _off_rsv, _ver, _lcomp, _bootcpu, sz_strings, sz_struct = struct.unpack(
        ">10I", data[:40]
    )
    if magic != FDT_MAGIC:
        raise TrialCandidateError("DTB_INVALID", f"Invalid FDT magic 0x{magic:08x} in {dtb_path}")
    if off_struct + sz_struct > len(data) or off_strings + sz_strings > len(data):
        raise TrialCandidateError("DTB_INVALID", f"Truncated FDT blocks in {dtb_path}")

    def _get_str(str_off: int) -> str:
        end = data.find(b"\x00", off_strings + str_off, off_strings + sz_strings)
        if end < 0:
            end = off_strings + sz_strings
        return data[off_strings + str_off : end].decode("utf-8", errors="replace")

    pos = off_struct
    end_struct = off_struct + sz_struct
    nodes: List[Dict[str, object]] = []
    stack: List[Dict[str, object]] = []

    while pos + 4 <= end_struct:
        (tok,) = struct.unpack(">I", data[pos : pos + 4])
        pos += 4
        if tok == FDT_BEGIN_NODE:
            nul = data.find(b"\x00", pos, end_struct)
            if nul < 0:
                raise TrialCandidateError("DTB_INVALID", "Unterminated FDT node name")
            name = data[pos:nul].decode("utf-8", errors="replace")
            pos = (nul + 4) & ~3
            if not stack:
                full_path = "/"
            else:
                parent_path = stack[-1]["path"]
                full_path = ("/" + name) if parent_path == "/" else f"{parent_path}/{name}"
            node = {
                "name": name or "/",
                "path": full_path,
                "parent_disabled": bool(stack and not stack[-1]["effective_enabled"]),
                "own_status": "okay",
                "effective_enabled": not bool(stack and not stack[-1]["effective_enabled"]),
                "compatibles": [],
                "firmware_names": [],
                "phandle": None,
                "phys_phandles": [],
                "usb_role_switch": False,
                "dr_mode": None,
            }
            stack.append(node)
        elif tok == FDT_PROP:
            if pos + 8 > end_struct:
                raise TrialCandidateError("DTB_INVALID", "Truncated FDT_PROP header")
            prop_len, name_off = struct.unpack(">II", data[pos : pos + 8])
            pos += 8
            val = data[pos : pos + prop_len]
            pos = (pos + prop_len + 3) & ~3
            if not stack:
                continue
            cur = stack[-1]
            pname = _get_str(name_off)
            if pname == "compatible":
                cur["compatibles"] = _parse_fdt_stringlist(val)
            elif pname == "status":
                st = _parse_fdt_stringlist(val)
                own = st[0] if st else "okay"
                cur["own_status"] = own
                cur["effective_enabled"] = (not cur["parent_disabled"]) and (own in ("okay", "ok"))
            elif pname == "firmware-name":
                cur["firmware_names"] = _parse_fdt_stringlist(val)
            elif pname in ("phandle", "linux,phandle") and len(val) == 4:
                cur["phandle"] = struct.unpack(">I", val)[0]
            elif pname == "phys" and len(val) >= 4 and len(val) % 4 == 0:
                # Note: phys entries may have cell args; record all u32 tokens and resolve against known phandles later
                cur["phys_phandles"] = list(struct.unpack(f">{len(val)//4}I", val))
            elif pname == "usb-role-switch":
                cur["usb_role_switch"] = True
            elif pname == "dr_mode":
                dm = _parse_fdt_stringlist(val)
                cur["dr_mode"] = dm[0] if dm else None
        elif tok == FDT_END_NODE:
            if stack:
                finished = stack.pop()
                nodes.append(finished)
        elif tok == FDT_NOP:
            continue
        elif tok == FDT_END:
            break
        else:
            raise TrialCandidateError("DTB_INVALID", f"Unknown FDT token 0x{tok:08x}")

    phandle_to_node = {n["phandle"]: n for n in nodes if n["phandle"] is not None}
    for n in nodes:
        resolved_phys = []
        for tok_ph in n["phys_phandles"]:
            target = phandle_to_node.get(tok_ph)
            if target is not None:
                resolved_phys.append({
                    "path": target["path"],
                    "compatibles": target["compatibles"],
                    "effective_enabled": target["effective_enabled"],
                })
        n["resolved_phys"] = resolved_phys

    enabled_compatibles: Dict[str, List[str]] = {}
    disabled_compatibles: Dict[str, List[str]] = {}
    adsp_firmware_names: List[str] = []
    usb_controllers: List[Dict[str, object]] = []

    for n in nodes:
        comps = n["compatibles"]
        if n["effective_enabled"]:
            for c in comps:
                enabled_compatibles.setdefault(c, []).append(n["path"])
            if "qcom,sm8650-adsp-pas" in comps and n["firmware_names"]:
                adsp_firmware_names.extend(n["firmware_names"])
            if any(c in comps for c in ("qcom,sm8650-dwc3", "qcom,snps-dwc3", "snps,dwc3")):
                usb_controllers.append({
                    "path": n["path"],
                    "compatibles": comps,
                    "dr_mode": n["dr_mode"],
                    "usb_role_switch": n["usb_role_switch"],
                    "resolved_phys": n["resolved_phys"],
                })
        else:
            for c in comps:
                disabled_compatibles.setdefault(c, []).append(n["path"])

    return {
        "inspected": True,
        "method": "fdt_binary_parser",
        "node_count": len(nodes),
        "enabled_compatibles": enabled_compatibles,
        "disabled_compatibles": disabled_compatibles,
        "adsp_firmware_names": adsp_firmware_names,
        "usb_controllers": usb_controllers,
    }


def _inspect_dtb_enabled_compatibles(dtb_path: Optional[Path], strict_delivery: bool = False) -> Dict[str, object]:
    """Inspect unpacked DTB using exact FDT binary parser (never uses raw string fallback in strict mode)."""
    if not dtb_path or not dtb_path.is_file():
        return {"inspected": False, "method": "none", "enabled_compatibles": {}, "disabled_compatibles": {}, "adsp_firmware_names": [], "usb_controllers": []}
    return parse_fdt_binary(dtb_path)


def _check_exact_case_file(root: Path, rel_path: str) -> Dict[str, object]:
    """Verify rel_path exists under root with exact case-sensitive directory entries, non-empty size, and no duplicate-case siblings."""
    parts = [p for p in Path(rel_path).parts if p not in ("", ".")]
    cur = root
    duplicate_case_detected = False
    for idx, part in enumerate(parts):
        if not cur.is_dir():
            return {"present": False, "reason": f"missing_dir:{cur}", "size": 0, "duplicate_case_masking": False}
        entries = list(cur.iterdir())
        exact = [e for e in entries if e.name == part]
        ci_matches = [e for e in entries if e.name.lower() == part.lower()]
        if len(ci_matches) > 1:
            duplicate_case_detected = True
        if not exact:
            return {
                "present": False,
                "reason": "case_mismatch_or_missing",
                "ci_siblings": [e.name for e in ci_matches],
                "size": 0,
                "duplicate_case_masking": duplicate_case_detected,
            }
        cur = exact[0]
    if not cur.is_file():
        return {"present": False, "reason": "not_a_regular_file", "size": 0, "duplicate_case_masking": duplicate_case_detected}
    sz = cur.stat().st_size
    if sz <= 0:
        return {"present": False, "reason": "empty_file_0_bytes", "size": 0, "duplicate_case_masking": duplicate_case_detected}
    return {
        "present": not duplicate_case_detected,
        "reason": "duplicate_case_masking_rejected" if duplicate_case_detected else "ok",
        "size": sz,
        "sha256": _sha256(cur),
        "duplicate_case_masking": duplicate_case_detected,
    }


SYMBOL_TO_EXPECTED_MODULES: Dict[str, Tuple[str, ...]] = {
    "CONFIG_USB": ("usbcore",),
    "CONFIG_USB_DWC3": ("dwc3",),
    "CONFIG_USB_DWC3_QCOM": ("dwc3-qcom", "dwc3_qcom"),
    "CONFIG_USB_XHCI_HCD": ("xhci-hcd", "xhci_hcd"),
    "CONFIG_USB_XHCI_PLATFORM": ("xhci-plat-hcd", "xhci_plat_hcd"),
    "CONFIG_PHY_QCOM_QMP_COMBO": ("phy-qcom-qmp-combo", "phy_qcom_qmp_combo"),
    "CONFIG_PHY_SNPS_EUSB2": ("phy-snps-eusb2", "phy_snps_eusb2"),
    "CONFIG_PHY_QCOM_EUSB2_REPEATER": ("phy-qcom-eusb2-repeater", "phy_qcom_eusb2_repeater"),
    "CONFIG_SCSI": ("scsi_mod",),
    "CONFIG_BLK_DEV_SD": ("sd_mod",),
    "CONFIG_USB_STORAGE": ("usb-storage", "usb_storage"),
    "CONFIG_EXT4_FS": ("ext4",),
    "CONFIG_UCSI_PMIC_GLINK": ("ucsi_glink", "ucsi-glink"),
    "CONFIG_QCOM_PMIC_GLINK": ("pmic_glink", "pmic-glink"),
}


def _extract_ko_vermagic(ko_path: Path) -> Optional[str]:
    """Extract vermagic= string from an uncompressed or zstd/xz-compressed .ko file."""
    raw = ko_path.read_bytes()
    if ko_path.name.endswith(".zst") and shutil.which("zstd"):
        raw = subprocess.check_output(["zstd", "-dc", str(ko_path)])
    elif ko_path.name.endswith(".xz") and shutil.which("xz"):
        raw = subprocess.check_output(["xz", "-dc", str(ko_path)])
    m = re.search(rb"vermagic=([^\x00]+)", raw)
    if not m:
        return None
    return m.group(1).decode("utf-8", errors="replace").strip()


def audit_kernel_early_boot_config(
    kernel_ref_dir: Optional[Path],
    unpacked_initramfs: Path,
    krel: Optional[str],
    dtb_path: Optional[Path] = None,
    strict_delivery: bool = False,
) -> Dict[str, object]:
    """Audit final kernel .config, unpacked FDT USB-C nodes/providers, case-exact DTB firmware-name, and initramfs modular closure/vermagic."""
    all_symbols: List[str] = []
    for spec in CAIHONG_USB_DEPENDENCY_SPEC:
        for sym in spec["configs"]:
            if sym not in all_symbols:
                all_symbols.append(sym)
    for extra in ("CONFIG_USB_OTG", "CONFIG_USB_DWC3_DUAL_ROLE", "CONFIG_PHY_QCOM_QMP", "CONFIG_PHY_QCOM_QMP_USB", "CONFIG_USB_UAS", "CONFIG_TYPEC_MUX_WCD939X_USBSS", "CONFIG_QCOM_Q6V5_ADSP", "CONFIG_MFD_SPMI_PMIC", "CONFIG_REGULATOR_QCOM_SPMI"):
        if extra not in all_symbols:
            all_symbols.append(extra)

    kconfig_path: Optional[Path] = None
    if kernel_ref_dir:
        if kernel_ref_dir.is_file():
            kconfig_path = kernel_ref_dir
        else:
            for cand in (
                kernel_ref_dir / "config",
                kernel_ref_dir / "kernel-candidate.config",
                kernel_ref_dir / "kernel.config",
                kernel_ref_dir / ".config",
            ):
                if cand.is_file():
                    kconfig_path = cand
                    break

    if not kconfig_path:
        return {
            "audited": False,
            "reason": "kernel config file not provided",
            "blockers": [],
            "kernel_driver_blockers": [],
            "usb_c_role_switch_blockers": [],
        }

    lines = kconfig_path.read_text(encoding="utf-8", errors="replace").splitlines()
    status: Dict[str, str] = {}
    for sym in all_symbols:
        val = "unset"
        for ln in lines:
            if ln.startswith(f"{sym}="):
                val = ln.split("=", 1)[1].strip()
                break
            if ln.strip() == f"# {sym} is not set":
                val = "n"
                break
        status[sym] = val

    dtb_info = _inspect_dtb_enabled_compatibles(dtb_path, strict_delivery=strict_delivery)
    mod_list_path = unpacked_initramfs / "etc/trial-initramfs-modules.list"
    listed_mods = [
        ln.strip() for ln in mod_list_path.read_text(encoding="utf-8").splitlines()
        if ln.strip() and not ln.strip().startswith("#")
    ] if mod_list_path.is_file() else []

    mod_root = (unpacked_initramfs / "lib/modules" / krel) if krel else None
    bundled_kos: List[str] = []
    if mod_root and mod_root.is_dir():
        bundled_kos = sorted(
            str(p.relative_to(mod_root))
            for p in mod_root.rglob("*.ko*")
        )

    blockers: List[str] = []
    role_switch_blockers: List[str] = []

    # 1. Validate EVERY board-required symbol for early USB-C trial boot
    req_symbols = [
        "CONFIG_BLK_DEV_INITRD",
        "CONFIG_RD_ZSTD",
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
    ]
    for sym in req_symbols:
        if status.get(sym) not in ("y", "m"):
            blockers.append(f"{sym}={status.get(sym)}")

    # 1b. Single USB-C port role-switch (PC fastboot peripheral -> USB host) requires UCSI + PMIC GLINK chain
    role_switch_syms = ("CONFIG_TYPEC", "CONFIG_TYPEC_UCSI", "CONFIG_UCSI_PMIC_GLINK", "CONFIG_QCOM_PMIC_GLINK")
    for sym in role_switch_syms:
        if status.get(sym) not in ("y", "m"):
            role_switch_blockers.append(f"USB_C_ROLE_SWITCH_MISSING:{sym}={status.get(sym)}")
    blockers.extend(role_switch_blockers)

    # 1c. Validate DTB enabled providers when full board DTB (more than root stub node) is inspected
    enabled_map = dtb_info.get("enabled_compatibles", {})
    if dtb_info.get("inspected") and dtb_info.get("node_count", 0) > 1:
        required_dtb_providers = (
            ("USB_DWC3_CONTROLLER", ("qcom,sm8650-dwc3", "qcom,snps-dwc3", "snps,dwc3")),
            ("USB3_DP_COMBO_PHY", ("qcom,sm8650-qmp-usb3-dp-phy",)),
            ("USB2_EUSB2_PHY", ("qcom,sm8650-snps-eusb2-phy", "qcom,sm8550-snps-eusb2-phy")),
            ("USB2_EUSB2_REPEATER", ("qcom,pm8550b-eusb2-repeater",)),
            ("PMIC_GLINK", ("qcom,sm8650-pmic-glink", "qcom,pmic-glink")),
        )
        for label, compat_opts in required_dtb_providers:
            if not any(c in enabled_map for c in compat_opts):
                blockers.append(f"DTB_PROVIDER_MISSING_OR_DISABLED:{label}")
        for ctrl in dtb_info.get("usb_controllers", []):
            for phy_ref in ctrl.get("resolved_phys", []):
                if not phy_ref.get("effective_enabled"):
                    blockers.append(f"DTB_USB_PHY_REF_DISABLED:{ctrl['path']}->{phy_ref['path']}")

    # 2. Check modular required symbols are genuinely covered by matching module names (not substituted by unrelated modules!)
    all_req_syms = req_symbols + list(role_switch_syms)
    modular_req_syms = [sym for sym in all_req_syms if status.get(sym) == "m"]
    normalized_listed = {m.replace("-", "_") for m in listed_mods}
    if modular_req_syms:
        if not listed_mods:
            blockers.append(f"MODULAR_REQUIRED_DRIVERS_NOT_LISTED:{modular_req_syms}")
        else:
            for sym in modular_req_syms:
                expected_names = SYMBOL_TO_EXPECTED_MODULES.get(sym, ())
                if expected_names and not any(en.replace("-", "_") in normalized_listed for en in expected_names):
                    blockers.append(f"MODULAR_REQUIRED_DRIVER_UNMATCHED:{sym}:expected_one_of={list(expected_names)}:listed={listed_mods}")

    # 2b. Strictly validate EVERY module listed in /etc/trial-initramfs-modules.list
    verified_listed_modules: Dict[str, object] = {}
    if listed_mods:
        dep_file = (mod_root / "modules.dep") if mod_root else None
        if not mod_root or not dep_file or not dep_file.is_file():
            blockers.append(f"MODULES_DEP_MISSING_IN_INITRAMFS:{krel}")
        else:
            dep_map: Dict[str, List[str]] = {}
            stem_to_rel: Dict[str, str] = {}
            for ln in dep_file.read_text(encoding="utf-8", errors="replace").splitlines():
                if ":" not in ln:
                    continue
                lhs, rhs = ln.split(":", 1)
                lhs = lhs.strip()
                deps = [d.strip() for d in rhs.split() if d.strip()]
                dep_map[lhs] = deps
                stem = Path(lhs).name.split(".ko", 1)[0]
                stem_to_rel[stem] = lhs
                stem_to_rel[stem.replace("-", "_")] = lhs
                stem_to_rel[stem.replace("_", "-")] = lhs

            for mname in listed_mods:
                rel = stem_to_rel.get(mname) or stem_to_rel.get(mname.replace("-", "_"))
                if not rel:
                    blockers.append(f"MODULE_UNRESOLVED_IN_MODULES_DEP:{mname}")
                    continue
                closure: List[str] = []
                seen = set()
                stack = [rel]
                while stack:
                    cur = stack.pop()
                    if cur in seen:
                        continue
                    seen.add(cur)
                    closure.append(cur)
                    for d in dep_map.get(cur, []):
                        stack.append(d)

                missing_files = [r for r in closure if not (mod_root / r).is_file()]
                if missing_files:
                    blockers.append(f"MODULE_FILES_MISSING_IN_INITRAMFS:{mname}:{missing_files}")
                    continue

                vermagic_errors = []
                for r in closure:
                    vm = _extract_ko_vermagic(mod_root / r)
                    if not vm or (krel and vm.split()[0] != krel):
                        vermagic_errors.append(f"{r}({vm!r})")
                if vermagic_errors:
                    blockers.append(f"MODULE_VERMAGIC_MISMATCH:{mname}:{vermagic_errors}")
                    continue

                verified_listed_modules[mname] = {"ko_rel": rel, "transitive_closure": closure, "vermagic_ok": True}

    # 3. Build structured DTB -> compatible -> driver -> config -> stage dependency table
    dependency_matrix = []
    for spec in CAIHONG_USB_DEPENDENCY_SPEC:
        cfg_vals = {c: status.get(c, "unset") for c in spec["configs"]}
        matched_nodes = {c: enabled_map.get(c) for c in spec["dtb_compatibles"] if c in enabled_map}
        if all(v == "y" for v in cfg_vals.values()):
            stage = "kernel_builtin_before_initramfs"
        elif any(v == "m" for v in cfg_vals.values()):
            stage = "module_requires_initramfs_or_rootfs"
        else:
            stage = "disabled_or_unset"
        dependency_matrix.append({
            "component": spec["component"],
            "dtb_matched_nodes": matched_nodes,
            "dtb_compatibles": spec["dtb_compatibles"],
            "driver_file": spec["driver_file"],
            "configs": cfg_vals,
            "required_for_usb_mount": spec["required_for_usb_mount"],
            "first_available_stage": stage,
            "notes": spec["notes"],
        })

    # 4. Exact case-sensitive ADSP firmware check derived from DTB firmware-name (preserving case!)
    dtb_adsp_fws = dtb_info.get("adsp_firmware_names") or [
        "qcom/sm8650/Oneplus/caihong/adsp.mbn",
        "qcom/sm8650/Oneplus/caihong/adsp_dtb.mbn",
    ]
    fw_base = unpacked_initramfs / "lib/firmware"
    adsp_fw_checks = {fw_rel: _check_exact_case_file(fw_base, fw_rel) for fw_rel in dtb_adsp_fws}
    all_adsp_fw_staged = all(v["present"] for v in adsp_fw_checks.values())
    duplicate_case_masking = any(v.get("duplicate_case_masking") for v in adsp_fw_checks.values())
    if duplicate_case_masking:
        blockers.append("ADSP_FIRMWARE_DUPLICATE_CASE_MASKING")

    q6v5_pas_cfg = status.get("CONFIG_QCOM_Q6V5_PAS", "unset")
    q6v5_pas_staged_in_initramfs = any(k.replace("-", "_") == "qcom_q6v5_pas" for k in verified_listed_modules)
    bootstrap_analysis = {
        "usb_role_switch_stack_builtin": all(
            status.get(c) == "y"
            for c in ("CONFIG_TYPEC", "CONFIG_TYPEC_UCSI", "CONFIG_UCSI_PMIC_GLINK", "CONFIG_QCOM_PMIC_GLINK", "CONFIG_RPMSG_QCOM_GLINK_SMEM")
        ),
        "CONFIG_QCOM_Q6V5_PAS": q6v5_pas_cfg,
        "dtb_expected_adsp_firmware_names": dtb_adsp_fws,
        "adsp_firmware_checks": adsp_fw_checks,
        "adsp_mbn_in_initramfs": any(k.endswith("adsp.mbn") and v["present"] for k, v in adsp_fw_checks.items()),
        "adsp_dtb_in_initramfs": any(k.endswith("adsp_dtb.mbn") and v["present"] for k, v in adsp_fw_checks.items()),
        "qcom_q6v5_pas_staged_in_initramfs": q6v5_pas_staged_in_initramfs,
        "potential_bootstrap_cycle": (q6v5_pas_cfg != "y" and not q6v5_pas_staged_in_initramfs) or (not all_adsp_fw_staged),
        "four_dimension_status": {
            "1_public_bundle_dependency_gap": (
                "NONE" if (all_adsp_fw_staged and (q6v5_pas_cfg == "y" or q6v5_pas_staged_in_initramfs))
                else "MISSING_PROPRIETARY_ADSP_FW_AND_EARLY_Q6V5_PAS_MODULE"
            ),
            "2_local_repack_structural_completeness": (
                "STAGED_EXACT_CASE_FW_AND_MODULE" if (all_adsp_fw_staged and (q6v5_pas_cfg == "y" or q6v5_pas_staged_in_initramfs))
                else ("STAGED_EXACT_CASE_FW_ONLY" if all_adsp_fw_staged else "NOT_STAGED")
            ),
            "3_kernel_module_load_and_glink_service": "NOT_TESTED_UNKNOWN",
            "4_real_usb_host_and_vbus": "NOT_TESTED_UNKNOWN",
        },
        "cycle_assessment": (
            "UNRESOLVED_OFFLINE_HARDWARE_RISK: Switching single USB-C port from PC fastboot (peripheral) "
            "to USB flash drive (host + VBUS) uses usb-role-switch -> ucsi_glink -> pmic_glink -> ADSP. "
            "CONFIG_QCOM_Q6V5_PAS is modular (=m) and proprietary ADSP firmware (DTB firmware-name: "
            + ", ".join(dtb_adsp_fws)
            + ") is absent from public initramfs. Even if staged locally, real module load, GLINK service, "
            "and USB-C VBUS/host switch remain NOT_TESTED_UNKNOWN until hardware verification."
        ),
    }

    return {
        "audited": True,
        "config_path": str(kconfig_path),
        "dtb_inspection": dtb_info,
        "symbols": status,
        "modular_required_symbols": modular_req_syms,
        "initramfs_modprobe_list": listed_mods,
        "initramfs_bundled_kos": bundled_kos,
        "verified_listed_modules": verified_listed_modules,
        "dependency_matrix": dependency_matrix,
        "usb_c_bootstrap_analysis": bootstrap_analysis,
        "usb_c_role_switch_blockers": role_switch_blockers,
        "kernel_driver_blockers": blockers,
        "note": "Kernel .config, FDT DTB & module dependency closure audit ONLY; real hardware USB-C VBUS/host enumeration remains NOT_TESTED.",
    }


def verify_trial_boot_candidate(
    trial_dir: Path,
    mkbootimg_dir: Path,
    install_boot_img: Optional[Path] = None,
    kernel_ref_dir: Optional[Path] = None,
    require_userland_bins: bool = True,
    require_trial_rootfs: bool = False,
    strict_delivery: bool = False,
    report_out: Optional[Path] = None,
) -> Dict[str, object]:
    """Verify paired standalone trial boot image + initramfs + trial ext4 rootfs + ARM64 runtime + kernel config."""
    boot_img = trial_dir / "boot-trial-usb-v2.img"
    if not boot_img.is_file():
        raise TrialCandidateError("TRIAL_BOOT_MISSING", f"Missing trial boot image: {boot_img}")

    trial_sha = _sha256(boot_img)
    trial_bytes = boot_img.stat().st_size
    if install_boot_img and install_boot_img.is_file():
        inst_sha = _sha256(install_boot_img)
        if trial_sha == inst_sha:
            raise TrialCandidateError(
                "INSTALL_BOOT_RENAMED_AS_TRIAL",
                "boot-trial-usb-v2.img is byte-identical to INSTALL-ONLY-DO-NOT-BOOT/boot-userdata-v2.img!",
            )

    manifest_path = trial_dir / "trial-initramfs-manifest.json"
    if strict_delivery and not manifest_path.is_file():
        raise TrialCandidateError("STRICT_DELIVERY_EVIDENCE_MISSING", f"Missing trial-initramfs-manifest.json in {trial_dir}")
    manifest_data = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.is_file() else {}
    krel = manifest_data.get("kernel_release")

    # Cross-check manifest declared sizes & hashes against actual files (catch stale/mixed artifacts!)
    if manifest_data:
        if "boot_image_bytes" in manifest_data and int(manifest_data["boot_image_bytes"]) != trial_bytes:
            raise TrialCandidateError(
                "MANIFEST_SIZE_MISMATCH",
                f"Manifest boot_image_bytes ({manifest_data['boot_image_bytes']}) != actual ({trial_bytes})",
            )
        if "boot_image_sha256" in manifest_data and str(manifest_data["boot_image_sha256"]).lower() != trial_sha:
            raise TrialCandidateError(
                "MANIFEST_HASH_MISMATCH",
                f"Manifest boot_image_sha256 ({manifest_data['boot_image_sha256']}) != actual ({trial_sha})",
            )

    if kernel_ref_dir is None:
        bundle_cfg = trial_dir.parent / "kernel-candidate.config"
        if bundle_cfg.is_file():
            kernel_ref_dir = bundle_cfg
    if strict_delivery and kernel_ref_dir is None:
        raise TrialCandidateError("STRICT_DELIVERY_EVIDENCE_MISSING", "Strict delivery verification requires --kernel-ref or bundle kernel-candidate.config")

    standalone_cpio = trial_dir / "initramfs-trial-usb.cpio.zst"
    if strict_delivery and not standalone_cpio.is_file():
        raise TrialCandidateError("STRICT_DELIVERY_EVIDENCE_MISSING", f"Missing standalone {standalone_cpio}")
    if manifest_data and standalone_cpio.is_file():
        cpio_bytes = standalone_cpio.stat().st_size
        cpio_sha = _sha256(standalone_cpio)
        if "initramfs_bytes" in manifest_data and int(manifest_data["initramfs_bytes"]) != cpio_bytes:
            raise TrialCandidateError(
                "MANIFEST_SIZE_MISMATCH",
                f"Manifest initramfs_bytes ({manifest_data['initramfs_bytes']}) != actual ({cpio_bytes})",
            )
        if "initramfs_sha256" in manifest_data and str(manifest_data["initramfs_sha256"]).lower() != cpio_sha:
            raise TrialCandidateError(
                "MANIFEST_HASH_MISMATCH",
                f"Manifest initramfs_sha256 ({manifest_data['initramfs_sha256']}) != actual ({cpio_sha})",
            )

    trial_rootfs_zst = trial_dir / "ubuntu-caihong-trial-usb-arm64.ext4.img.zst"
    if (strict_delivery or require_trial_rootfs) and not trial_rootfs_zst.is_file():
        raise TrialCandidateError("STRICT_DELIVERY_EVIDENCE_MISSING", f"Missing paired USB trial ext4 image: {trial_rootfs_zst}")
    if manifest_data and trial_rootfs_zst.is_file():
        rfs_zst_bytes = trial_rootfs_zst.stat().st_size
        rfs_zst_sha = _sha256(trial_rootfs_zst)
        if "trial_rootfs_bytes" in manifest_data and int(manifest_data["trial_rootfs_bytes"]) != rfs_zst_bytes:
            raise TrialCandidateError(
                "MANIFEST_SIZE_MISMATCH",
                f"Manifest trial_rootfs_bytes ({manifest_data['trial_rootfs_bytes']}) != actual ({rfs_zst_bytes})",
            )
        if "trial_rootfs_sha256" in manifest_data and str(manifest_data["trial_rootfs_sha256"]).lower() != rfs_zst_sha:
            raise TrialCandidateError(
                "MANIFEST_HASH_MISMATCH",
                f"Manifest trial_rootfs_sha256 ({manifest_data['trial_rootfs_sha256']}) != actual ({rfs_zst_sha})",
            )

    with tempfile.TemporaryDirectory(prefix="caihong-verify-trial-") as td:
        tmp = Path(td)
        unpacked = tmp / "boot"
        unpacked.mkdir()
        proc = subprocess.run(
            [sys.executable, str(mkbootimg_dir / "unpack_bootimg.py"), "--boot_img", str(boot_img), "--out", str(unpacked)],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            raise TrialCandidateError("TRIAL_UNPACK_FAILED", f"unpack_bootimg failed: {proc.stderr.strip()}")
        out_txt = proc.stdout

        m_hv = re.search(r"boot image header version:\s*(\d+)", out_txt)
        if not m_hv or int(m_hv.group(1)) != 2:
            raise TrialCandidateError("TRIAL_HEADER_VERSION", f"Expected header_version=2, got: {out_txt}")

        m_ram = re.search(r"ramdisk size:\s*(\d+)", out_txt)
        if not m_ram or int(m_ram.group(1)) <= 0:
            raise TrialCandidateError("TRIAL_RAMDISK_EMPTY", f"Trial boot image must include a non-empty ramdisk: {out_txt}")

        m_cmd = re.search(r"command line args:\s*(.*)", out_txt)
        cmdline = m_cmd.group(1).strip() if m_cmd else ""
        cmdline_uuid = extract_cmdline_trial_uuid(cmdline)

        if manifest_data:
            man_uuid = manifest_data.get("trial_uuid", "")
            if man_uuid.lower() != cmdline_uuid.lower():
                raise TrialCandidateError(
                    "TRIAL_UUID_MISMATCH_MANIFEST",
                    f"Manifest trial_uuid ({man_uuid!r}) != unpacked boot cmdline UUID ({cmdline_uuid!r})",
                )

        vb.verify_arm64_kernel_magic((unpacked / "kernel").read_bytes())
        vb.verify_dtb_compatible(unpacked / "dtb")

        ramdisk = unpacked / "ramdisk"
        if not ramdisk.is_file() or ramdisk.stat().st_size == 0:
            raise TrialCandidateError("TRIAL_RAMDISK_FILE_MISSING", "Unpacked ramdisk missing or empty")

        ramdisk_sha = _sha256(ramdisk)
        ramdisk_matches_standalone = None
        if standalone_cpio.is_file():
            standalone_sha = _sha256(standalone_cpio)
            if standalone_sha != ramdisk_sha:
                raise TrialCandidateError(
                    "TRIAL_RAMDISK_MISMATCH",
                    f"Embedded ramdisk SHA256 ({ramdisk_sha}) != standalone {standalone_cpio.name} ({standalone_sha})",
                )
            ramdisk_matches_standalone = True

        ramdisk_root = tmp / "initramfs"
        ramdisk_root.mkdir()
        cpio_raw = tmp / "initramfs.cpio"
        subprocess.run([_find_bin("zstd"), "-dc", str(ramdisk), "-o", str(cpio_raw)], check=True, capture_output=True)
        with cpio_raw.open("rb") as f_in:
            cpio_proc = subprocess.run([_find_bin("cpio"), "-id", "--no-absolute-filenames"], stdin=f_in, cwd=str(ramdisk_root), capture_output=True, check=False)
        if cpio_proc.returncode != 0:
            raise TrialCandidateError("TRIAL_CPIO_EXTRACT_FAILED", f"cpio extract failed: {cpio_proc.stderr.decode(errors='replace')}")

        initramfs_report = verify_unpacked_initramfs(ramdisk_root, require_userland_bins=require_userland_bins)

        kernel_cfg_report = audit_kernel_early_boot_config(
            kernel_ref_dir=kernel_ref_dir,
            unpacked_initramfs=ramdisk_root,
            krel=krel,
            dtb_path=unpacked / "dtb",
            strict_delivery=strict_delivery,
        )
        blockers = list(kernel_cfg_report.get("kernel_driver_blockers", []))
        if strict_delivery and not kernel_cfg_report.get("audited"):
            blockers.append("KERNEL_CONFIG_NOT_AUDITED")

        if blockers:
            fail_report = {
                "trial_candidate_verified": False,
                "verification_scope": "FAILED",
                "strict_delivery": strict_delivery,
                "status": "FAILED_EARLY_BOOT_BLOCKERS",
                "hardware_test": "NOT_TESTED",
                "trial_boot_hardware_test": "NOT_TESTED",
                "arch_restore": "NOT_VERIFIED",
                "device_write_authorized": False,
                "boot_image_sha256": trial_sha,
                "ramdisk_sha256": ramdisk_sha,
                "ramdisk_matches_standalone": ramdisk_matches_standalone,
                "cmdline": cmdline,
                "ramdisk_bytes": int(m_ram.group(1)),
                "initramfs": initramfs_report,
                "kernel_early_boot_config": kernel_cfg_report,
                "blocking_errors": blockers,
            }
            if report_out:
                report_out.parent.mkdir(parents=True, exist_ok=True)
                report_out.write_text(json.dumps(fail_report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            raise TrialCandidateError(
                "KERNEL_EARLY_BOOT_BLOCKERS",
                f"Early-boot kernel/module blockers prevent verification pass: {blockers}",
            )

        extracted_policy_root = tmp / "extracted-trial-policy"
        rootfs_report: Optional[Dict[str, object]] = None
        e2e_sim_report: Optional[Dict[str, object]] = None

        if trial_rootfs_zst.is_file():
            rootfs_report = verify_trial_rootfs_image(
                trial_rootfs_zst=trial_rootfs_zst,
                expected_uuid=cmdline_uuid,
                expected_krel=krel,
                extract_policy_dir=extracted_policy_root,
            )
            if manifest_data and "trial_rootfs_raw_bytes" in manifest_data:
                if int(manifest_data["trial_rootfs_raw_bytes"]) != int(rootfs_report["ext4_raw_bytes"]):
                    raise TrialCandidateError(
                        "MANIFEST_SIZE_MISMATCH",
                        f"Manifest trial_rootfs_raw_bytes ({manifest_data['trial_rootfs_raw_bytes']}) != actual ({rootfs_report['ext4_raw_bytes']})",
                    )
            e2e_sim_report = run_end_to_end_init_simulation(
                unpacked_initramfs=ramdisk_root,
                cmdline=cmdline,
                expected_uuid=cmdline_uuid,
                extracted_policy_root=extracted_policy_root,
            )

        arm64_qemu_report = run_arm64_userland_qemu_checks(
            unpacked_initramfs=ramdisk_root,
            expected_uuid=cmdline_uuid,
            extracted_policy_root=extracted_policy_root if extracted_policy_root.is_dir() else None,
        )
        if strict_delivery and not arm64_qemu_report.get("executed"):
            raise TrialCandidateError(
                "STRICT_DELIVERY_EVIDENCE_MISSING",
                f"Strict delivery requires ARM64 QEMU userland verification: {arm64_qemu_report.get('reason')}",
            )

        all_required_evidence_present = bool(
            manifest_data
            and ramdisk_matches_standalone is True
            and rootfs_report is not None
            and arm64_qemu_report.get("executed") is True
            and kernel_cfg_report.get("audited") is True
        )
        # R7 P1: strict_delivery MUST constrain verification_scope; limited mode NEVER returns STRICT_DELIVERY_PASSED!
        if blockers:
            scope = "FAILED"
        elif not strict_delivery:
            scope = "LIMITED_LOCAL_VERIFIED" if all_required_evidence_present else "LIMITED_LOCAL_INCOMPLETE"
        else:
            scope = "STRICT_DELIVERY_PASSED" if all_required_evidence_present else "FAILED"

        uuid_consistency = {
            "boot_cmdline_uuid": cmdline_uuid,
            "manifest_uuid": manifest_data.get("trial_uuid") if manifest_data else None,
            "ext4_superblock_uuid": rootfs_report["superblock_uuid"] if rootfs_report else None,
            "ext4_marker_uuid": rootfs_report["marker_uuid"] if rootfs_report else None,
            "ext4_fstab_uuid": rootfs_report["fstab_uuid"] if rootfs_report else None,
            "all_consistent": True,
        }

        report = {
            "trial_candidate_verified": (len(blockers) == 0),
            "verification_scope": scope,
            "strict_delivery": strict_delivery,
            "status": "OFFLINE_BOOT_CANDIDATE_NOT_HARDWARE_TESTED",
            "hardware_test": "NOT_TESTED",
            "trial_boot_hardware_test": "NOT_TESTED",
            "arch_restore": "NOT_VERIFIED",
            "device_write_authorized": False,
            "boot_image_bytes": trial_bytes,
            "boot_image_sha256": trial_sha,
            "ramdisk_sha256": ramdisk_sha,
            "ramdisk_matches_standalone": ramdisk_matches_standalone,
            "cmdline": cmdline,
            "ramdisk_bytes": int(m_ram.group(1)),
            "uuid_consistency": uuid_consistency,
            "initramfs": initramfs_report,
            "trial_rootfs": rootfs_report,
            "e2e_init_simulation": e2e_sim_report,
            "arm64_userland_qemu": arm64_qemu_report,
            "kernel_early_boot_config": kernel_cfg_report,
            "blocking_errors": blockers,
        }

        if report_out:
            report_out.parent.mkdir(parents=True, exist_ok=True)
            report_out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

        if blockers:
            raise TrialCandidateError(
                "KERNEL_EARLY_BOOT_BLOCKERS",
                f"Early-boot kernel/module blockers prevent verification pass: {blockers}",
            )

        return report


def _flip_single_kconfig_symbol(orig_cfg_text: str, symbol: str, new_line: str) -> str:
    """Flip EXACTLY ONE kernel config symbol in a real .config copy."""
    out_lines = []
    replaced = False
    for ln in orig_cfg_text.splitlines():
        if ln.startswith(f"{symbol}=") or ln.strip() == f"# {symbol} is not set":
            if not replaced:
                out_lines.append(new_line)
                replaced = True
        else:
            out_lines.append(ln)
    if not replaced:
        out_lines.append(new_line)
    return "\n".join(out_lines) + "\n"


def run_trial_negative_suite(
    trial_dir: Path,
    mkbootimg_dir: Path,
    install_boot_img: Optional[Path],
    kernel_ref_dir: Optional[Path],
) -> Dict[str, object]:
    """Run REAL CLI subprocess negative tests on disposable copies of the real trial bundle (single-variable mutations) + record actual process exit codes."""
    cases = []
    script_self = Path(__file__).resolve()

    # Locate real kernel config text so config negative tests mutate ONLY ONE variable at a time
    real_cfg_text = ""
    if kernel_ref_dir:
        cands = [kernel_ref_dir] if kernel_ref_dir.is_file() else [
            kernel_ref_dir / "config",
            kernel_ref_dir / "kernel-candidate.config",
            kernel_ref_dir / "kernel.config",
            kernel_ref_dir / ".config",
        ]
        for c in cands:
            if c.is_file():
                real_cfg_text = c.read_text(encoding="utf-8", errors="replace")
                break

    def _run_cli_negative(name: str, expected_code: str, cli_args: List[str], mutation_desc: str) -> None:
        proc = subprocess.run(
            [sys.executable, str(script_self)] + cli_args,
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode == 0:
            raise TrialCandidateError(
                "NEGATIVE_CASE_UNEXPECTEDLY_PASSED",
                f"CLI negative case '{name}' exited 0 but MUST fail with {expected_code}",
            )
        combined = (proc.stderr or "") + "\n" + (proc.stdout or "")
        matched = f"[{expected_code}]" in combined
        cases.append({
            "case": name,
            "execution_mode": "real_cli_subprocess",
            "mutation": mutation_desc,
            "expected_code": expected_code,
            "matched": matched,
            "actual_exit_code": proc.returncode,
            "blocks_release": True,
            "stderr_excerpt": proc.stderr.strip()[:500],
        })
        if not matched:
            raise TrialCandidateError(
                "NEGATIVE_CASE_WRONG_CODE",
                f"CLI case '{name}' exited {proc.returncode} without [{expected_code}]: {proc.stderr.strip()}",
            )

    def _shallow_copy_trial_dir(src: Path, dst: Path) -> None:
        dst.mkdir(parents=True, exist_ok=True)
        for item in src.iterdir():
            target = dst / item.name
            if item.name.endswith(".ext4.img.zst"):
                os.symlink(item.resolve(), target)
            elif item.is_dir():
                shutil.copytree(item, target)
            else:
                shutil.copy2(item, target)

    with tempfile.TemporaryDirectory(prefix="caihong-trial-negs-") as td:
        tmp = Path(td)
        base_args = ["--mkbootimg-dir", str(mkbootimg_dir), "--strict-delivery"]
        if install_boot_img and install_boot_img.is_file():
            base_args.extend(["--install-boot-img", str(install_boot_img)])

        # Case 1 (single-variable config flip): flip ONLY CONFIG_EXT4_FS=n in real .config
        k_ext4 = tmp / "k_single_ext4_n.config"
        k_ext4.write_text(_flip_single_kconfig_symbol(real_cfg_text, "CONFIG_EXT4_FS", "# CONFIG_EXT4_FS is not set"), encoding="utf-8")
        _run_cli_negative(
            "cli_single_var_ext4_disabled",
            "KERNEL_EARLY_BOOT_BLOCKERS",
            ["--trial-dir", str(trial_dir), "--kernel-ref", str(k_ext4)] + base_args,
            "Single-variable mutation on real kernel config: CONFIG_EXT4_FS=n",
        )

        # Case 2 (single-variable config flip): flip ONLY CONFIG_UCSI_PMIC_GLINK=n in real .config
        k_ucsi = tmp / "k_single_ucsi_n.config"
        k_ucsi.write_text(_flip_single_kconfig_symbol(real_cfg_text, "CONFIG_UCSI_PMIC_GLINK", "# CONFIG_UCSI_PMIC_GLINK is not set"), encoding="utf-8")
        _run_cli_negative(
            "cli_single_var_ucsi_pmic_glink_disabled",
            "KERNEL_EARLY_BOOT_BLOCKERS",
            ["--trial-dir", str(trial_dir), "--kernel-ref", str(k_ucsi)] + base_args,
            "Single-variable mutation on real kernel config: CONFIG_UCSI_PMIC_GLINK=n",
        )

        # Case 3 (board PHY trio disabled while keeping QMP_USB=m)
        k_phy = tmp / "k_board_phys_disabled.config"
        phy_txt = _flip_single_kconfig_symbol(real_cfg_text, "CONFIG_PHY_QCOM_QMP_COMBO", "# CONFIG_PHY_QCOM_QMP_COMBO is not set")
        phy_txt = _flip_single_kconfig_symbol(phy_txt, "CONFIG_PHY_SNPS_EUSB2", "# CONFIG_PHY_SNPS_EUSB2 is not set")
        phy_txt = _flip_single_kconfig_symbol(phy_txt, "CONFIG_PHY_QCOM_EUSB2_REPEATER", "# CONFIG_PHY_QCOM_EUSB2_REPEATER is not set")
        k_phy.write_text(phy_txt, encoding="utf-8")
        _run_cli_negative(
            "cli_board_phys_disabled_with_qmp_usb_m",
            "KERNEL_EARLY_BOOT_BLOCKERS",
            ["--trial-dir", str(trial_dir), "--kernel-ref", str(k_phy)] + base_args,
            "Disable QMP_COMBO + SNPS_EUSB2 + QCOM_EUSB2_REPEATER while keeping QMP_USB=m",
        )

        # Case 4: Missing standalone cpio in --strict-delivery mode
        t_no_cpio = tmp / "t_no_cpio"
        _shallow_copy_trial_dir(trial_dir, t_no_cpio)
        if (t_no_cpio / "initramfs-trial-usb.cpio.zst").is_file():
            (t_no_cpio / "initramfs-trial-usb.cpio.zst").unlink()
        c4_args = ["--trial-dir", str(t_no_cpio)] + base_args
        if kernel_ref_dir:
            c4_args.extend(["--kernel-ref", str(kernel_ref_dir)])
        _run_cli_negative(
            "cli_missing_standalone_cpio_strict",
            "STRICT_DELIVERY_EVIDENCE_MISSING",
            c4_args,
            "Delete standalone initramfs-trial-usb.cpio.zst from disposable trial copy",
        )

        # Case 5: Missing kernel config in --strict-delivery mode
        t_no_cfg = tmp / "isolated_no_cfg" / "trial-usb"
        _shallow_copy_trial_dir(trial_dir, t_no_cfg)
        _run_cli_negative(
            "cli_missing_kernel_config_strict",
            "STRICT_DELIVERY_EVIDENCE_MISSING",
            ["--trial-dir", str(t_no_cfg)] + base_args,
            "Omit --kernel-ref and bundle kernel-candidate.config in strict delivery mode",
        )

        # Case 6: Stale manifest boot_image_sha256 -> MUST fail with MANIFEST_HASH_MISMATCH
        t_stale_hash = tmp / "t_stale_hash"
        _shallow_copy_trial_dir(trial_dir, t_stale_hash)
        man_p = t_stale_hash / "trial-initramfs-manifest.json"
        if man_p.is_file():
            man_obj = json.loads(man_p.read_text(encoding="utf-8"))
            man_obj["boot_image_sha256"] = "0" * 64
            man_p.write_text(json.dumps(man_obj, indent=2) + "\n", encoding="utf-8")
            c6_args = ["--trial-dir", str(t_stale_hash)] + base_args
            if kernel_ref_dir:
                c6_args.extend(["--kernel-ref", str(kernel_ref_dir)])
            _run_cli_negative(
                "cli_stale_manifest_boot_hash",
                "MANIFEST_HASH_MISMATCH",
                c6_args,
                "Tamper trial-initramfs-manifest.json boot_image_sha256 to stale hash",
            )

        # Case 7: Tampered manifest trial_uuid -> MUST fail with TRIAL_UUID_MISMATCH_MANIFEST
        t_bad_uuid = tmp / "t_bad_uuid"
        _shallow_copy_trial_dir(trial_dir, t_bad_uuid)
        man_p2 = t_bad_uuid / "trial-initramfs-manifest.json"
        if man_p2.is_file():
            man_obj2 = json.loads(man_p2.read_text(encoding="utf-8"))
            man_obj2["trial_uuid"] = "00000000-0000-4000-8000-000000000000"
            man_p2.write_text(json.dumps(man_obj2, indent=2) + "\n", encoding="utf-8")
            c7_args = ["--trial-dir", str(t_bad_uuid)] + base_args
            if kernel_ref_dir:
                c7_args.extend(["--kernel-ref", str(kernel_ref_dir)])
            _run_cli_negative(
                "cli_manifest_uuid_tampered",
                "TRIAL_UUID_MISMATCH_MANIFEST",
                c7_args,
                "Tamper trial-initramfs-manifest.json trial_uuid",
            )

    return {
        "negative_cases_total": len(cases),
        "all_blocked_as_expected": True,
        "execution_mode": "real_cli_subprocess",
        "cases": cases,
    }


def run_boot_repack_synthetic_proof(trial_dir: Path, mkbootimg_dir: Path) -> Dict[str, object]:
    """R7 P0: Run production _stage_early_adsp_firmware_in_trial_boot on a temp copy of real trial boot with synthetic hash-verified files + prove modified dtb_offset fails."""
    import firmware_tool as ft  # noqa: E402

    with tempfile.TemporaryDirectory(prefix="caihong-boot-repack-proof-") as td:
        tmp = Path(td)
        t_copy = tmp / "trial-copy"
        t_copy.mkdir()
        for fn in ("boot-trial-usb-v2.img", "initramfs-trial-usb.cpio.zst", "trial-initramfs-manifest.json"):
            src = trial_dir / fn
            if src.is_file():
                shutil.copy2(src, t_copy / fn)

        # Synthetic non-empty test firmware files (NEVER marked hardware-ready!)
        synth_fw = tmp / "synth-fw"
        trusted = {}
        for rel in ft.EARLY_ADSP_FW_RELS:
            dest = synth_fw / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            payload = f"SYNTHETIC-CI-TEST-ONLY-{rel}".encode("utf-8") * 64
            dest.write_bytes(payload)
            trusted[rel] = ft.sha256_file(dest)

        repack_res = ft._stage_early_adsp_firmware_in_trial_boot(
            t_copy, synth_fw, trusted, mkbootimg_dir, tmp / "work"
        )

        # Negative proof: rebuild a copy with altered dtb_offset=0x01f00000 and verify verify_boot_repack_preserved REJECTS it!
        before_dir = tmp / "neg-before"
        before_layout = ft.inspect_boot_image_layout(trial_dir / "boot-trial-usb-v2.img", mkbootimg_dir, before_dir)
        bad_boot = tmp / "bad-dtb-offset.img"
        subprocess.run(
            [
                sys.executable,
                str(mkbootimg_dir / "mkbootimg.py"),
                "--header_version", str(before_layout["header_version"]),
                "--pagesize", str(before_layout["pagesize"]),
                "--base", "0x00000000",
                "--kernel_offset", str(before_layout["kernel_load_addr"]),
                "--ramdisk_offset", str(before_layout["ramdisk_load_addr"]),
                "--second_offset", str(before_layout["second_load_addr"]),
                "--tags_offset", str(before_layout["tags_load_addr"]),
                "--dtb_offset", "0x01f00000",
                "--kernel", str(before_dir / "kernel"),
                "--ramdisk", str(t_copy / "initramfs-trial-usb.cpio.zst"),
                "--dtb", str(before_dir / "dtb"),
                "--cmdline", str(before_layout["cmdline"]),
                "--output", str(bad_boot),
            ],
            check=True,
            capture_output=True,
        )
        bad_after = ft.inspect_boot_image_layout(bad_boot, mkbootimg_dir, tmp / "neg-after")
        neg_rejected = False
        neg_error = ""
        try:
            ft.verify_boot_repack_preserved(before_layout, bad_after)
        except RuntimeError as exc:
            neg_rejected = "BOOT_LAYOUT_MISMATCH" in str(exc) and "dtb_addr" in str(exc)
            neg_error = str(exc)
        if not neg_rejected:
            raise TrialCandidateError(
                "BOOT_LAYOUT_NEGATIVE_FAILED",
                f"Altered dtb_offset=0x01f00000 copy was NOT rejected as expected: {neg_error}",
            )

        return {
            "synthetic_test_only": True,
            "hardware_ready": False,
            "production_repack_result": repack_res,
            "altered_dtb_offset_negative": {
                "altered_dtb_offset": "0x01f00000",
                "rejected": True,
                "error": neg_error,
            },
            "caveat": "Preserving boot header v2 offsets proves layout parity only; real bootloader RAM placement of 36 MiB+ ramdisk remains NOT_TESTED on hardware.",
        }


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Verify paired standalone USB trial boot + rootfs candidates offline")
    ap.add_argument("--trial-dir", type=Path, required=True)
    ap.add_argument("--mkbootimg-dir", type=Path, required=True)
    ap.add_argument("--install-boot-img", type=Path, default=None)
    ap.add_argument("--kernel-ref", type=Path, default=None)
    ap.add_argument("--require-trial-rootfs", action="store_true")
    ap.add_argument("--strict-delivery", action="store_true", help="Fail if any required evidence (config, manifest, cpio, trial ext4, QEMU) is missing")
    ap.add_argument("--limited-local", action="store_true", help="Allow partial local verification when host lacks QEMU or kernel ref (never reports STRICT_DELIVERY_PASSED)")
    ap.add_argument("--run-trial-negatives", action="store_true", help="Run real CLI subprocess negative checks on disposable copies of the real trial bundle")
    ap.add_argument("--negatives-out", type=Path, default=None)
    ap.add_argument("--run-boot-repack-proof", action="store_true", help="Run production synthetic early-ADSP boot repack proof + altered dtb_offset negative check")
    ap.add_argument("--repack-proof-out", type=Path, default=None)
    ap.add_argument("--report-out", type=Path, default=None)
    args = ap.parse_args(argv)

    strict_mode = bool(args.strict_delivery and not args.limited_local)
    rep = verify_trial_boot_candidate(
        trial_dir=args.trial_dir,
        mkbootimg_dir=args.mkbootimg_dir,
        install_boot_img=args.install_boot_img,
        kernel_ref_dir=args.kernel_ref,
        require_userland_bins=True,
        require_trial_rootfs=args.require_trial_rootfs or strict_mode,
        strict_delivery=strict_mode,
        report_out=args.report_out,
    )
    if args.run_trial_negatives:
        neg_rep = run_trial_negative_suite(
            trial_dir=args.trial_dir,
            mkbootimg_dir=args.mkbootimg_dir,
            install_boot_img=args.install_boot_img,
            kernel_ref_dir=args.kernel_ref,
        )
        rep["trial_negative_tests"] = neg_rep
        if args.negatives_out:
            args.negatives_out.parent.mkdir(parents=True, exist_ok=True)
            args.negatives_out.write_text(json.dumps(neg_rep, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        if args.report_out:
            args.report_out.write_text(json.dumps(rep, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    if args.run_boot_repack_proof:
        repack_proof = run_boot_repack_synthetic_proof(
            trial_dir=args.trial_dir,
            mkbootimg_dir=args.mkbootimg_dir,
        )
        rep["boot_repack_synthetic_proof"] = repack_proof
        if args.repack_proof_out:
            args.repack_proof_out.parent.mkdir(parents=True, exist_ok=True)
            args.repack_proof_out.write_text(json.dumps(repack_proof, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        if args.report_out:
            args.report_out.write_text(json.dumps(rep, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    print(json.dumps(rep, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except TrialCandidateError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
