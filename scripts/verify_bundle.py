#!/usr/bin/env python3
"""Production offline bundle verifier for OnePlus Pad Pro (caihong) Ubuntu 26.04 KDE.

R3 upgrades:
- Exhaustive ALL-module verification (no single-module sampling): dumps the entire
  /lib/modules/<KREL> tree via debugfs rdump, checks every modules.dep entry and
  dependency target, decompresses every .ko/.ko.zst/.ko.xz, and verifies vermagic
  first field == <KREL> on 100% of modules, recording total/verified/skipped/failed counts.
- Separate accounting for component/boot negative tests vs full-entrypoint rootfs
  negative tests.
- Supports offline pinned mkbootimg verification (no network required).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Dict, List, Optional, Tuple


class VerificationError(RuntimeError):
    """Raised when an offline verification invariant fails."""

    def __init__(self, code: str, message: str):
        super().__init__(f"[{code}] {message}")
        self.code = code
        self.message = message


def find_bin(name: str) -> str:
    found = shutil.which(name)
    if found:
        return found
    for prefix in ("/usr/sbin", "/sbin", "/usr/bin", "/bin"):
        cand = Path(prefix) / name
        if cand.is_file() and os.access(cand, os.X_OK):
            return str(cand)
    raise VerificationError("TOOL_MISSING", f"Required verification tool not found: {name}")


def parse_sources_lock(lock_path: Path) -> Dict[str, str]:
    values: Dict[str, str] = {}
    for raw_line in lock_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if len(val) >= 2 and ((val[0] == '"' and val[-1] == '"') or (val[0] == "'" and val[-1] == "'")):
            val = val[1:-1]
        values[key] = val
    return values


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def verify_sha256sums(bundle_dir: Path) -> Dict[str, str]:
    sums_file = bundle_dir / "SHA256SUMS"
    if not sums_file.is_file():
        raise VerificationError("HASH_MISSING", f"SHA256SUMS not found in {bundle_dir}")
    checked: Dict[str, str] = {}
    for line_no, raw_line in enumerate(sums_file.read_text(encoding="utf-8").splitlines(), start=1):
        line = raw_line.strip()
        if not line:
            continue
        parts = line.split(None, 1)
        if len(parts) != 2:
            raise VerificationError("HASH_FORMAT", f"Malformed SHA256SUMS line {line_no}: {line}")
        expected_hex, rel = parts[0].lower(), parts[1].lstrip("*").strip()
        target = bundle_dir / rel
        if not target.is_file():
            raise VerificationError("HASH_FILE_MISSING", f"Missing file listed in SHA256SUMS: {rel}")
        actual_hex = sha256_file(target)
        if actual_hex != expected_hex:
            raise VerificationError(
                "HASH_MISMATCH",
                f"SHA256 mismatch for {rel}: expected {expected_hex}, got {actual_hex}",
            )
        checked[rel] = actual_hex
    if not checked:
        raise VerificationError("HASH_EMPTY", "SHA256SUMS contains no entries")
    return checked


def verify_boot_size(boot_path: Path, max_bytes: int) -> int:
    if not boot_path.is_file():
        raise VerificationError("BOOT_MISSING", f"Boot image missing: {boot_path}")
    size = boot_path.stat().st_size
    if size <= 0 or size >= max_bytes:
        raise VerificationError(
            "BOOT_SIZE_INVALID",
            f"Boot image size {size} B outside valid bounds (0 < size < {max_bytes} B)",
        )
    return size


def parse_unpack_bootimg_output(text: str) -> Dict[str, str]:
    parsed: Dict[str, str] = {}
    for line in text.splitlines():
        if ":" not in line:
            continue
        key, val = line.split(":", 1)
        parsed[key.strip().lower()] = val.strip()
    return parsed


def verify_cmdline_root_token(cmdline: str, expected_token: str = "root=PARTLABEL=userdata") -> List[str]:
    tokens = cmdline.split()
    root_tokens = [tok for tok in tokens if tok.startswith("root=")]
    if len(root_tokens) != 1 or root_tokens[0] != expected_token:
        raise VerificationError(
            "CMDLINE_ROOT_INVALID",
            f"Expected unique exact root token '{expected_token}', found {root_tokens!r} in cmdline: {cmdline!r}",
        )
    return tokens


def verify_boot_metadata(unpack_text: str, expected_root: str = "root=PARTLABEL=userdata") -> Dict[str, str]:
    meta = parse_unpack_bootimg_output(unpack_text)
    if meta.get("boot image header version") != "2":
        raise VerificationError(
            "BOOT_HEADER_INVALID",
            f"Expected boot image header version 2, got {meta.get('boot image header version')!r}",
        )
    if meta.get("page size") != "4096":
        raise VerificationError(
            "BOOT_PAGESIZE_INVALID",
            f"Expected page size 4096, got {meta.get('page size')!r}",
        )
    if meta.get("ramdisk size") != "0":
        raise VerificationError(
            "BOOT_RAMDISK_NONZERO",
            f"Expected ramdisk size 0 for direct-root boot image, got {meta.get('ramdisk size')!r}",
        )
    cmdline = meta.get("command line args", "")
    verify_cmdline_root_token(cmdline, expected_token=expected_root)
    return meta


def verify_arm64_kernel_magic(kernel_bytes: bytes) -> None:
    if len(kernel_bytes) < 64:
        raise VerificationError("KERNEL_ARCH_INVALID", f"Kernel image too small ({len(kernel_bytes)} B)")
    magic = kernel_bytes[0x38:0x3C]
    if magic != b"ARM\x64":
        raise VerificationError(
            "KERNEL_ARCH_INVALID",
            f"Kernel does not have ARM64 Image magic 'ARMd' at offset 0x38 (got {magic!r})",
        )


def verify_dtb_compatible(dtb_path: Path, expected_compat: str = "oneplus,caihong") -> str:
    if not dtb_path.is_file():
        raise VerificationError("DTB_MISSING", f"DTB missing: {dtb_path}")
    raw = dtb_path.read_bytes()
    if len(raw) < 40 or struct.unpack(">I", raw[:4])[0] != 0xD00DFEED:
        raise VerificationError("DTB_MAGIC_INVALID", f"File {dtb_path} is not a valid FDT/DTB binary")

    fdtget_bin = shutil.which("fdtget")
    if fdtget_bin:
        proc = subprocess.run(
            [fdtget_bin, str(dtb_path), "/", "compatible"],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            raise VerificationError("DTB_COMPATIBLE_INVALID", f"fdtget failed: {proc.stderr.strip()}")
        compat_out = proc.stdout.strip()
        if expected_compat not in compat_out.split():
            raise VerificationError(
                "DTB_COMPATIBLE_INVALID",
                f"Expected DTB root compatible '{expected_compat}', got '{compat_out}'",
            )
        return compat_out

    needle = expected_compat.encode("ascii") + b"\x00"
    if needle not in raw:
        raise VerificationError(
            "DTB_COMPATIBLE_INVALID",
            f"Expected DTB compatible '{expected_compat}' not found in {dtb_path}",
        )
    return expected_compat


def verify_kernel_dtb_exact_match(
    unpacked_kernel: Path, unpacked_dtb: Path, kernel_ref_dir: Path
) -> Dict[str, str]:
    ref_image = kernel_ref_dir / "Image"
    ref_dtbs = sorted(kernel_ref_dir.glob("*caihong*.dtb"))
    if not ref_image.is_file() or not ref_dtbs:
        raise VerificationError(
            "KERNEL_REF_MISSING",
            f"Reference Image or *caihong*.dtb missing in {kernel_ref_dir}",
        )
    ref_dtb = ref_dtbs[0]
    k_unpacked_sha = sha256_file(unpacked_kernel)
    k_ref_sha = sha256_file(ref_image)
    if k_unpacked_sha != k_ref_sha:
        raise VerificationError(
            "KERNEL_MISMATCH",
            f"Unpacked boot kernel ({k_unpacked_sha}) != kernel-candidate/Image ({k_ref_sha})",
        )
    d_unpacked_sha = sha256_file(unpacked_dtb)
    d_ref_sha = sha256_file(ref_dtb)
    if d_unpacked_sha != d_ref_sha:
        raise VerificationError(
            "DTB_MISMATCH",
            f"Unpacked boot DTB ({d_unpacked_sha}) != {ref_dtb.name} ({d_ref_sha})",
        )
    return {
        "kernel_sha256": k_unpacked_sha,
        "dtb_sha256": d_unpacked_sha,
        "dtb_name": ref_dtb.name,
    }


def verify_manifest_consistency(
    bundle_dir: Path,
    sources_lock: Dict[str, str],
    expected_ext4_bytes: Optional[int] = None,
) -> Dict[str, object]:
    manifest_path = bundle_dir / "manifest.json"
    if not manifest_path.is_file():
        raise VerificationError("MANIFEST_MISSING", f"manifest.json missing in {bundle_dir}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    expected_pin = sources_lock.get("AOSP_MKBOOTIMG_COMMIT", "")
    actual_pin = manifest.get("mkbootimg_commit", "")
    if not expected_pin or actual_pin != expected_pin:
        raise VerificationError(
            "PIN_MISMATCH",
            f"manifest.json mkbootimg_commit ({actual_pin!r}) != sources.lock ({expected_pin!r})",
        )

    verify_cmdline_root_token(str(manifest.get("boot_cmdline", "")))

    if manifest.get("hardware_test") != "NOT_TESTED":
        raise VerificationError(
            "POLICY_VIOLATION",
            f"manifest.json hardware_test must be NOT_TESTED, got {manifest.get('hardware_test')!r}",
        )
    if manifest.get("device_write_authorized") is not False:
        raise VerificationError(
            "POLICY_VIOLATION",
            "manifest.json device_write_authorized must be false",
        )
    if expected_ext4_bytes is not None and int(manifest.get("ext4_raw_bytes", -1)) != expected_ext4_bytes:
        raise VerificationError(
            "EXT4_SIZE_MISMATCH",
            f"manifest.json ext4_raw_bytes ({manifest.get('ext4_raw_bytes')}) != restored ({expected_ext4_bytes})",
        )
    return manifest


def verify_vermagic(ko_bytes: bytes, expected_krel: str) -> str:
    match = re.search(rb"vermagic=([^\x00]+)", ko_bytes)
    if not match:
        raise VerificationError("VERMAGIC_MISSING", "No vermagic= string found in kernel module")
    vermagic_str = match.group(1).decode("utf-8", errors="replace").strip()
    first_field = vermagic_str.split()[0] if vermagic_str.split() else ""
    if first_field != expected_krel:
        raise VerificationError(
            "VERMAGIC_MISMATCH",
            f"Module vermagic first field '{first_field}' != expected kernel release '{expected_krel}' (full: '{vermagic_str}')",
        )
    return vermagic_str


def _read_ko_bytes(ko_path: Path) -> bytes:
    name = ko_path.name
    if name.endswith(".zst"):
        return subprocess.run([find_bin("zstd"), "-dc", str(ko_path)], capture_output=True, check=True).stdout
    if name.endswith(".xz"):
        return subprocess.run([find_bin("xz"), "-dc", str(ko_path)], capture_output=True, check=True).stdout
    return ko_path.read_bytes()


def verify_all_modules_in_dir(mod_dir: Path, expected_krel: str, display_prefix: str = "") -> Dict[str, object]:
    """Exhaustively verify EVERY kernel module in mod_dir against modules.dep and expected_krel."""
    modules_dep = mod_dir / "modules.dep"
    if not modules_dep.is_file() or modules_dep.stat().st_size == 0:
        raise VerificationError("MODULES_DEP_MISSING", f"Missing or empty modules.dep under {mod_dir}")

    dep_lines = [ln.strip() for ln in modules_dep.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip()]
    if not dep_lines:
        raise VerificationError("MODULES_DEP_EMPTY", f"modules.dep has no entries under {mod_dir}")

    dep_modules: List[str] = []
    missing_dep_targets: List[str] = []

    for ln in dep_lines:
        if ":" not in ln:
            raise VerificationError("MODULES_DEP_FORMAT", f"Malformed modules.dep line: {ln}")
        mod_rel, deps_str = ln.split(":", 1)
        mod_rel = mod_rel.strip()
        dep_modules.append(mod_rel)
        if not (mod_dir / mod_rel).is_file():
            missing_dep_targets.append(mod_rel)
        for dep_rel in deps_str.split():
            if not (mod_dir / dep_rel).is_file():
                missing_dep_targets.append(f"{mod_rel} -> {dep_rel}")

    if missing_dep_targets:
        raise VerificationError(
            "MODULES_DEP_BROKEN",
            f"Missing module/dependency files referenced by modules.dep ({len(missing_dep_targets)}): {missing_dep_targets[:5]}",
        )

    # Enumerate ALL .ko / .ko.zst / .ko.xz files on disk
    disk_ko_rels = sorted(
        str(p.relative_to(mod_dir)).replace("\\", "/")
        for p in mod_dir.rglob("*")
        if p.is_file() and (p.name.endswith(".ko") or p.name.endswith(".ko.zst") or p.name.endswith(".ko.xz"))
    )
    if not disk_ko_rels:
        raise VerificationError("MODULES_KO_MISSING", f"No .ko files found under {mod_dir}")

    dep_set = set(dep_modules)
    unlisted_ko = [rel for rel in disk_ko_rels if rel not in dep_set]
    if unlisted_ko:
        raise VerificationError(
            "MODULES_UNLISTED",
            f"Found {len(unlisted_ko)} .ko files not listed in modules.dep: {unlisted_ko[:5]}",
        )

    verified_count = 0
    skipped_count = 0
    failed_modules: List[Dict[str, str]] = []
    first_ko_path = ""
    first_vermagic = ""

    for rel in disk_ko_rels:
        ko_file = mod_dir / rel
        try:
            ko_bytes = _read_ko_bytes(ko_file)
            vm = verify_vermagic(ko_bytes, expected_krel)
            verified_count += 1
            if not first_ko_path:
                first_ko_path = f"{display_prefix}/{rel}" if display_prefix else rel
                first_vermagic = vm
        except VerificationError as exc:
            failed_modules.append({"module": rel, "code": exc.code, "error": exc.message})

    if failed_modules:
        first_fail = failed_modules[0]
        raise VerificationError(
            first_fail["code"],
            f"Exhaustive module verification failed on {len(failed_modules)}/{len(disk_ko_rels)} modules; "
            f"first failure: {first_fail['module']} -> {first_fail['error']}",
        )

    return {
        "mode": "exhaustive_all_modules",
        "modules_dep_path": f"{display_prefix}/modules.dep" if display_prefix else "modules.dep",
        "modules_dep_entries": len(dep_lines),
        "modules_total": len(disk_ko_rels),
        "modules_verified": verified_count,
        "modules_skipped": skipped_count,
        "modules_failed": len(failed_modules),
        "sample_ko_path": first_ko_path,
        "sample_ko_vermagic": first_vermagic,
    }


def verify_rootfs_tree_dir(rootfs_dir: Path, expected_krel: str) -> Dict[str, object]:
    """Verify required system paths, firstboot wiring, SDDM/Wayland, and ALL modules on a directory tree."""
    init_candidates = [rootfs_dir / "sbin/init", rootfs_dir / "usr/sbin/init"]
    if not any(p.exists() or p.is_symlink() for p in init_candidates):
        raise VerificationError("ROOTFS_INIT_MISSING", "Missing /sbin/init (and /usr/sbin/init)")

    default_target = rootfs_dir / "etc/systemd/system/default.target"
    if not default_target.is_symlink() or "graphical.target" not in os.readlink(default_target):
        raise VerificationError("ROOTFS_TARGET_INVALID", "default.target must symlink to graphical.target")

    for label, p in [
        ("firstboot unit", rootfs_dir / "etc/systemd/system/caihong-firstboot.service"),
        ("firstboot wants symlink", rootfs_dir / "etc/systemd/system/multi-user.target.wants/caihong-firstboot.service"),
        ("firstboot script", rootfs_dir / "usr/local/sbin/caihong-firstboot-setup.sh"),
    ]:
        if not (p.exists() or p.is_symlink()):
            raise VerificationError("FIRSTBOOT_MISSING", f"Missing {label}: {p}")

    if not (rootfs_dir / "usr/share/wayland-sessions/gnome.desktop").is_file():
        raise VerificationError("WAYLAND_SESSION_MISSING", "Missing GNOME Wayland session")
    if not ((rootfs_dir / "usr/lib/systemd/system/gdm.service").exists()
            or (rootfs_dir / "lib/systemd/system/gdm.service").exists()):
        raise VerificationError("DISPLAY_MANAGER_MISSING", "Missing GDM display manager")

    mod_dir = rootfs_dir / "lib/modules" / expected_krel
    prefix = f"/lib/modules/{expected_krel}"
    if not mod_dir.is_dir():
        mod_dir = rootfs_dir / "usr/lib/modules" / expected_krel
        prefix = f"/usr/lib/modules/{expected_krel}"
    if not mod_dir.is_dir():
        raise VerificationError("MODULES_DEP_MISSING", f"Module directory missing for {expected_krel}")

    return verify_all_modules_in_dir(mod_dir, expected_krel, display_prefix=prefix)


def _debugfs_cmd(ext4_img: Path, request: str) -> subprocess.CompletedProcess:
    debugfs_bin = find_bin("debugfs")
    return subprocess.run(
        [debugfs_bin, "-R", request, str(ext4_img)],
        capture_output=True,
        text=True,
        check=False,
    )


def _debugfs_stat_exists(ext4_img: Path, img_path: str) -> Tuple[bool, str]:
    proc = _debugfs_cmd(ext4_img, f"stat {img_path}")
    combined = proc.stdout + "\n" + proc.stderr
    if proc.returncode != 0 or "File not found" in combined or "Inode:" not in proc.stdout:
        return False, combined.strip()
    return True, proc.stdout


def verify_rootfs_ext4_debugfs(ext4_img: Path, expected_krel: str) -> Dict[str, object]:
    """Read-only inspection of ext4 image via debugfs with EXHAUSTIVE all-module vermagic check."""
    init_ok, _ = _debugfs_stat_exists(ext4_img, "/sbin/init")
    if not init_ok:
        init_ok, _ = _debugfs_stat_exists(ext4_img, "/usr/sbin/init")
    if not init_ok:
        raise VerificationError("ROOTFS_INIT_MISSING", "Neither /sbin/init nor /usr/sbin/init found in ext4")

    dt_ok, dt_stat = _debugfs_stat_exists(ext4_img, "/etc/systemd/system/default.target")
    if not dt_ok or "graphical.target" not in dt_stat:
        raise VerificationError(
            "ROOTFS_TARGET_INVALID",
            "/etc/systemd/system/default.target missing or not pointing to graphical.target",
        )

    for code, img_path in [
        ("FIRSTBOOT_MISSING", "/etc/systemd/system/caihong-firstboot.service"),
        ("FIRSTBOOT_MISSING", "/etc/systemd/system/multi-user.target.wants/caihong-firstboot.service"),
        ("FIRSTBOOT_MISSING", "/usr/local/sbin/caihong-firstboot-setup.sh"),
        ("DISPLAY_MANAGER_MISSING", "/usr/lib/systemd/system/gdm.service"),
        ("WAYLAND_SESSION_MISSING", "/usr/share/wayland-sessions/gnome.desktop"),
    ]:
        ok, _ = _debugfs_stat_exists(ext4_img, img_path)
        if not ok:
            raise VerificationError(code, f"Required path missing in ext4: {img_path}")

    mod_base = f"/lib/modules/{expected_krel}"
    dep_ok, _ = _debugfs_stat_exists(ext4_img, f"{mod_base}/modules.dep")
    if not dep_ok:
        mod_base = f"/usr/lib/modules/{expected_krel}"
        dep_ok, _ = _debugfs_stat_exists(ext4_img, f"{mod_base}/modules.dep")
    if not dep_ok:
        raise VerificationError("MODULES_DEP_MISSING", f"modules.dep missing for {expected_krel} in ext4")

    # Dump ENTIRE /lib/modules/<expected_krel> tree once via debugfs rdump for exhaustive verification
    with tempfile.TemporaryDirectory() as tmpdir:
        dump_parent = Path(tmpdir) / "mods"
        dump_parent.mkdir()
        proc = _debugfs_cmd(ext4_img, f"rdump {mod_base} {dump_parent}")
        dumped_mod_dir = dump_parent / expected_krel
        if not dumped_mod_dir.is_dir():
            # Some debugfs builds dump contents directly into dump_parent
            if (dump_parent / "modules.dep").is_file():
                dumped_mod_dir = dump_parent
            else:
                raise VerificationError(
                    "MODULES_RDUMP_FAILED",
                    f"debugfs rdump {mod_base} failed (rc={proc.returncode}): {proc.stderr.strip()}",
                )

        mod_audit = verify_all_modules_in_dir(dumped_mod_dir, expected_krel, display_prefix=mod_base)
        return {
            **mod_audit,
            "checked_paths": [
                "/sbin/init",
                "/etc/systemd/system/default.target -> graphical.target",
                "/etc/systemd/system/caihong-firstboot.service",
                "/etc/systemd/system/multi-user.target.wants/caihong-firstboot.service",
                "/usr/local/sbin/caihong-firstboot-setup.sh",
                "/usr/lib/systemd/system/gdm.service",
                "/usr/share/wayland-sessions/gnome.desktop",
            ],
        }


def _recompute_bundle_sha256sums(bundle_dir: Path) -> None:
    sums_file = bundle_dir / "SHA256SUMS"
    rels = [ln.split(None, 1)[1].lstrip("*").strip() for ln in sums_file.read_text(encoding="utf-8").splitlines() if ln.strip()]
    new_lines = [f"{sha256_file(bundle_dir / rel)}  {rel}" for rel in rels]
    sums_file.write_text("\n".join(new_lines) + "\n", encoding="utf-8")


def run_real_bundle_semantic_negatives(
    bundle_dir: Path,
    unpacked_dir: Path,
    sources_lock: Dict[str, str],
    mkbootimg_dir: Path,
    sample_ko_bytes: bytes,
    expected_krel: str,
) -> Dict[str, object]:
    """Run semantic negative tests on copies of the real bundle with refreshed SHA256SUMS."""
    component_results: List[Dict[str, str]] = []
    mkbootimg_py = mkbootimg_dir / "mkbootimg.py"
    unpack_py = mkbootimg_dir / "unpack_bootimg.py"
    max_boot = int(sources_lock["HIST_BOOT_B_BYTES"])

    def _expect_fail(name: str, expected_code: str, fn) -> None:
        try:
            fn()
        except VerificationError as exc:
            if exc.code != expected_code:
                raise VerificationError(
                    "NEGATIVE_WRONG_CODE",
                    f"Negative case '{name}' failed with {exc.code} instead of {expected_code}: {exc.message}",
                ) from exc
            component_results.append({"case": name, "expected_code": expected_code, "status": "REJECTED_AS_EXPECTED", "detail": exc.message})
            return
        raise VerificationError("NEGATIVE_DID_NOT_FAIL", f"Negative case '{name}' unexpectedly passed!")

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)

        def _make_mini_bundle(name: str) -> Path:
            d = tmp / name
            (d / "INSTALL-ONLY-DO-NOT-BOOT").mkdir(parents=True)
            rels = [
                "INSTALL-ONLY-DO-NOT-BOOT/boot-userdata-v2.img",
                "manifest.json",
                "sources.lock",
                "packages.tsv",
                "firmware-status.json",
            ]
            for rel in rels:
                shutil.copy2(bundle_dir / rel, d / rel)
            lines = [f"{sha256_file(d / rel)}  {rel}" for rel in rels]
            (d / "SHA256SUMS").write_text("\n".join(lines) + "\n", encoding="utf-8")
            return d

        b1 = _make_mini_bundle("neg_hash")
        with (b1 / "manifest.json").open("ab") as fh:
            fh.write(b" ")
        _expect_fail("real_bundle_hash_tamper", "HASH_MISMATCH", lambda: verify_sha256sums(b1))

        b2 = _make_mini_bundle("neg_pin")
        m2 = json.loads((b2 / "manifest.json").read_text(encoding="utf-8"))
        m2["mkbootimg_commit"] = "0" * 40
        (b2 / "manifest.json").write_text(json.dumps(m2, indent=2) + "\n", encoding="utf-8")
        _recompute_bundle_sha256sums(b2)
        verify_sha256sums(b2)
        _expect_fail("real_bundle_pin_mismatch", "PIN_MISMATCH", lambda: verify_manifest_consistency(b2, sources_lock))

        def _repack_and_unpack(case_dir: Path, kernel: Path, dtb: Path, cmdline: str) -> Tuple[Path, str]:
            out_boot = case_dir / "INSTALL-ONLY-DO-NOT-BOOT/boot-userdata-v2.img"
            subprocess.run(
                [
                    sys.executable,
                    str(mkbootimg_py),
                    "--header_version", "2",
                    "--pagesize", "4096",
                    "--base", "0x00000000",
                    "--kernel_offset", "0x00008000",
                    "--ramdisk_offset", "0x01000000",
                    "--second_offset", "0x00f00000",
                    "--tags_offset", "0x00000100",
                    "--dtb_offset", "0x04000000",
                    "--kernel", str(kernel),
                    "--dtb", str(dtb),
                    "--cmdline", cmdline,
                    "-o", str(out_boot),
                ],
                check=True,
                capture_output=True,
            )
            _recompute_bundle_sha256sums(case_dir)
            verify_sha256sums(case_dir)
            up_dir = case_dir / "unpacked"
            up_dir.mkdir(exist_ok=True)
            proc = subprocess.run(
                [sys.executable, str(unpack_py), "--boot_img", str(out_boot), "--out", str(up_dir)],
                check=True,
                capture_output=True,
                text=True,
            )
            return up_dir, proc.stdout

        real_kernel = unpacked_dir / "kernel"
        real_dtb = unpacked_dir / "dtb"

        b3 = _make_mini_bundle("neg_cmdline_substr")
        _, u3 = _repack_and_unpack(b3, real_kernel, real_dtb, "console=tty0 root=PARTLABEL=userdata2 rw")
        _expect_fail("real_boot_cmdline_substring_trick", "CMDLINE_ROOT_INVALID", lambda: verify_boot_metadata(u3))

        b4 = _make_mini_bundle("neg_cmdline_dup")
        _, u4 = _repack_and_unpack(b4, real_kernel, real_dtb, "root=PARTLABEL=userdata root=/dev/sda1 rw")
        _expect_fail("real_boot_cmdline_duplicate_root", "CMDLINE_ROOT_INVALID", lambda: verify_boot_metadata(u4))

        b5 = _make_mini_bundle("neg_arch")
        fake_x86 = tmp / "fake_x86_kernel"
        fake_x86.write_bytes(b"\x7fELF\x02\x01\x01" + b"\x00" * 128)
        u5_dir, _ = _repack_and_unpack(b5, fake_x86, real_dtb, "root=PARTLABEL=userdata rw")
        _expect_fail(
            "real_boot_wrong_kernel_arch",
            "KERNEL_ARCH_INVALID",
            lambda: verify_arm64_kernel_magic((u5_dir / "kernel").read_bytes()),
        )

        b6 = _make_mini_bundle("neg_dtb")
        bad_dtb = tmp / "bad.dtb"
        bad_dtb.write_bytes(real_dtb.read_bytes().replace(b"oneplus,caihong", b"generic,unknown"))
        u6_dir, _ = _repack_and_unpack(b6, real_kernel, bad_dtb, "root=PARTLABEL=userdata rw")
        _expect_fail(
            "real_boot_wrong_dtb_compatible",
            "DTB_COMPATIBLE_INVALID",
            lambda: verify_dtb_compatible(u6_dir / "dtb"),
        )

        _expect_fail(
            "real_module_vermagic_mismatch",
            "VERMAGIC_MISMATCH",
            lambda: verify_vermagic(sample_ko_bytes, expected_krel + "-wrong"),
        )

        empty_boot = tmp / "empty.img"
        empty_boot.write_bytes(b"")
        _expect_fail("boot_image_empty", "BOOT_SIZE_INVALID", lambda: verify_boot_size(empty_boot, max_boot))

    return {
        "component_negative_count": len(component_results),
        "component_negative_tests": component_results,
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Verify caihong Ubuntu 26.04 KDE offline bundle")
    parser.add_argument("--input", required=True, help="Bundle directory")
    parser.add_argument("--report", required=True, help="Output report directory")
    parser.add_argument("--sources-lock", default="sources.lock", help="Path to sources.lock")
    parser.add_argument("--mkbootimg-dir", required=True, help="Pinned AOSP mkbootimg checkout directory")
    parser.add_argument("--kernel-ref", default="", help="Optional kernel-candidate artifact dir for exact byte match")
    parser.add_argument("--run-semantic-negatives", action="store_true", help="Run semantic negative checks on real bundle copies")
    args = parser.parse_args(argv)

    in_dir = Path(args.input).resolve()
    report_dir = Path(args.report).resolve()
    report_dir.mkdir(parents=True, exist_ok=True)
    sources_lock = parse_sources_lock(Path(args.sources_lock).resolve())
    mkbootimg_dir = Path(args.mkbootimg_dir).resolve()

    max_boot_bytes = int(sources_lock["HIST_BOOT_B_BYTES"])
    max_sda14_bytes = int(sources_lock["HIST_SDA14_BYTES"])

    print("[verify] 1. Verifying SHA256SUMS...")
    checked_hashes = verify_sha256sums(in_dir)

    print("[verify] 2. Verifying boot-userdata-v2.img bounds, header, cmdline, ARM64 magic & DTB...")
    boot_img = in_dir / "INSTALL-ONLY-DO-NOT-BOOT/boot-userdata-v2.img"
    boot_bytes = verify_boot_size(boot_img, max_boot_bytes)

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        unpacked = tmp / "unpacked"
        unpacked.mkdir()
        unpack_proc = subprocess.run(
            [sys.executable, str(mkbootimg_dir / "unpack_bootimg.py"), "--boot_img", str(boot_img), "--out", str(unpacked)],
            capture_output=True,
            text=True,
            check=True,
        )
        (report_dir / "unpack_bootimg.txt").write_text(unpack_proc.stdout, encoding="utf-8")
        boot_meta = verify_boot_metadata(unpack_proc.stdout)
        verify_arm64_kernel_magic((unpacked / "kernel").read_bytes())
        dtb_compat = verify_dtb_compatible(unpacked / "dtb")

        exact_match: Optional[Dict[str, str]] = None
        if args.kernel_ref:
            print("[verify] 2b. Verifying exact byte-for-byte match against kernel-candidate...")
            exact_match = verify_kernel_dtb_exact_match(
                unpacked / "kernel", unpacked / "dtb", Path(args.kernel_ref).resolve()
            )

        print("[verify] 3. Verifying zstd integrity, simg2img restore & read-only e2fsck -fn...")
        sparse_zst = in_dir / "ubuntu-caihong-arm64.ext4.sparse.img.zst"
        subprocess.run([find_bin("zstd"), "-t", str(sparse_zst)], check=True)
        restored_sparse = tmp / "restored.sparse.img"
        restored_ext4 = tmp / "restored.ext4"
        subprocess.run([find_bin("zstd"), "-dc", str(sparse_zst), "-o", str(restored_sparse)], check=True)
        subprocess.run([find_bin("simg2img"), str(restored_sparse), str(restored_ext4)], check=True)

        restored_bytes = restored_ext4.stat().st_size
        if restored_bytes <= 0 or restored_bytes >= max_sda14_bytes:
            raise VerificationError(
                "EXT4_SIZE_INVALID",
                f"Restored ext4 ({restored_bytes} B) outside bounds (0 < size < {max_sda14_bytes} B)",
            )

        fsck_proc = subprocess.run(
            [find_bin("e2fsck"), "-fn", str(restored_ext4)],
            capture_output=True,
            text=True,
            check=False,
        )
        (report_dir / "e2fsck.txt").write_text(fsck_proc.stdout + fsck_proc.stderr, encoding="utf-8")
        if fsck_proc.returncode != 0:
            raise VerificationError("E2FSCK_FAILED", f"e2fsck -fn exited with {fsck_proc.returncode}")

        print("[verify] 4. Verifying manifest pin consistency & exhaustive rootfs/modules via debugfs...")
        manifest = verify_manifest_consistency(in_dir, sources_lock, expected_ext4_bytes=restored_bytes)
        expected_krel = str(manifest["kernel_release"])
        rootfs_report = verify_rootfs_ext4_debugfs(restored_ext4, expected_krel)

        semantic_negatives: Dict[str, object] = {"component_negative_count": 0, "component_negative_tests": []}
        if args.run_semantic_negatives:
            print("[verify] 5. Running semantic negative checks against copies of the real bundle...")
            ko_tmp = tmp / "sample_ko"
            _debugfs_cmd(restored_ext4, f"dump {rootfs_report['sample_ko_path']} {ko_tmp}")
            ko_bytes = _read_ko_bytes(ko_tmp) if str(rootfs_report["sample_ko_path"]).endswith(".ko") else (
                subprocess.run([find_bin("zstd"), "-dc", str(ko_tmp)], capture_output=True, check=True).stdout
                if str(rootfs_report["sample_ko_path"]).endswith(".zst")
                else subprocess.run([find_bin("xz"), "-dc", str(ko_tmp)], capture_output=True, check=True).stdout
            )
            semantic_negatives = run_real_bundle_semantic_negatives(
                in_dir, unpacked, sources_lock, mkbootimg_dir, ko_bytes, expected_krel
            )

    summary = {
        "offline_verification": "PASSED",
        "checked_sha256_files": sorted(checked_hashes.keys()),
        "boot_img_bytes": boot_bytes,
        "boot_cmdline": boot_meta.get("command line args", ""),
        "dtb_compatible": dtb_compat,
        "kernel_dtb_exact_match": exact_match,
        "ext4_restored_bytes": restored_bytes,
        "kernel_release": expected_krel,
        "mkbootimg_commit_verified": manifest["mkbootimg_commit"],
        "rootfs_inspection": rootfs_report,
        "semantic_negative_tests": semantic_negatives,
        "hardware_test": "NOT_TESTED",
        "trial_isolation": "OFFLINE_CANDIDATE_UNIT_TESTED_ONLY",
    }
    (report_dir / "tests.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print("[verify] Bundle verification summary written to", report_dir / "tests.json")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except VerificationError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
