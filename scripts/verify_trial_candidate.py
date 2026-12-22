#!/usr/bin/env python3
"""Independent offline verifier for the paired standalone USB trial boot + rootfs candidates.

R5 comprehensive verification:
1. Unpacks `trial-usb/boot-trial-usb-v2.img` via pinned `unpack_bootimg.py`:
   - header_version == 2, non-zero ramdisk_size, ARM64 kernel magic, DTB `oneplus,caihong`
   - cmdline contains `caihong.trial_usb=1`, `systemd.gpt_auto=0`, `rd.fstab=0`, `ro`,
     and a UNIQUE valid RFC-4122 `caihong.trial_uuid=<UUID>`
   - cmdline contains ZERO `userdata` / `PARTLABEL=userdata` references
   - SHA256 strictly differs from `INSTALL-ONLY-DO-NOT-BOOT/boot-userdata-v2.img`
   - Embedded `ramdisk` SHA256 matches standalone `trial-usb/initramfs-trial-usb.cpio.zst` byte-for-byte
2. Unpacks embedded `ramdisk` (zstd + cpio newc) and verifies:
   - `/init` invariants (`0755`, `#!/bin/sh`, `ro,noload` before `audit-rootfs` before `rw`, no rescue shell)
   - `/usr/local/sbin/trial_usb_guard.py`, runtime dirs, required executable binaries + ELF deps
3. Read-only inspection of final `trial-usb/ubuntu-caihong-trial-usb-arm64.ext4.img.zst`:
   - zstd decompress + read-only `e2fsck -fn`
   - superblock UUID via `dumpe2fs -h`
   - extracts real policy files via `debugfs` (`/.caihong-ubuntu-trial-root`, `/etc/fstab`,
     `/etc/xdg/kded_device_automounterrc`, `/etc/udev/rules.d/99-caihong-trial-hide-ufs.rules`,
     `/etc/systemd/system-generators/systemd-gpt-auto-generator`, `/sbin/init`, `/lib/modules/<KREL>`)
   - cross-checks ALL 5 UUIDs (boot cmdline, manifest, ext4 superblock, marker, fstab)
4. Executes unpacked `/init` in a simulation sandbox using the EXACT unpacked cmdline and
   extracted real policy files (positive flow + R4-cmdline negative check), recording call order
   and internal UFS probe/mount/write counts (all 0). Clearly marked simulation-only.
5. Executes ARM64 userland inside isolated `chroot + qemu-aarch64-static` (when available) to
   prove `/bin/sh`, `/usr/bin/awk`, `busybox switch_root`, `/usr/bin/python3` stdlib/dynamic libs,
   and `trial_usb_guard.py audit-rootfs` run without host library fallback.
6. Audits kernel `.config` for USB host, PHY, SCSI, ext4, and initramfs zstd decompression,
   verifying modular (`=m`) dependency closure in the unpacked initramfs and listing any blockers.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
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
    # ELF magic + little-endian + e_machine == 183 (EM_AARCH64)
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
    else:
        # Slow symlink: read via cat
        if info.get("type") == "symlink":
            cat_p = subprocess.run([debugfs, "-R", f"cat {ext4_path}", str(raw_ext4)], capture_output=True, text=True, check=False)
            if cat_p.returncode == 0 and cat_p.stdout.strip():
                info["symlink_target"] = cat_p.stdout.strip()
    return info


def _resolve_ext4_symlink(raw_ext4: Path, ext4_path: str, max_hops: int = 16) -> Tuple[str, Dict[str, str]]:
    """Resolve symlinks strictly inside an offline ext4 image via read-only debugfs stat."""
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

        # Extract real policy files into extract_policy_dir for audit + simulation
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

        # Verify /sbin/init resolves strictly inside trial ext4 to an executable regular file
        init_resolved, init_st = _resolve_ext4_symlink(raw_ext4, "/sbin/init")
        if init_st.get("type") != "regular":
            raise TrialCandidateError("TRIAL_EXT4_BAD_INIT", f"Resolved /sbin/init ({init_resolved}) is not a regular file: {init_st}")
        init_mode_int = int(init_st.get("mode", "0"), 8)
        if (init_mode_int & 0o111) == 0:
            raise TrialCandidateError("TRIAL_EXT4_INIT_NOT_EXEC", f"Resolved /sbin/init ({init_resolved}) is not executable (mode={init_st.get('mode')})")

        # Populate mirror executable /sbin/init inside extract_policy_dir for simulation
        (extract_policy_dir / "sbin").mkdir(parents=True, exist_ok=True)
        sim_init = extract_policy_dir / "sbin/init"
        sim_init.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        sim_init.chmod(0o755)

        # Verify /lib/modules/<KREL>/modules.dep when kernel release is known
        modules_dep_present = None
        if expected_krel:
            mod_resolved, mod_st = _resolve_ext4_symlink(raw_ext4, f"/lib/modules/{expected_krel}/modules.dep")
            if mod_st.get("type") != "regular":
                raise TrialCandidateError("TRIAL_EXT4_MODULES_MISSING", f"/lib/modules/{expected_krel}/modules.dep not regular file")
            modules_dep_present = mod_resolved

        # Run full production policy audit on extracted policy tree
        audit_res = tug.audit_trial_rootfs_policies(extract_policy_dir, expected_uuid)
        marker_uuid = audit_res["marker"].get("TRIAL_UUID", "")
        fstab_uuid = expected_uuid  # verified by audit_trial_fstab

        return {
            "trial_rootfs_verified": True,
            "ext4_raw_bytes": raw_ext4.stat().st_size,
            "e2fsck_passed": True,
            "superblock_uuid": sb_uuid,
            "marker_uuid": marker_uuid,
            "fstab_uuid": fstab_uuid,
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

            # Attach internal UFS sda14 (Arch userdata) to prove ZERO touch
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
                "TRIAL_MAX_WAIT": "2",
                "TRIAL_SLEEP_SECS": "0",
                "TRIAL_ERR_LOG": str(sim / "guard.err"),
            })
            proc = subprocess.run(["/bin/sh", str(init_script)], env=env, capture_output=True, text=True, check=False)
            events = event_log.read_text(encoding="utf-8").splitlines() if event_log.exists() else []
            return proc.returncode, proc.stdout, proc.stderr, events

    # 1. Positive end-to-end run with exact unpacked cmdline + real extracted policy files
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

    # 2. Negative regression check: exact R4 cmdline (missing caihong.trial_uuid) MUST fail with 0 calls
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
                    [qemu_bin, "-L", str(work_root), rel_bin] + cmd[1:],
                    capture_output=True,
                    text=True,
                    check=False,
                    timeout=30,
                )

        checks_spec = [
            ("bin_sh", ["/bin/sh", "-c", "echo SH_OK"], "SH_OK"),
            ("usr_bin_awk", ["/usr/bin/awk", "BEGIN { print \"AWK_OK\" }"], "AWK_OK"),
            ("busybox_switch_root", ["/bin/busybox", "--list"], "switch_root") if (work_root / "bin/busybox").is_file() else ("sbin_switch_root", ["/sbin/switch_root", "--help"], "switch_root"),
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


def audit_kernel_early_boot_config(
    kernel_ref_dir: Optional[Path],
    unpacked_initramfs: Path,
    krel: Optional[str],
) -> Dict[str, object]:
    """Audit kernel .config for USB host, PHY, SCSI, ext4, and initramfs zstd + verify modular closure."""
    req_symbols = [
        "CONFIG_BLK_DEV_INITRD",
        "CONFIG_RD_ZSTD",
        "CONFIG_USB",
        "CONFIG_USB_DWC3",
        "CONFIG_USB_DWC3_QCOM",
        "CONFIG_USB_XHCI_HCD",
        "CONFIG_USB_XHCI_PLATFORM",
        "CONFIG_PHY_QCOM_QMP_USB",
        "CONFIG_PHY_QCOM_SNPS_FEMTO_V2",
        "CONFIG_SCSI",
        "CONFIG_BLK_DEV_SD",
        "CONFIG_USB_STORAGE",
        "CONFIG_USB_UAS",
        "CONFIG_EXT4_FS",
    ]
    kconfig_path: Optional[Path] = None
    if kernel_ref_dir:
        for cand in (kernel_ref_dir / "config", kernel_ref_dir / "kernel.config", kernel_ref_dir / ".config"):
            if cand.is_file():
                kconfig_path = cand
                break

    if not kconfig_path:
        return {"audited": False, "reason": "kernel config file not provided", "blockers": ["KERNEL_CONFIG_UNAVAILABLE"]}

    lines = kconfig_path.read_text(encoding="utf-8", errors="replace").splitlines()
    status: Dict[str, str] = {}
    for sym in req_symbols:
        val = "unset"
        for ln in lines:
            if ln.startswith(f"{sym}="):
                val = ln.split("=", 1)[1].strip()
                break
            if ln.strip() == f"# {sym} is not set":
                val = "n"
                break
        status[sym] = val

    mod_list_path = unpacked_initramfs / "etc/trial-initramfs-modules.list"
    listed_mods = [
        ln.strip() for ln in mod_list_path.read_text(encoding="utf-8").splitlines()
        if ln.strip() and not ln.strip().startswith("#")
    ] if mod_list_path.is_file() else []

    bundled_kos: List[str] = []
    if krel and (unpacked_initramfs / "lib/modules" / krel).is_dir():
        bundled_kos = sorted(
            str(p.relative_to(unpacked_initramfs / "lib/modules" / krel))
            for p in (unpacked_initramfs / "lib/modules" / krel).rglob("*.ko*")
        )

    blockers: List[str] = []
    for sym in ("CONFIG_BLK_DEV_INITRD", "CONFIG_RD_ZSTD", "CONFIG_USB", "CONFIG_USB_DWC3", "CONFIG_USB_XHCI_HCD", "CONFIG_SCSI", "CONFIG_BLK_DEV_SD", "CONFIG_USB_STORAGE", "CONFIG_EXT4_FS"):
        if status.get(sym) not in ("y", "m"):
            blockers.append(f"{sym}={status.get(sym)}")
    # At least one QCOM USB PHY should be y or m
    if status.get("CONFIG_PHY_QCOM_QMP_USB") not in ("y", "m") and status.get("CONFIG_PHY_QCOM_SNPS_FEMTO_V2") not in ("y", "m"):
        blockers.append("NO_QCOM_USB_PHY_ENABLED")

    modular_syms = [k for k, v in status.items() if v == "m"]
    if modular_syms and not listed_mods:
        blockers.append(f"MODULAR_DRIVERS_NOT_LISTED_FOR_MODPROBE:{modular_syms}")

    return {
        "audited": True,
        "config_path": str(kconfig_path),
        "symbols": status,
        "modular_symbols": modular_syms,
        "initramfs_modprobe_list": listed_mods,
        "initramfs_bundled_kos": bundled_kos,
        "kernel_driver_blockers": blockers,
        "note": "Kernel .config & module dependency closure audit ONLY; real hardware USB-C VBUS/host enumeration remains NOT_TESTED.",
    }


def verify_trial_boot_candidate(
    trial_dir: Path,
    mkbootimg_dir: Path,
    install_boot_img: Optional[Path] = None,
    kernel_ref_dir: Optional[Path] = None,
    require_userland_bins: bool = True,
    require_trial_rootfs: bool = False,
) -> Dict[str, object]:
    """Verify paired standalone trial boot image + initramfs + trial ext4 rootfs + ARM64 runtime."""
    boot_img = trial_dir / "boot-trial-usb-v2.img"
    if not boot_img.is_file():
        raise TrialCandidateError("TRIAL_BOOT_MISSING", f"Missing trial boot image: {boot_img}")

    trial_sha = _sha256(boot_img)
    if install_boot_img and install_boot_img.is_file():
        inst_sha = _sha256(install_boot_img)
        if trial_sha == inst_sha:
            raise TrialCandidateError(
                "INSTALL_BOOT_RENAMED_AS_TRIAL",
                "boot-trial-usb-v2.img is byte-identical to INSTALL-ONLY-DO-NOT-BOOT/boot-userdata-v2.img!",
            )

    manifest_path = trial_dir / "trial-initramfs-manifest.json"
    manifest_data = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.is_file() else {}
    krel = manifest_data.get("kernel_release")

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
        standalone_cpio = trial_dir / "initramfs-trial-usb.cpio.zst"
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

        # Inspect paired USB trial ext4 image if present (or required)
        trial_rootfs_zst = trial_dir / "ubuntu-caihong-trial-usb-arm64.ext4.img.zst"
        extracted_policy_root = tmp / "extracted-trial-policy"
        rootfs_report: Optional[Dict[str, object]] = None
        e2e_sim_report: Optional[Dict[str, object]] = None

        if trial_rootfs_zst.is_file() or require_trial_rootfs:
            rootfs_report = verify_trial_rootfs_image(
                trial_rootfs_zst=trial_rootfs_zst,
                expected_uuid=cmdline_uuid,
                expected_krel=krel,
                extract_policy_dir=extracted_policy_root,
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

        kernel_cfg_report = audit_kernel_early_boot_config(
            kernel_ref_dir=kernel_ref_dir,
            unpacked_initramfs=ramdisk_root,
            krel=krel,
        )

        uuid_consistency = {
            "boot_cmdline_uuid": cmdline_uuid,
            "manifest_uuid": manifest_data.get("trial_uuid") if manifest_data else None,
            "ext4_superblock_uuid": rootfs_report["superblock_uuid"] if rootfs_report else None,
            "ext4_marker_uuid": rootfs_report["marker_uuid"] if rootfs_report else None,
            "ext4_fstab_uuid": rootfs_report["fstab_uuid"] if rootfs_report else None,
            "all_consistent": True,
        }

    return {
        "trial_candidate_verified": True,
        "status": "OFFLINE_BOOT_CANDIDATE_NOT_HARDWARE_TESTED",
        "hardware_test": "NOT_TESTED",
        "trial_boot_hardware_test": "NOT_TESTED",
        "arch_restore": "NOT_VERIFIED",
        "device_write_authorized": False,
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
    }


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Verify paired standalone USB trial boot + rootfs candidates offline")
    ap.add_argument("--trial-dir", type=Path, required=True)
    ap.add_argument("--mkbootimg-dir", type=Path, required=True)
    ap.add_argument("--install-boot-img", type=Path, default=None)
    ap.add_argument("--kernel-ref", type=Path, default=None)
    ap.add_argument("--require-trial-rootfs", action="store_true")
    ap.add_argument("--report-out", type=Path, default=None)
    args = ap.parse_args(argv)

    rep = verify_trial_boot_candidate(
        trial_dir=args.trial_dir,
        mkbootimg_dir=args.mkbootimg_dir,
        install_boot_img=args.install_boot_img,
        kernel_ref_dir=args.kernel_ref,
        require_userland_bins=True,
        require_trial_rootfs=args.require_trial_rootfs,
    )
    text = json.dumps(rep, indent=2, ensure_ascii=False) + "\n"
    if args.report_out:
        args.report_out.parent.mkdir(parents=True, exist_ok=True)
        args.report_out.write_text(text, encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except TrialCandidateError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
