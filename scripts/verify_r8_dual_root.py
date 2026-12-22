#!/usr/bin/env python3
"""R8 Enhanced: Independent read-only dual-root (install ext4 + trial USB ext4) desktop & hardware audit."""
from __future__ import annotations

import argparse
import configparser
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple


REQUIRED_PATHS = [
    "/etc/xdg/powerdevilrc",
    "/etc/systemd/logind.conf.d/60-caihong-power.conf",
    "/etc/xdg/kdeglobals",
    "/etc/xdg/kwinrc",
    "/etc/xdg/kscreenlockerrc",
    "/etc/environment.d/10-caihong-powerdevil.conf",
    "/etc/environment.d/60-fcitx5.conf",
    "/etc/systemd/zram-generator.conf.d/60-caihong-8gb.conf",
    "/etc/systemd/system/systemd-oomd.service.d/10-after-zram.conf",
    "/etc/systemd/journald.conf.d/99-caihong-size.conf",
    "/etc/modules-load.d/caihong.conf",
    "/etc/udev/rules.d/99-caihong-pogo-input.rules",
    "/etc/udev/rules.d/99-caihong-dma-heap.rules",
    "/etc/NetworkManager/conf.d/35-caihong-wifi-powersave.conf",
    "/usr/local/sbin/caihong-firstboot-setup.sh",
    "/usr/local/bin/caihong-scale",
    "/usr/share/caihong/r8-upstream-provenance.json",
]

FORBIDDEN_PATHS = [
    "/etc/xdg/powermanagementprofilesrc",
    "/usr/local/sbin/caihong-slot",
    "/usr/local/sbin/caihong-mark-boot-successful",
    "/etc/systemd/system/caihong-grow-rootfs.service",
    "/etc/systemd/system/caihong-mark-boot-successful.service",
    "/etc/systemd/system/caihong-zram.service",
    "/etc/modprobe.d/99-caihong-wifi.conf",
]


def _find_debugfs() -> str:
    for d in ("/usr/sbin", "/sbin", "/usr/bin", "/bin"):
        cand = Path(d) / "debugfs"
        if cand.is_file() and os.access(cand, os.X_OK):
            return str(cand)
    found = shutil.which("debugfs")
    if not found:
        raise RuntimeError("debugfs not found")
    return found


def _debugfs_stat(ext4_img: Path, img_path: str) -> Tuple[bool, str]:
    proc = subprocess.run(
        [_find_debugfs(), "-R", f"stat {img_path}", str(ext4_img)],
        capture_output=True,
        text=True,
        check=False,
    )
    out = proc.stdout + "\n" + proc.stderr
    exists = ("Inode:" in proc.stdout) and ("File not found" not in out)
    return exists, proc.stdout


def _debugfs_cat(ext4_img: Path, img_path: str) -> str:
    proc = subprocess.run(
        [_find_debugfs(), "-R", f"cat {img_path}", str(ext4_img)],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"debugfs cat {img_path} failed: {proc.stderr.strip()}")
    return proc.stdout


def audit_powerdevil_text(text: str) -> List[str]:
    errors: List[str] = []
    cp = configparser.ConfigParser(interpolation=None)
    cp.optionxform = str  # preserve case
    cp.read_string(text)
    expected = {
        ("AC", "SuspendAndShutdown"): {"PowerButtonAction": "64", "LidAction": "0", "AutoSuspendAction": "0"},
        ("AC", "Display"): {"LockBeforeTurnOffDisplay": "true", "TurnOffDisplayWhenIdle": "true", "TurnOffDisplayIdleTimeoutSec": "600"},
        ("Battery", "SuspendAndShutdown"): {"PowerButtonAction": "64", "LidAction": "0", "AutoSuspendAction": "0"},
        ("Battery", "Display"): {"LockBeforeTurnOffDisplay": "true", "TurnOffDisplayWhenIdle": "true", "TurnOffDisplayIdleTimeoutSec": "300"},
        ("LowBattery", "SuspendAndShutdown"): {"PowerButtonAction": "64", "LidAction": "0", "AutoSuspendAction": "0"},
        ("LowBattery", "Display"): {"LockBeforeTurnOffDisplay": "true", "TurnOffDisplayWhenIdle": "true", "TurnOffDisplayIdleTimeoutSec": "300"},
    }
    for (mode, grp), kvs in expected.items():
        sec = f"{mode}][{grp}"
        if not cp.has_section(sec):
            errors.append(f"powerdevilrc missing section [{sec}]")
            continue
        for k, v in kvs.items():
            actual = cp.get(sec, k, fallback=None)
            if actual != v:
                errors.append(f"powerdevilrc [{sec}] {k}={actual!r} != expected {v!r}")
    return errors


def audit_ext4_root(ext4_img: Path, label: str, zram_expected: bool = True) -> Dict[str, object]:
    missing: List[str] = []
    forbidden_present: List[str] = []
    content_errors: List[str] = []

    req_paths = list(REQUIRED_PATHS)
    if label in ("install_rootfs_ext4", "trial_usb_rootfs_ext4"):
        req_paths.extend(["/usr/bin/apt-get", "/usr/bin/apt-cache"])
    if not zram_expected:
        req_paths = [p for p in req_paths if "60-caihong-8gb.conf" not in p]

    for p in req_paths:
        ok, stat_out = _debugfs_stat(ext4_img, p)
        if not ok:
            missing.append(p)
        elif p in ("/usr/local/sbin/caihong-firstboot-setup.sh", "/usr/local/bin/caihong-scale"):
            if not re.search(r"Mode:\s+0?755\b", stat_out):
                content_errors.append(f"{p} is not executable (stat={stat_out.splitlines()[1] if len(stat_out.splitlines()) > 1 else ''})")

    banned = list(FORBIDDEN_PATHS)
    if not zram_expected:
        banned.append("/etc/systemd/zram-generator.conf.d/60-caihong-8gb.conf")
    for p in banned:
        ok, _ = _debugfs_stat(ext4_img, p)
        if ok:
            forbidden_present.append(p)

    if "/etc/xdg/powerdevilrc" not in missing:
        content_errors.extend(audit_powerdevil_text(_debugfs_cat(ext4_img, "/etc/xdg/powerdevilrc")))

    if "/etc/xdg/kdeglobals" not in missing:
        kg = _debugfs_cat(ext4_img, "/etc/xdg/kdeglobals")
        if "AccentColor=233,84,32" not in kg or "Theme=Yaru" not in kg or "FallbackTheme=breeze" not in kg:
            content_errors.append("kdeglobals missing Ubuntu orange #E95420 / Yaru / Breeze fallback")

    if "/etc/systemd/logind.conf.d/60-caihong-power.conf" not in missing:
        lc = _debugfs_cat(ext4_img, "/etc/systemd/logind.conf.d/60-caihong-power.conf")
        if "HandlePowerKey=ignore" not in lc or "HandlePowerKeyLongPress=poweroff" not in lc:
            content_errors.append("60-caihong-power.conf missing expected PowerKey delegation")

    if "/etc/environment.d/10-caihong-powerdevil.conf" not in missing:
        if "POWERDEVIL_NO_DDCUTIL=1" not in _debugfs_cat(ext4_img, "/etc/environment.d/10-caihong-powerdevil.conf"):
            content_errors.append("10-caihong-powerdevil.conf missing POWERDEVIL_NO_DDCUTIL=1")

    if "/etc/xdg/kwinrc" not in missing:
        if "org.fcitx.Fcitx5.desktop" not in _debugfs_cat(ext4_img, "/etc/xdg/kwinrc"):
            content_errors.append("kwinrc missing Wayland Fcitx5 InputMethod wiring")

    if "/usr/share/caihong/r8-upstream-provenance.json" not in missing:
        try:
            prov = json.loads(_debugfs_cat(ext4_img, "/usr/share/caihong/r8-upstream-provenance.json"))
            if prov.get("hardware_test") != "NOT_TESTED" or prov.get("device_write_authorized") is not False:
                content_errors.append("r8-upstream-provenance.json altered safety boundary fields")
        except Exception as exc:
            content_errors.append(f"r8-upstream-provenance.json invalid JSON: {exc}")

    passed = (not missing) and (not forbidden_present) and (not content_errors)
    return {
        "root_label": label,
        "ext4_path": str(ext4_img),
        "passed": passed,
        "missing_required_paths": missing,
        "forbidden_paths_present": forbidden_present,
        "content_errors": content_errors,
    }


def main(argv: Optional[List[str]] = None) -> int:
    import tempfile
    ap = argparse.ArgumentParser(description="R8 Enhanced independent dual-root desktop & hardware audit")
    ap.add_argument("--bundle-dir", type=Path, default=None)
    ap.add_argument("--install-ext4", type=Path, default=None)
    ap.add_argument("--trial-ext4", type=Path, default=None)
    ap.add_argument("--report-out", type=Path, required=True)
    ap.add_argument("--zram", choices=("true", "false"), default=None)
    args = ap.parse_args(argv)
    expected = args.zram != "false"
    if args.bundle_dir:
        meta = json.loads((args.bundle_dir / "manifest.json").read_text())
        expected = meta["zram_enabled"]
        if type(expected) is not bool or (args.zram is not None and (args.zram == "true") != expected):
            raise RuntimeError("zram state differs from requested build")
        if meta.get("r8_dual_audit") is not True:
            raise RuntimeError("Missing R8 audit contract")

    with tempfile.TemporaryDirectory(prefix="caihong-r8-dual-root-") as td:
        tmp = Path(td)
        inst_img = args.install_ext4
        trial_img = args.trial_ext4
        if args.bundle_dir:
            simg_zst = args.bundle_dir / "ubuntu-caihong-arm64.ext4.sparse.img.zst"
            if not simg_zst.is_file():
                raise FileNotFoundError(simg_zst)
            simg_raw = tmp / "install.simg"
            inst_img = tmp / "install.ext4"
            subprocess.run(["zstd", "-d", str(simg_zst), "-o", str(simg_raw)], check=True, capture_output=True)
            subprocess.run(["simg2img", str(simg_raw), str(inst_img)], check=True, capture_output=True)
            simg_raw.unlink(missing_ok=True)
            install_res = audit_ext4_root(inst_img, "install_rootfs_ext4", expected)
            inst_img.unlink()
            trial_zst = args.bundle_dir / "trial-usb/ubuntu-caihong-trial-usb-arm64.ext4.img.zst"
            trial_img = tmp / "trial.ext4"
            subprocess.run(["zstd", "-d", str(trial_zst), "-o", str(trial_img)], check=True, capture_output=True)

        if not inst_img or not trial_img:
            raise RuntimeError("Provide either --bundle-dir or both --install-ext4 and --trial-ext4")

        if not args.bundle_dir:
            install_res = audit_ext4_root(inst_img, "install_rootfs_ext4", expected)
        trial_res = audit_ext4_root(trial_img, "trial_usb_rootfs_ext4", expected)
    all_passed = bool(install_res["passed"] and trial_res["passed"])

    report = {
        "r8_dual_root_audit_passed": all_passed,
        "hardware_test": "NOT_TESTED",
        "arch_restore": "NOT_VERIFIED",
        "device_write_authorized": False,
        "zram_expected": expected,
        "install_root": install_res,
        "trial_usb_root": trial_res,
    }
    args.report_out.parent.mkdir(parents=True, exist_ok=True)
    args.report_out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({
        "r8_dual_root_audit_passed": all_passed,
        "install_root_passed": install_res["passed"],
        "trial_usb_root_passed": trial_res["passed"],
    }, indent=2))
    return 0 if all_passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
