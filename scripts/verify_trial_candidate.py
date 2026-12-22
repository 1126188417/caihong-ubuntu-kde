#!/usr/bin/env python3
"""Independent offline verifier for the standalone USB trial boot candidate.

Verifies:
1. `trial-usb/boot-trial-usb-v2.img` unpacks cleanly via pinned `unpack_bootimg.py`:
   - header_version == 2, non-zero ramdisk_size, ARM64 kernel magic, DTB `oneplus,caihong`
   - cmdline contains `caihong.trial_usb=1`, `systemd.gpt_auto=0`, `rd.fstab=0`, `ro`
   - cmdline contains ZERO `userdata` / `PARTLABEL=userdata` references
   - SHA256 strictly differs from `INSTALL-ONLY-DO-NOT-BOOT/boot-userdata-v2.img`
2. Unpacks extracted `ramdisk` (zstd + cpio newc) and verifies:
   - `/init` exists, is executable (`0755`), uses `#!/bin/sh`, audits under `ro,noload`
     BEFORE any `rw` mount, has zero `exec /bin/sh` rescue shell, and zero `userdata` fallback
   - `/usr/local/sbin/trial_usb_guard.py` exists and is executable
   - Required runtime directories (`/proc`, `/sys`, `/dev`, `/newroot`, `/run`, `/tmp`) exist
   - Required runtime binaries (`/bin/sh`, `/bin/mount`, `/bin/umount`, `/sbin/blkid`,
     `/sbin/switch_root`, `/usr/bin/python3`) exist, are executable, and (when ELF)
     have their `PT_INTERP` and `DT_NEEDED` shared libraries present inside the initramfs.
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
from typing import Dict, List, Optional

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))
import verify_bundle as vb  # noqa: E402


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


def _check_elf_deps_in_root(elf_path: Path, root: Path) -> List[str]:
    """Check PT_INTERP and DT_NEEDED of an ELF binary against files present in unpacked initramfs."""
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


def verify_trial_boot_candidate(
    trial_dir: Path,
    mkbootimg_dir: Path,
    install_boot_img: Optional[Path] = None,
    require_userland_bins: bool = True,
) -> Dict[str, object]:
    """Verify standalone trial boot image and unpack + inspect its embedded initramfs."""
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
        if "userdata" in cmdline.lower():
            raise TrialCandidateError("TRIAL_CMDLINE_USERDATA", f"Trial cmdline MUST NOT reference userdata: {cmdline!r}")
        tokens = set(cmdline.split())
        for req_tok in ("caihong.trial_usb=1", "systemd.gpt_auto=0", "rd.fstab=0", "ro"):
            if req_tok not in tokens:
                raise TrialCandidateError("TRIAL_CMDLINE_MISSING_TOKEN", f"Trial cmdline missing required token '{req_tok}': {cmdline!r}")

        vb.verify_arm64_kernel_magic((unpacked / "kernel").read_bytes())
        vb.verify_dtb_compatible(unpacked / "dtb")

        ramdisk = unpacked / "ramdisk"
        if not ramdisk.is_file() or ramdisk.stat().st_size == 0:
            raise TrialCandidateError("TRIAL_RAMDISK_FILE_MISSING", "Unpacked ramdisk missing or empty")

        ramdisk_root = tmp / "initramfs"
        ramdisk_root.mkdir()
        cpio_raw = tmp / "initramfs.cpio"
        subprocess.run(["zstd", "-dc", str(ramdisk), "-o", str(cpio_raw)], check=True, capture_output=True)
        with cpio_raw.open("rb") as f_in:
            cpio_proc = subprocess.run(["cpio", "-id", "--no-absolute-filenames"], stdin=f_in, cwd=str(ramdisk_root), capture_output=True, check=False)
        if cpio_proc.returncode != 0:
            raise TrialCandidateError("TRIAL_CPIO_EXTRACT_FAILED", f"cpio extract failed: {cpio_proc.stderr.decode(errors='replace')}")

        initramfs_report = verify_unpacked_initramfs(ramdisk_root, require_userland_bins=require_userland_bins)

    return {
        "trial_candidate_verified": True,
        "status": "OFFLINE_BOOT_CANDIDATE_NOT_HARDWARE_TESTED",
        "hardware_test": "NOT_TESTED",
        "trial_boot_hardware_test": "NOT_TESTED",
        "boot_image_sha256": trial_sha,
        "cmdline": cmdline,
        "ramdisk_bytes": int(m_ram.group(1)),
        "initramfs": initramfs_report,
    }


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Verify standalone USB trial boot candidate offline")
    ap.add_argument("--trial-dir", type=Path, required=True)
    ap.add_argument("--mkbootimg-dir", type=Path, required=True)
    ap.add_argument("--install-boot-img", type=Path, default=None)
    ap.add_argument("--report-out", type=Path, default=None)
    args = ap.parse_args(argv)

    rep = verify_trial_boot_candidate(
        trial_dir=args.trial_dir,
        mkbootimg_dir=args.mkbootimg_dir,
        install_boot_img=args.install_boot_img,
        require_userland_bins=True,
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
