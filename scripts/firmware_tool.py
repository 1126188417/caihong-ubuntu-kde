#!/usr/bin/env python3
"""Safe local firmware checker, importer, and offline dual-root bundle repacker for caihong.

R3-R6 hardening:
- Strict mode distinguishes file presence from verified trusted origin:
  `PRESENT_UNVERIFIED_ORIGIN` is REJECTED in `--strict` mode (`strict_ready=False`, exit 2).
- Trusted provenance hashes (`--hashes`) are applied uniformly across `--check`,
  `--import`, and `--repack-bundle`. Freshly computed hashes of existing files are
  NEVER treated as origin proof.
- `dev_incomplete` is bound to `not strict_ready` (never just `missing_required_count == 0`).
- Offline `--repack-bundle` works in a standalone bundle directory with no repo checkout
  and no internet access:
  - verifies required tools up front,
  - verifies original bundle BEFORE repacking (both `verify_bundle.py` and `verify_trial_candidate.py` when `trial-usb/` is present),
  - performs equal-strength value-level `compare_ext4_metadata` (uid/gid/mode/special bits/symlink/xattrs/hardlinks) on BOTH install and trial ext4 images,
  - dynamically sizes ext4 images and checks free blocks & free inodes headroom via `dumpe2fs -h`,
  - synchronizes both `manifest.json` and `trial-initramfs-manifest.json`,
  - preserves `dtb-firmware-audit.json` and `kernel-candidate.config` in `SHA256SUMS`,
  - optionally stages locally verified `adsp.mbn` + `adsp_dtb.mbn` into trial initramfs (`--inject-early-adsp-fw`),
  - re-verifies BOTH install and trial artifacts AFTER repacking (never silently skips).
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


REQUIRED_REPACK_TOOLS = ("zstd", "simg2img", "img2simg", "mke2fs", "debugfs", "e2fsck")
EARLY_ADSP_FW_RELS = (
    "qcom/sm8650/Oneplus/caihong/adsp.mbn",
    "qcom/sm8650/Oneplus/caihong/adsp_dtb.mbn",
)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def ensure_safe_target_root(target: Path) -> Path:
    resolved = target.resolve()
    if str(resolved) in ("/", "/usr", "/lib", "/etc", "/dev", "/proc", "/sys"):
        raise ValueError(f"Refusing to operate on live system directory: {resolved}")
    if target.exists():
        mode = target.stat().st_mode
        if stat.S_ISBLK(mode) or stat.S_ISCHR(mode):
            raise ValueError(f"Refusing to operate on device node: {target}")
    return resolved


def safe_rel_path(rel: str) -> Path:
    if not rel or rel.startswith("/") or rel.startswith("\\"):
        raise ValueError(f"Absolute path forbidden in firmware manifest: {rel!r}")
    p = Path(rel)
    if ".." in p.parts:
        raise ValueError(f"Path traversal forbidden in firmware manifest: {rel!r}")
    return p


def resolve_target_fw_root(target_resolved: Path) -> Path:
    """Resolve /lib/firmware inside target_rootfs while honoring merged-usr symlinks safely."""
    lib_dir = target_resolved / "lib"
    if lib_dir.is_symlink():
        link_target = os.readlink(lib_dir)
        if link_target.startswith("/"):
            candidate = (target_resolved / link_target.lstrip("/")).resolve()
        else:
            candidate = (lib_dir.parent / link_target).resolve()
        try:
            candidate.relative_to(target_resolved)
        except ValueError as exc:
            raise ValueError(f"Target /lib symlink escapes target rootfs: {link_target}") from exc
        fw_root = candidate / "firmware"
    else:
        fw_root = target_resolved / "lib" / "firmware"
    return fw_root


def safe_source_file(source_dir: Path, rel: Path) -> Optional[Path]:
    source_resolved = source_dir.resolve()
    cand = source_dir / rel
    if not cand.exists() and not cand.is_symlink():
        return None
    if cand.is_symlink():
        resolved = cand.resolve()
        try:
            resolved.relative_to(source_resolved)
        except ValueError as exc:
            raise ValueError(f"Escaping symlink in firmware source: {cand} -> {resolved}") from exc
        cand = resolved
    if not cand.is_file():
        raise ValueError(f"Firmware source entry is not a regular file: {cand}")
    if cand.stat().st_size == 0:
        raise ValueError(f"Empty firmware file rejected: {cand}")
    return cand


def load_trusted_hashes(hashes_path: Optional[Path]) -> Dict[str, str]:
    if hashes_path is None:
        return {}
    if not hashes_path.is_file():
        raise FileNotFoundError(f"Trusted hashes file not found: {hashes_path}")
    raw = json.loads(hashes_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("Trusted hashes file must be a JSON object mapping {rel_path: sha256_hex}")
    out: Dict[str, str] = {}
    for k, v in raw.items():
        if not isinstance(k, str) or not isinstance(v, str) or len(v.strip()) != 64:
            raise ValueError(f"Invalid trusted hash entry for {k!r}: must be 64-char hex sha256")
        out[k] = v.strip().lower()
    return out


def resolve_manifest_path(explicit: Optional[Path], bundle_dir: Optional[Path] = None) -> Path:
    candidates: List[Path] = []
    if explicit is not None:
        candidates.append(explicit)
    if bundle_dir is not None:
        candidates.append(bundle_dir / "firmware-manifest.json")
    script_dir = Path(__file__).resolve().parent
    candidates.extend([
        script_dir / "firmware-manifest.json",
        script_dir.parent / "overlay/usr/share/caihong/firmware-manifest.json",
        Path("overlay/usr/share/caihong/firmware-manifest.json"),
    ])
    for c in candidates:
        if c.is_file():
            return c
    raise FileNotFoundError(
        f"firmware-manifest.json not found in any expected location: {[str(c) for c in candidates]}"
    )


def check_firmware(
    target_rootfs: Path,
    manifest_path: Path,
    strict: bool = False,
    expected_hashes: Optional[Dict[str, str]] = None,
) -> Tuple[Dict[str, object], int]:
    target_resolved = ensure_safe_target_root(target_rootfs)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    fw_root = resolve_target_fw_root(target_resolved)
    trusted = expected_hashes or {}

    items_out = []
    missing_required = 0
    verified_required = 0
    unverified_required = 0

    for item in manifest["items"]:
        rel = safe_rel_path(item["path"])
        dest = fw_root / rel
        present = False
        verified = False
        digest = None
        status = item.get("default_missing_status", "MISSING")
        is_req = bool(item.get("hardware_required", True))

        if dest.is_symlink():
            resolved = dest.resolve()
            try:
                resolved.relative_to(target_resolved)
            except ValueError:
                status = "ESCAPE_SYMLINK_ERROR"
                if is_req:
                    missing_required += 1
                items_out.append({
                    **item,
                    "present": False,
                    "verified": False,
                    "sha256": None,
                    "status": status,
                })
                continue

        if dest.exists() and dest.is_file() and dest.stat().st_size > 0:
            present = True
            digest = sha256_file(dest)
            expected = trusted.get(item["path"]) or item.get("expected_sha256")
            if expected:
                if digest == expected.lower():
                    verified = True
                    status = "VERIFIED"
                    if is_req:
                        verified_required += 1
                else:
                    verified = False
                    status = "HASH_MISMATCH"
            else:
                verified = False
                status = "PRESENT_UNVERIFIED_ORIGIN"
                if is_req:
                    unverified_required += 1
        else:
            if dest.exists() and dest.stat().st_size == 0:
                status = "EMPTY_FILE_ERROR"
            if is_req:
                missing_required += 1

        items_out.append({
            **item,
            "present": present,
            "verified": verified,
            "sha256": digest,
            "status": status,
        })

    strict_failures = [
        it for it in items_out
        if it.get("hardware_required", True) and it["status"] != "VERIFIED"
    ]
    strict_ready = len(strict_failures) == 0
    summary = {
        "target": manifest.get("target", "oneplus,caihong"),
        "missing_count": sum(1 for r in items_out if not r["present"]),
        "missing_required_count": missing_required,
        "verified_required_count": verified_required,
        "unverified_required_count": unverified_required,
        "strict_ready": strict_ready,
        "dev_incomplete": not strict_ready,
        "strict_failure_ids": [it["id"] for it in strict_failures],
        "items": items_out,
    }
    return summary, (0 if (not strict or strict_ready) else 2)


def import_firmware(
    source_dir: Path,
    target_rootfs: Path,
    manifest_path: Path,
    expected_hashes: Optional[Dict[str, str]] = None,
) -> Dict[str, object]:
    target_resolved = ensure_safe_target_root(target_rootfs)
    if not source_dir.is_dir():
        raise ValueError(f"Source directory does not exist: {source_dir}")
    fw_root = resolve_target_fw_root(target_resolved)
    fw_root.mkdir(parents=True, exist_ok=True)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    trusted = expected_hashes or {}

    imported = []
    skipped_same = []
    missing = []
    for item in manifest["items"]:
        rel = safe_rel_path(item["path"])
        src = safe_source_file(source_dir, rel)
        if src is None:
            missing.append(item["path"])
            continue
        src_hash = sha256_file(src)
        expected = trusted.get(item["path"]) or item.get("expected_sha256")
        if expected and src_hash != expected.lower():
            raise ValueError(
                f"SHA256 mismatch for {item['path']}: got {src_hash}, expected {expected.lower()}"
            )
        dest = fw_root / rel
        if dest.is_symlink():
            raise ValueError(f"Refusing to overwrite symlink in target: {dest}")
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.parent.resolve().relative_to(target_resolved)
        if dest.exists():
            dest_hash = sha256_file(dest)
            if dest_hash == src_hash:
                skipped_same.append(item["path"])
                continue
            raise ValueError(
                f"Conflict: {dest} already exists with different content ({dest_hash} != {src_hash}); refusing overwrite"
            )
        shutil.copy2(src, dest)
        os.chmod(dest, 0o644)
        imported.append({"path": item["path"], "sha256": src_hash, "size": dest.stat().st_size})

    summary, _ = check_firmware(target_resolved, manifest_path, strict=False, expected_hashes=trusted)
    return {
        "imported": imported,
        "skipped_identical": skipped_same,
        "still_missing": missing,
        "firmware_status": summary,
    }


def _find_tool(name: str) -> Optional[str]:
    found = shutil.which(name)
    if found:
        return found
    for prefix in ("/usr/sbin", "/sbin"):
        cand = Path(prefix) / name
        if cand.is_file() and os.access(cand, os.X_OK):
            return str(cand)
    return None


def _ensure_offline_repack_tools(
    bundle_dir: Path,
    verify_bundle_py: Optional[Path],
    mkbootimg_dir: Optional[Path],
    verify_trial_py: Optional[Path] = None,
    require_trial_verifier: bool = False,
) -> Tuple[Path, Path, Optional[Path]]:
    missing_bins = [t for t in REQUIRED_REPACK_TOOLS if _find_tool(t) is None]
    if missing_bins:
        raise RuntimeError(f"Missing required offline repack tools in PATH: {', '.join(missing_bins)}")

    script_dir = Path(__file__).resolve().parent
    vb_candidates = [
        p for p in (
            verify_bundle_py,
            bundle_dir / "verify_bundle.py",
            script_dir / "verify_bundle.py",
            Path("scripts/verify_bundle.py"),
        ) if p is not None
    ]
    vb_path = next((p for p in vb_candidates if p.is_file()), None)
    if vb_path is None:
        raise FileNotFoundError(
            f"Required offline verifier verify_bundle.py not found (checked {[str(p) for p in vb_candidates]}); refusing to skip verification."
        )

    vt_candidates = [
        p for p in (
            verify_trial_py,
            bundle_dir / "verify_trial_candidate.py",
            script_dir / "verify_trial_candidate.py",
            Path("scripts/verify_trial_candidate.py"),
        ) if p is not None
    ]
    vt_path = next((p for p in vt_candidates if p.is_file()), None)
    if require_trial_verifier and vt_path is None:
        raise FileNotFoundError(
            f"Required offline trial verifier verify_trial_candidate.py not found (checked {[str(p) for p in vt_candidates]}); refusing to skip trial verification."
        )

    mk_candidates = [
        p for p in (
            mkbootimg_dir,
            bundle_dir / "tools/mkbootimg",
            script_dir / "tools/mkbootimg",
        ) if p is not None
    ]
    mk_path = next((p for p in mk_candidates if (p / "unpack_bootimg.py").is_file() and (p / "mkbootimg.py").is_file()), None)
    if mk_path is None:
        raise FileNotFoundError(
            f"Required offline pinned mkbootimg directory (mkbootimg.py + unpack_bootimg.py) not found "
            f"(checked {[str(p) for p in mk_candidates]}); refusing network fallback."
        )
    return vb_path, mk_path, vt_path


class StrictFirmwareAcceptanceError(RuntimeError):
    """Raised when strict firmware acceptance fails (maps to CLI exit code 2)."""


def _parse_debugfs_stat(stdout: str) -> Dict[str, object]:
    """Parse debugfs stat output into structured uid/gid/mode/type/inode/link_count/symlink_target."""
    info: Dict[str, object] = {
        "inode": None,
        "type": None,
        "mode": None,
        "uid": None,
        "gid": None,
        "links": None,
        "symlink_target": None,
    }
    for raw in stdout.splitlines():
        ln = raw.strip()
        m_ino = re.search(r"Inode:\s*(\d+)\s+Type:\s*(\S+)\s+Mode:\s*([0-7]+)", ln)
        if m_ino:
            info["inode"] = int(m_ino.group(1))
            info["type"] = m_ino.group(2)
            info["mode"] = m_ino.group(3)
        m_ug = re.search(r"User:\s*(\d+)\s+Group:\s*(\d+)", ln)
        if m_ug:
            info["uid"] = int(m_ug.group(1))
            info["gid"] = int(m_ug.group(2))
        m_lc = re.search(r"Links:\s*(\d+)", ln)
        if m_lc:
            info["links"] = int(m_lc.group(1))
        m_sym = re.search(r'Fast link dest:\s*"(.*)"', ln)
        if m_sym:
            info["symlink_target"] = m_sym.group(1)
    return info


def _read_debugfs_xattrs(debugfs_bin: str, ext4_img: Path, img_path: str) -> Dict[str, str]:
    """Read extended attributes (including security.capability) from ext4 via debugfs ea_list."""
    proc = subprocess.run([debugfs_bin, "-R", f"ea_list {img_path}", str(ext4_img)], capture_output=True, text=True, check=False)
    xattrs: Dict[str, str] = {}
    if proc.returncode != 0:
        return xattrs
    for raw in proc.stdout.splitlines():
        ln = raw.strip()
        if not ln or ln.startswith(("Extended attributes", "debugfs")):
            continue
        if "=" in ln:
            k, v = ln.split("=", 1)
            xattrs[k.strip()] = v.strip()
        else:
            m = re.match(r"^([a-zA-Z0-9._-]+)\s+\(\d+\)$", ln)
            if m:
                xattrs[m.group(1)] = "<present>"
    return xattrs


def _snapshot_ext4_metadata(ext4_img: Path, probe_paths: List[str]) -> Dict[str, Dict[str, object]]:
    """Capture structured uid/gid/mode/special-bits/symlink/hardlink/xattr metadata from ext4 via debugfs."""
    debugfs_bin = _find_tool("debugfs") or "debugfs"
    snap: Dict[str, Dict[str, object]] = {}
    for img_path in probe_paths:
        proc = subprocess.run([debugfs_bin, "-R", f"stat {img_path}", str(ext4_img)], capture_output=True, text=True, check=False)
        if proc.returncode == 0 and "Inode:" in proc.stdout:
            meta = _parse_debugfs_stat(proc.stdout)
            meta["xattrs"] = _read_debugfs_xattrs(debugfs_bin, ext4_img, img_path)
            snap[img_path] = meta
    return snap


def _hardlink_groups(snap: Dict[str, Dict[str, object]]) -> List[List[str]]:
    by_inode: Dict[int, List[str]] = {}
    for path, meta in sorted(snap.items()):
        ino = meta.get("inode")
        if isinstance(ino, int):
            by_inode.setdefault(ino, []).append(path)
    return sorted([sorted(paths) for paths in by_inode.values() if len(paths) > 1])


def compare_ext4_metadata(
    before: Dict[str, Dict[str, object]],
    after: Dict[str, Dict[str, object]],
) -> Dict[str, object]:
    """Compare actual metadata values (uid, gid, mode/special bits, symlink, hardlink groups, xattrs)."""
    diffs: List[Dict[str, object]] = []
    if not before:
        diffs.append({"path": "*", "field": "evidence", "before": "empty", "after": "empty", "reason": "No metadata evidence captured before repack"})

    before_paths = set(before.keys())
    after_paths = set(after.keys())
    for missing in sorted(before_paths - after_paths):
        diffs.append({"path": missing, "field": "existence", "before": "present", "after": "missing"})

    compare_fields = ("type", "mode", "uid", "gid", "symlink_target", "xattrs")
    for path in sorted(before_paths & after_paths):
        b_meta = before[path]
        a_meta = after[path]
        for field in compare_fields:
            if b_meta.get(field) != a_meta.get(field):
                diffs.append({
                    "path": path,
                    "field": field,
                    "before": b_meta.get(field),
                    "after": a_meta.get(field),
                })

    b_hl = _hardlink_groups(before)
    a_hl = _hardlink_groups(after)
    if b_hl != a_hl:
        diffs.append({"path": "*", "field": "hardlink_groups", "before": b_hl, "after": a_hl})

    return {
        "passed": len(diffs) == 0,
        "probed_path_count": len(before_paths),
        "before": before,
        "after": after,
        "hardlink_groups_before": b_hl,
        "hardlink_groups_after": a_hl,
        "diffs": diffs,
    }


def _compute_ext4_img_mb(stage_dir: Path) -> int:
    """Dynamically size ext4 image with >=15% + 64 MiB headroom (minimum 32 MiB)."""
    used_kb = int(subprocess.check_output(["du", "-sk", str(stage_dir)], text=True).split()[0])
    used_mb = used_kb // 1024
    return max(32, int(used_mb * 1.15) + 64)


def _check_ext4_headroom(ext4_img: Path, label: str) -> Dict[str, object]:
    """Check rebuilt ext4 free blocks and free inodes headroom via dumpe2fs -h."""
    dumpe2fs = _find_tool("dumpe2fs")
    if not dumpe2fs:
        return {"checked": False, "label": label, "reason": "dumpe2fs unavailable"}
    sb_out = subprocess.check_output([dumpe2fs, "-h", str(ext4_img)], text=True, stderr=subprocess.STDOUT)
    def _extract_int(pat: str) -> Optional[int]:
        m = re.search(pat, sb_out)
        return int(m.group(1)) if m else None

    block_count = _extract_int(r"Block count:\s*(\d+)")
    free_blocks = _extract_int(r"Free blocks:\s*(\d+)")
    inode_count = _extract_int(r"Inode count:\s*(\d+)")
    free_inodes = _extract_int(r"Free inodes:\s*(\d+)")
    if free_blocks is not None and free_blocks <= 0:
        raise RuntimeError(f"Rebuilt {label} ext4 has zero free blocks ({free_blocks}/{block_count})")
    if free_inodes is not None and free_inodes <= 0:
        raise RuntimeError(f"Rebuilt {label} ext4 has zero free inodes ({free_inodes}/{inode_count})")
    return {
        "checked": True,
        "label": label,
        "block_count": block_count,
        "free_blocks": free_blocks,
        "inode_count": inode_count,
        "free_inodes": free_inodes,
    }


def _run_trial_verifier(
    vt_path: Path,
    bundle_dir: Path,
    mk_path: Path,
    report_path: Path,
    phase: str,
    allow_limited_trial_verify: bool = False,
) -> Dict[str, object]:
    """Run verify_trial_candidate.py. Defaults to --strict-delivery (no silent downgrade); --limited-local requires explicit flag."""
    trial_dir = bundle_dir / "trial-usb"
    bundle_cfg = bundle_dir / "kernel-candidate.config"
    use_strict = not allow_limited_trial_verify

    cmd = [
        sys.executable,
        str(vt_path),
        "--trial-dir", str(trial_dir),
        "--mkbootimg-dir", str(mk_path),
        "--install-boot-img", str(bundle_dir / "INSTALL-ONLY-DO-NOT-BOOT/boot-userdata-v2.img"),
        "--require-trial-rootfs",
        "--report-out", str(report_path),
    ]
    if bundle_cfg.is_file():
        cmd.extend(["--kernel-ref", str(bundle_cfg)])
    if use_strict:
        cmd.append("--strict-delivery")
    else:
        cmd.append("--limited-local")

    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise RuntimeError(
            f"{phase} trial candidate verification failed (rc={proc.returncode}):\n"
            f"{proc.stdout}\n{proc.stderr}"
        )
    return json.loads(report_path.read_text(encoding="utf-8"))


def parse_unpack_bootimg_header(stdout_text: str) -> Dict[str, object]:
    """Parse AOSP unpack_bootimg.py stdout into normalized header fields (no hardcoded offsets)."""
    def _m_int(pat: str) -> Optional[int]:
        m = re.search(pat, stdout_text)
        return int(m.group(1), 0) if m else None

    def _m_str(pat: str) -> Optional[str]:
        m = re.search(pat, stdout_text)
        return m.group(1).strip() if m else None

    hv = _m_int(r"boot image header version:\s*(\d+)")
    ps = _m_int(r"page size:\s*(\d+)")
    k_addr = _m_int(r"kernel load address:\s*(0x[0-9a-fA-F]+)")
    r_addr = _m_int(r"ramdisk load address:\s*(0x[0-9a-fA-F]+)")
    s_addr = _m_int(r"second bootloader load address:\s*(0x[0-9a-fA-F]+)")
    t_addr = _m_int(r"kernel tags load address:\s*(0x[0-9a-fA-F]+)")
    d_addr = _m_int(r"dtb address:\s*(0x[0-9a-fA-F]+)")
    os_ver = _m_str(r"(?m)^os version:[ \t]*([^\r\n]*)")
    os_pl = _m_str(r"(?m)^os patch level:[ \t]*([^\r\n]*)")
    prod = _m_str(r"(?m)^product name:[ \t]*([^\r\n]*)")
    cmd = _m_str(r"(?m)^command line args:[ \t]*([^\r\n]*)")
    k_sz = _m_int(r"kernel_size:\s*(\d+)")
    r_sz = _m_int(r"ramdisk size:\s*(\d+)")
    d_sz = _m_int(r"dtb size:\s*(\d+)")

    missing = [
        name for name, val in (
            ("header_version", hv),
            ("pagesize", ps),
            ("kernel_load_addr", k_addr),
            ("ramdisk_load_addr", r_addr),
            ("second_load_addr", s_addr),
            ("tags_load_addr", t_addr),
            ("dtb_addr", d_addr),
        )
        if val is None
    ]
    if missing:
        raise RuntimeError(
            f"BOOT_HEADER_PARSE_INCOMPLETE: unpack_bootimg output missing required layout fields {missing}"
        )

    return {
        "header_version": hv,
        "pagesize": ps,
        "kernel_load_addr": f"0x{k_addr:08x}",
        "ramdisk_load_addr": f"0x{r_addr:08x}",
        "second_load_addr": f"0x{s_addr:08x}",
        "tags_load_addr": f"0x{t_addr:08x}",
        "dtb_addr": f"0x{d_addr:08x}",
        "os_version": None if (not os_ver or os_ver == "None") else os_ver,
        "os_patch_level": None if (not os_pl or os_pl == "None") else os_pl,
        "product_name": prod or "",
        "cmdline": cmd or "",
        "kernel_size": k_sz,
        "ramdisk_size": r_sz,
        "dtb_size": d_sz,
    }


def inspect_boot_image_layout(boot_img: Path, mk_path: Path, out_dir: Path) -> Dict[str, object]:
    """Unpack a boot image using pinned unpack_bootimg.py and return header fields + component sizes/hashes."""
    out_dir.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run(
        [sys.executable, str(mk_path / "unpack_bootimg.py"), "--boot_img", str(boot_img), "--out", str(out_dir)],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"unpack_bootimg.py failed on {boot_img}: {proc.stderr.strip()}")
    hdr = parse_unpack_bootimg_header(proc.stdout)
    kernel_p = out_dir / "kernel"
    dtb_p = out_dir / "dtb"
    ramdisk_p = out_dir / "ramdisk"
    hdr["boot_bytes"] = boot_img.stat().st_size
    hdr["boot_sha256"] = sha256_file(boot_img)
    hdr["kernel_bytes"] = kernel_p.stat().st_size if kernel_p.is_file() else 0
    hdr["kernel_sha256"] = sha256_file(kernel_p) if kernel_p.is_file() else None
    hdr["dtb_bytes"] = dtb_p.stat().st_size if dtb_p.is_file() else 0
    hdr["dtb_sha256"] = sha256_file(dtb_p) if dtb_p.is_file() else None
    hdr["ramdisk_bytes"] = ramdisk_p.stat().st_size if ramdisk_p.is_file() else 0
    hdr["ramdisk_sha256"] = sha256_file(ramdisk_p) if ramdisk_p.is_file() else None
    return hdr


def verify_boot_repack_preserved(before: Dict[str, object], after: Dict[str, object]) -> Dict[str, object]:
    """Verify every non-ramdisk header field, kernel, and DTB are preserved identically after repack."""
    preserved_fields = (
        "header_version",
        "pagesize",
        "kernel_load_addr",
        "ramdisk_load_addr",
        "second_load_addr",
        "tags_load_addr",
        "dtb_addr",
        "os_version",
        "os_patch_level",
        "product_name",
        "cmdline",
        "kernel_bytes",
        "kernel_sha256",
        "dtb_bytes",
        "dtb_sha256",
    )
    diffs = []
    field_comparison = {}
    for f in preserved_fields:
        bval = before.get(f)
        aval = after.get(f)
        match = (bval == aval)
        field_comparison[f] = {"before": bval, "after": aval, "preserved": match}
        if not match:
            diffs.append({"field": f, "before": bval, "after": aval})

    result = {
        "preserved": len(diffs) == 0,
        "non_ramdisk_diffs": diffs,
        "field_comparison": field_comparison,
        "ramdisk_before": {"bytes": before.get("ramdisk_bytes"), "sha256": before.get("ramdisk_sha256")},
        "ramdisk_after": {"bytes": after.get("ramdisk_bytes"), "sha256": after.get("ramdisk_sha256")},
        "boot_before": {"bytes": before.get("boot_bytes"), "sha256": before.get("boot_sha256")},
        "boot_after": {"bytes": after.get("boot_bytes"), "sha256": after.get("boot_sha256")},
    }
    if diffs:
        raise RuntimeError(
            f"BOOT_LAYOUT_MISMATCH: Repacked boot image altered non-ramdisk fields: {json.dumps(diffs, ensure_ascii=False)}"
        )
    return result


def _extract_adsp_module_closure(
    rootfs_stage: Optional[Path],
    krel: Optional[str],
    ir_stage: Path,
    target_mod: str = "qcom_q6v5_pas",
) -> Dict[str, object]:
    """Extract minimal transitive .ko* dependency closure for qcom_q6v5_pas from the same-kernel rootfs."""
    if not rootfs_stage or not krel:
        return {"extracted": False, "reason": "rootfs_stage or kernel_release unavailable", "closure": []}

    mod_src_root = None
    for cand in (rootfs_stage / "usr/lib/modules" / krel, rootfs_stage / "lib/modules" / krel):
        if (cand / "modules.dep").is_file():
            mod_src_root = cand
            break
    if not mod_src_root:
        return {"extracted": False, "reason": f"modules.dep not found in rootfs for {krel}", "closure": []}

    dep_file = mod_src_root / "modules.dep"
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

    root_rel = stem_to_rel.get(target_mod) or stem_to_rel.get(target_mod.replace("-", "_"))
    if not root_rel:
        return {"extracted": False, "reason": f"{target_mod} not present in {krel}/modules.dep", "closure": []}

    closure: List[str] = []
    seen = set()
    stack = [root_rel]
    while stack:
        cur = stack.pop()
        if cur in seen:
            continue
        seen.add(cur)
        closure.append(cur)
        for d in dep_map.get(cur, []):
            stack.append(d)

    missing = [r for r in closure if not (mod_src_root / r).is_file()]
    if missing:
        return {"extracted": False, "reason": f"missing module files: {missing}", "closure": closure, "missing": missing}

    ir_mod_root = ir_stage / "lib/modules" / krel
    ir_mod_root.mkdir(parents=True, exist_ok=True)
    for rel in closure:
        dst = ir_mod_root / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(mod_src_root / rel, dst)

    # Write minimal modules.dep containing exact entries for closure
    dep_lines = [f"{r}: {' '.join(dep_map.get(r, []))}".rstrip() for r in closure]
    (ir_mod_root / "modules.dep").write_text("\n".join(dep_lines) + "\n", encoding="utf-8")
    for meta_name in ("modules.order", "modules.builtin", "modules.builtin.modinfo", "modules.alias"):
        if (mod_src_root / meta_name).is_file():
            shutil.copy2(mod_src_root / meta_name, ir_mod_root / meta_name)
    # Regenerate kmod binary indexes (modules.dep.bin etc.) so kmod modprobe in the initramfs can resolve the closure
    depmod_bin = shutil.which("depmod") or ("/usr/sbin/depmod" if Path("/usr/sbin/depmod").is_file() else "/sbin/depmod" if Path("/sbin/depmod").is_file() else None)
    depmod_ran = False
    if depmod_bin:
        dep_proc = subprocess.run([depmod_bin, "-b", str(ir_stage), krel], capture_output=True, text=True, check=False)
        depmod_ran = (dep_proc.returncode == 0 and (ir_mod_root / "modules.dep.bin").is_file())
    if not depmod_ran:
        for bin_meta in ("modules.dep.bin", "modules.alias.bin", "modules.symbols.bin"):
            if (mod_src_root / bin_meta).is_file() and not (ir_mod_root / bin_meta).is_file():
                shutil.copy2(mod_src_root / bin_meta, ir_mod_root / bin_meta)

    mod_list_p = ir_stage / "etc/trial-initramfs-modules.list"
    existing = [ln.strip() for ln in mod_list_p.read_text(encoding="utf-8").splitlines() if ln.strip() and not ln.strip().startswith("#")] if mod_list_p.is_file() else []
    if target_mod not in existing:
        existing.append(target_mod)
    mod_list_p.parent.mkdir(parents=True, exist_ok=True)
    mod_list_p.write_text("\n".join(existing) + "\n", encoding="utf-8")

    return {
        "extracted": True,
        "target_module": target_mod,
        "kernel_release": krel,
        "closure_count": len(closure),
        "closure": closure,
        "depmod_regenerated": depmod_ran,
        "modules_dep_bin_present": (ir_mod_root / "modules.dep.bin").is_file(),
    }


def _stage_early_adsp_firmware_in_trial_boot(
    out_trial_dir: Path,
    source_dir: Path,
    trusted_hashes: Dict[str, str],
    mk_path: Path,
    tmp: Path,
    rootfs_stage: Optional[Path] = None,
    krel: Optional[str] = None,
    fw_rels: Optional[Tuple[str, ...]] = None,
) -> Dict[str, object]:
    """Local-only hook: stage hash-verified ADSP firmware (+ minimal qcom_q6v5_pas closure if present) into trial initramfs & rebuild boot image preserving exact header v2 layout."""
    cpio_bin = _find_tool("cpio")
    if not cpio_bin:
        raise RuntimeError("cpio is required for --inject-early-adsp-fw")

    target_fw_rels = fw_rels or EARLY_ADSP_FW_RELS
    verified_files: Dict[str, Tuple[Path, str, int]] = {}
    for rel_str in target_fw_rels:
        rel = safe_rel_path(rel_str)
        src = safe_source_file(source_dir, rel)
        if src is None:
            raise StrictFirmwareAcceptanceError(f"Missing required early ADSP firmware for --inject-early-adsp-fw: {rel_str}")
        size = src.stat().st_size
        if size <= 0:
            raise StrictFirmwareAcceptanceError(f"Early ADSP firmware file is empty (0 bytes): {rel_str}")
        expected = trusted_hashes.get(rel_str)
        if not expected:
            raise StrictFirmwareAcceptanceError(f"Missing trusted SHA256 hash for early ADSP firmware: {rel_str}")
        actual = sha256_file(src)
        if actual != expected.lower():
            raise StrictFirmwareAcceptanceError(f"SHA256 mismatch for early ADSP firmware {rel_str}: got {actual}, expected {expected}")
        verified_files[rel_str] = (src, actual, size)

    cpio_zst = out_trial_dir / "initramfs-trial-usb.cpio.zst"
    boot_img = out_trial_dir / "boot-trial-usb-v2.img"
    if not cpio_zst.is_file() or not boot_img.is_file():
        raise FileNotFoundError(f"Trial initramfs or boot image missing in {out_trial_dir}")

    # 1. Inspect original boot image header & components BEFORE modifying anything
    boot_before_dir = tmp / "boot-adsp-before"
    before_layout = inspect_boot_image_layout(boot_img, mk_path, boot_before_dir)

    # 2. Unpack initramfs, stage verified ADSP firmware (+ optional minimal qcom_q6v5_pas closure), repack cpio.zst
    ir_stage = tmp / "ir-adsp-stage"
    ir_stage.mkdir()
    raw_cpio = tmp / "ir-in.cpio"
    subprocess.run(["zstd", "-dc", str(cpio_zst), "-o", str(raw_cpio)], check=True)
    with raw_cpio.open("rb") as fh:
        subprocess.run([cpio_bin, "-id", "--no-absolute-filenames"], stdin=fh, cwd=str(ir_stage), check=True, capture_output=True)

    fw_root = ir_stage / "lib/firmware"
    for rel_str, (src, _, _) in verified_files.items():
        dest = fw_root / rel_str
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest)
        os.chmod(dest, 0o644)

    adsp_mod_closure = _extract_adsp_module_closure(rootfs_stage, krel, ir_stage, target_mod="qcom_q6v5_pas")

    new_cpio = tmp / "ir-out.cpio"
    rel_list = subprocess.check_output(["find", ".", "-mindepth", "1"], cwd=str(ir_stage), text=True)
    sorted_list = "\n".join(sorted(ln for ln in rel_list.splitlines() if ln)) + "\n"
    with new_cpio.open("wb") as fh_out:
        subprocess.run(
            [cpio_bin, "-o", "-H", "newc", "--quiet"],
            input=sorted_list.encode("utf-8"),
            stdout=fh_out,
            cwd=str(ir_stage),
            check=True,
        )
    subprocess.run(["zstd", "-T0", "-9", "-f", str(new_cpio), "-o", str(cpio_zst)], check=True, capture_output=True)

    # 3. Rebuild boot image using EXACT extracted original layout parameters (zero hardcoded offsets!)
    mk_cmd = [
        sys.executable,
        str(mk_path / "mkbootimg.py"),
        "--header_version", str(before_layout["header_version"]),
        "--pagesize", str(before_layout["pagesize"]),
        "--base", "0x00000000",
        "--kernel_offset", str(before_layout["kernel_load_addr"]),
        "--ramdisk_offset", str(before_layout["ramdisk_load_addr"]),
        "--second_offset", str(before_layout["second_load_addr"]),
        "--tags_offset", str(before_layout["tags_load_addr"]),
        "--dtb_offset", str(before_layout["dtb_addr"]),
        "--kernel", str(boot_before_dir / "kernel"),
        "--ramdisk", str(cpio_zst),
        "--dtb", str(boot_before_dir / "dtb"),
        "--cmdline", str(before_layout["cmdline"]),
        "--output", str(boot_img),
    ]
    if before_layout.get("product_name"):
        mk_cmd.extend(["--board", str(before_layout["product_name"])])
    if before_layout.get("os_version"):
        mk_cmd.extend(["--os_version", str(before_layout["os_version"])])
    if before_layout.get("os_patch_level"):
        mk_cmd.extend(["--os_patch_level", str(before_layout["os_patch_level"])])

    subprocess.run(mk_cmd, check=True, capture_output=True)

    # 4. Independently unpack & verify EVERY non-ramdisk field is preserved identically
    boot_after_dir = tmp / "boot-adsp-after"
    after_layout = inspect_boot_image_layout(boot_img, mk_path, boot_after_dir)
    layout_diff = verify_boot_repack_preserved(before_layout, after_layout)

    return {
        "staged": True,
        "files": {k: {"sha256": v[1], "bytes": v[2]} for k, v in verified_files.items()},
        "adsp_module_closure": adsp_mod_closure,
        "new_initramfs_bytes": cpio_zst.stat().st_size,
        "new_initramfs_sha256": sha256_file(cpio_zst),
        "new_trial_boot_bytes": boot_img.stat().st_size,
        "new_trial_boot_sha256": sha256_file(boot_img),
        "boot_layout_verification": layout_diff,
    }

def repack_bundle(
    bundle_dir: Path,
    source_dir: Path,
    out_dir: Path,
    manifest_path: Path,
    expected_hashes: Optional[Dict[str, str]] = None,
    verify_bundle_py: Optional[Path] = None,
    verify_trial_py: Optional[Path] = None,
    mkbootimg_dir: Optional[Path] = None,
    strict: bool = True,
    inject_early_adsp_fw: bool = False,
    allow_limited_trial_verify: bool = False,
) -> Dict[str, object]:
    bundle_resolved = bundle_dir.resolve()
    out_resolved = ensure_safe_target_root(out_dir)
    if out_resolved == bundle_resolved:
        raise ValueError("Refusing to repack in-place over original bundle directory")
    if not bundle_resolved.is_dir():
        raise FileNotFoundError(f"Original bundle directory does not exist: {bundle_resolved}")

    has_trial_dir = (bundle_resolved / "trial-usb").is_dir()
    vb_path, mk_path, vt_path = _ensure_offline_repack_tools(
        bundle_resolved,
        verify_bundle_py,
        mkbootimg_dir,
        verify_trial_py=verify_trial_py,
        require_trial_verifier=has_trial_dir,
    )

    sources_lock = bundle_resolved / "sources.lock"
    if not sources_lock.is_file():
        raise FileNotFoundError(f"Missing sources.lock in bundle: {sources_lock}")

    sparse_zst = bundle_resolved / "ubuntu-caihong-arm64.ext4.sparse.img.zst"
    if not sparse_zst.is_file():
        raise FileNotFoundError(f"Missing sparse rootfs image: {sparse_zst}")

    out_resolved.mkdir(parents=True, exist_ok=True)
    probe_paths = [
        "/sbin/init",
        "/etc/systemd/system/default.target",
        "/etc/systemd/system/caihong-firstboot.service",
        "/usr/local/sbin/caihong-firstboot-setup.sh",
        "/usr/share/wayland-sessions/plasma.desktop",
        "/etc/sddm.conf.d/10-caihong-wayland.conf",
        "/usr/bin/sudo",
        "/usr/bin/passwd",
        "/usr/bin/ping",
    ]
    trial_probe_paths = probe_paths + [
        "/etc/fstab",
        "/.caihong-ubuntu-trial-root",
    ]

    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)

        # 1. Verify original bundle BEFORE repacking (completely offline)
        pre_report_dir = tmp / "pre-verify"
        pre_proc = subprocess.run(
            [
                sys.executable,
                str(vb_path),
                "--input", str(bundle_resolved),
                "--report", str(pre_report_dir),
                "--sources-lock", str(sources_lock),
                "--mkbootimg-dir", str(mk_path),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if pre_proc.returncode != 0:
            raise RuntimeError(
                f"Pre-repack verification of original bundle failed (rc={pre_proc.returncode}):\n"
                f"{pre_proc.stdout}\n{pre_proc.stderr}"
            )

        pre_trial_verify: Optional[Dict[str, object]] = None
        if has_trial_dir:
            assert vt_path is not None
            pre_trial_verify = _run_trial_verifier(
                vt_path, bundle_resolved, mk_path, tmp / "pre-trial-verify.json", "Pre-repack",
                allow_limited_trial_verify=allow_limited_trial_verify,
            )

        # 2. Decompress and extract install ext4 rootfs
        sparse_img = tmp / "in.sparse.img"
        raw_img = tmp / "in.ext4"
        stage = tmp / "rootfs-stage"
        stage.mkdir()

        subprocess.run(["zstd", "-dc", str(sparse_zst), "-o", str(sparse_img)], check=True)
        subprocess.run(["simg2img", str(sparse_img), str(raw_img)], check=True)
        pre_meta = _snapshot_ext4_metadata(raw_img, probe_paths)
        subprocess.run([_find_tool("debugfs") or "debugfs", "-R", f"rdump / {stage}", str(raw_img)], check=True)

        # 3. Import firmware using unified trusted-hashes policy
        report = import_firmware(source_dir, stage, manifest_path, expected_hashes=expected_hashes)
        fw_status = report["firmware_status"]
        if strict and not fw_status["strict_ready"]:
            raise StrictFirmwareAcceptanceError(
                f"Strict firmware acceptance failed after import: "
                f"missing_required={fw_status['missing_required_count']}, "
                f"unverified_required={fw_status['unverified_required_count']}, "
                f"failed_ids={fw_status['strict_failure_ids']}"
            )

        # 4. Rebuild install ext4 -> sparse -> zstd (dynamic sizing + headroom check + metadata check)
        img_mb = _compute_ext4_img_mb(stage)
        new_raw = tmp / "out.ext4"
        subprocess.run(["truncate", "-s", f"{img_mb}M", str(new_raw)], check=True)
        subprocess.run(
            [_find_tool("mke2fs") or "mke2fs", "-t", "ext4", "-b", "4096", "-L", "ubuntu-caihong", "-d", str(stage), "-O", "^metadata_csum_seed", str(new_raw)],
            check=True,
            capture_output=True,
        )
        install_headroom = _check_ext4_headroom(new_raw, "install")
        post_meta = _snapshot_ext4_metadata(new_raw, probe_paths)
        meta_cmp = compare_ext4_metadata(pre_meta, post_meta)
        if not meta_cmp["passed"]:
            raise RuntimeError(
                f"Metadata round-trip verification failed ({len(meta_cmp['diffs'])} diff(s)): "
                + json.dumps(meta_cmp["diffs"], ensure_ascii=False)
            )

        new_sparse = tmp / "out.sparse.img"
        subprocess.run(["img2simg", str(new_raw), str(new_sparse), "4096"], check=True)

        # Copy non-rootfs bundle files into new output copy (never modify original)
        skip_names = {"ubuntu-caihong-arm64.ext4.sparse.img.zst", "SHA256SUMS", "firmware-status.json", "manifest.json", "repack-verify-report.json"}
        for item in bundle_resolved.iterdir():
            if item.name in skip_names:
                continue
            dst = out_resolved / item.name
            if item.is_dir():
                shutil.copytree(item, dst, dirs_exist_ok=True)
            else:
                shutil.copy2(item, dst)

        # Synchronize paired USB trial rootfs if present (refuse mixing stale trial rootfs with repacked install rootfs!)
        trial_sync_report: Dict[str, object] = {"present": False, "synchronized": False}
        trial_raw_bytes_out: Optional[int] = None
        trial_zst_in = bundle_resolved / "trial-usb" / "ubuntu-caihong-trial-usb-arm64.ext4.img.zst"
        trial_manifest_in = bundle_resolved / "trial-usb" / "trial-initramfs-manifest.json"
        if has_trial_dir or trial_zst_in.is_file() or trial_manifest_in.is_file():
            if not trial_zst_in.is_file() or not trial_manifest_in.is_file():
                raise RuntimeError(
                    "Refusing to mix stale trial artifacts: trial-usb rootfs image or trial-initramfs-manifest.json is incomplete."
                )
            t_manifest = json.loads(trial_manifest_in.read_text(encoding="utf-8"))
            trial_uuid = str(t_manifest.get("trial_uuid", "")).strip()
            if not trial_uuid:
                raise RuntimeError("Refusing to mix stale trial artifacts: trial-initramfs-manifest.json missing trial_uuid.")

            t_raw_in = tmp / "trial-in.ext4"
            t_stage = tmp / "trial-stage"
            t_stage.mkdir()
            subprocess.run(["zstd", "-dc", str(trial_zst_in), "-o", str(t_raw_in)], check=True)
            dumpe2fs = _find_tool("dumpe2fs")
            if dumpe2fs:
                sb_out = subprocess.check_output([dumpe2fs, "-h", str(t_raw_in)], text=True)
                m_u = re.search(r"Filesystem UUID:\s*([0-9a-fA-F-]+)", sb_out)
                if not m_u or m_u.group(1).strip().lower() != trial_uuid.lower():
                    raise RuntimeError(
                        f"Refusing to mix mismatched trial rootfs: ext4 superblock UUID != manifest trial_uuid ({trial_uuid})"
                    )
            t_pre_meta = _snapshot_ext4_metadata(t_raw_in, trial_probe_paths)
            subprocess.run([_find_tool("debugfs") or "debugfs", "-R", f"rdump / {t_stage}", str(t_raw_in)], check=True)

            t_fw_report = import_firmware(source_dir, t_stage, manifest_path, expected_hashes=expected_hashes)
            t_fw_status = t_fw_report["firmware_status"]
            if strict and not t_fw_status["strict_ready"]:
                raise StrictFirmwareAcceptanceError(
                    f"Strict firmware acceptance failed on paired USB trial rootfs: failed_ids={t_fw_status['strict_failure_ids']}"
                )

            t_img_mb = _compute_ext4_img_mb(t_stage)
            t_raw_out = tmp / "trial-out.ext4"
            subprocess.run(["truncate", "-s", f"{t_img_mb}M", str(t_raw_out)], check=True)
            subprocess.run(
                [
                    _find_tool("mke2fs") or "mke2fs",
                    "-t", "ext4", "-b", "4096",
                    "-U", trial_uuid,
                    "-L", "caihong-trial",
                    "-d", str(t_stage),
                    "-O", "^metadata_csum_seed",
                    str(t_raw_out),
                ],
                check=True,
                capture_output=True,
            )
            trial_headroom = _check_ext4_headroom(t_raw_out, "trial")
            t_post_meta = _snapshot_ext4_metadata(t_raw_out, trial_probe_paths)
            t_meta_cmp = compare_ext4_metadata(t_pre_meta, t_post_meta)
            if not t_meta_cmp["passed"]:
                raise RuntimeError(
                    f"Trial ext4 metadata round-trip verification failed ({len(t_meta_cmp['diffs'])} diff(s)): "
                    + json.dumps(t_meta_cmp["diffs"], ensure_ascii=False)
                )

            early_adsp_report: Dict[str, object] = {"staged": False}
            if inject_early_adsp_fw:
                early_adsp_report = _stage_early_adsp_firmware_in_trial_boot(
                    out_resolved / "trial-usb",
                    source_dir,
                    expected_hashes or {},
                    mk_path,
                    tmp,
                    rootfs_stage=t_stage,
                    krel=t_manifest.get("kernel_release"),
                )
                t_manifest["early_adsp_firmware_staged"] = True

            trial_raw_bytes_out = t_raw_out.stat().st_size
            t_zst_out = out_resolved / "trial-usb" / "ubuntu-caihong-trial-usb-arm64.ext4.img.zst"
            subprocess.run(["zstd", "-T0", "-9", "-f", str(t_raw_out), "-o", str(t_zst_out)], check=True, capture_output=True)
            t_boot_out = out_resolved / "trial-usb" / "boot-trial-usb-v2.img"
            t_cpio_out = out_resolved / "trial-usb" / "initramfs-trial-usb.cpio.zst"
            t_manifest["boot_image_bytes"] = t_boot_out.stat().st_size
            t_manifest["boot_image_sha256"] = sha256_file(t_boot_out)
            t_manifest["initramfs_bytes"] = t_cpio_out.stat().st_size
            t_manifest["initramfs_sha256"] = sha256_file(t_cpio_out)
            t_manifest["trial_rootfs_raw_bytes"] = trial_raw_bytes_out
            t_manifest["trial_rootfs_bytes"] = t_zst_out.stat().st_size
            t_manifest["trial_rootfs_sha256"] = sha256_file(t_zst_out)
            t_manifest["firmware_strict_ready"] = t_fw_status["strict_ready"]
            t_manifest["dev_incomplete"] = not t_fw_status["strict_ready"]
            (out_resolved / "trial-usb" / "trial-initramfs-manifest.json").write_text(
                json.dumps(t_manifest, indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
            trial_sync_report = {
                "present": True,
                "synchronized": True,
                "trial_uuid": trial_uuid,
                "trial_rootfs_raw_bytes": trial_raw_bytes_out,
                "trial_rootfs_sha256": t_manifest["trial_rootfs_sha256"],
                "firmware_strict_ready": t_fw_status["strict_ready"],
                "metadata_roundtrip": t_meta_cmp,
                "ext4_headroom": trial_headroom,
                "early_adsp_firmware": early_adsp_report,
            }

        out_zst = out_resolved / "ubuntu-caihong-arm64.ext4.sparse.img.zst"
        subprocess.run(["zstd", "-T0", "-9", "-f", str(new_sparse), "-o", str(out_zst)], check=True, capture_output=True)

        (out_resolved / "firmware-status.json").write_text(
            json.dumps(fw_status, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        orig_manifest = json.loads((bundle_resolved / "manifest.json").read_text(encoding="utf-8"))
        orig_manifest["ext4_raw_bytes"] = new_raw.stat().st_size
        if trial_raw_bytes_out is not None:
            orig_manifest["trial_rootfs_raw_bytes"] = trial_raw_bytes_out
            orig_manifest["trial_boot_image_sha256"] = t_manifest["boot_image_sha256"]
            orig_manifest["trial_initramfs_sha256"] = t_manifest["initramfs_sha256"]
            orig_manifest["trial_rootfs_sha256"] = t_manifest["trial_rootfs_sha256"]
        orig_manifest["firmware_missing_count"] = fw_status["missing_count"]
        orig_manifest["firmware_missing_required_count"] = fw_status["missing_required_count"]
        orig_manifest["firmware_verified_required_count"] = fw_status["verified_required_count"]
        orig_manifest["firmware_unverified_required_count"] = fw_status["unverified_required_count"]
        orig_manifest["firmware_strict_ready"] = fw_status["strict_ready"]
        orig_manifest["dev_incomplete"] = not fw_status["strict_ready"]
        (out_resolved / "manifest.json").write_text(
            json.dumps(orig_manifest, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )

        # 5. Regenerate SHA256SUMS preserving dtb-firmware-audit.json, kernel-candidate.config, and all original hashed files
        orig_sums = (bundle_resolved / "SHA256SUMS").read_text(encoding="utf-8").splitlines()
        orig_hashed_rels = [ln.split(None, 1)[1].lstrip("*").strip() for ln in orig_sums if ln.strip()]
        required_rels = [
            "INSTALL-ONLY-DO-NOT-BOOT/boot-userdata-v2.img",
            "ubuntu-caihong-arm64.ext4.sparse.img.zst",
            "manifest.json",
            "sources.lock",
            "packages.tsv",
            "firmware-status.json",
            "dtb-firmware-audit.json",
            "kernel-candidate.config",
            "trial-usb/boot-trial-usb-v2.img",
            "trial-usb/initramfs-trial-usb.cpio.zst",
            "trial-usb/ubuntu-caihong-trial-usb-arm64.ext4.img.zst",
            "trial-usb/trial-initramfs-manifest.json",
        ]
        ordered_rels: List[str] = []
        for rel in orig_hashed_rels + required_rels:
            if rel not in ordered_rels and (out_resolved / rel).is_file():
                ordered_rels.append(rel)
        sum_lines = [f"{sha256_file(out_resolved / rel)}  {rel}" for rel in ordered_rels]
        (out_resolved / "SHA256SUMS").write_text("\n".join(sum_lines) + "\n", encoding="utf-8")

        # 6. Verify repacked bundle AFTER repacking (completely offline, NEVER skipped)
        post_report_dir = tmp / "post-verify"
        post_proc = subprocess.run(
            [
                sys.executable,
                str(vb_path),
                "--input", str(out_resolved),
                "--report", str(post_report_dir),
                "--sources-lock", str(out_resolved / "sources.lock"),
                "--mkbootimg-dir", str(mk_path),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if post_proc.returncode != 0:
            raise RuntimeError(
                f"Post-repack verification of new bundle failed (rc={post_proc.returncode}):\n"
                f"{post_proc.stdout}\n{post_proc.stderr}"
            )

        post_trial_verify: Optional[Dict[str, object]] = None
        if has_trial_dir:
            assert vt_path is not None
            post_trial_verify = _run_trial_verifier(
                vt_path, out_resolved, mk_path, tmp / "post-trial-verify.json", "Post-repack",
                allow_limited_trial_verify=allow_limited_trial_verify,
            )

        post_verify_json = json.loads((post_report_dir / "tests.json").read_text(encoding="utf-8"))
        repack_summary = {
            "repack_status": "PASSED",
            "offline_mode": True,
            "original_bundle": str(bundle_resolved),
            "output_bundle": str(out_resolved),
            "hashed_files": ordered_rels,
            "dtb_audit_preserved_in_sha256sums": "dtb-firmware-audit.json" in ordered_rels,
            "install_ext4_headroom": install_headroom,
            "metadata_roundtrip": meta_cmp,
            "firmware_import": report,
            "trial_rootfs_sync": trial_sync_report,
            "pre_trial_verify_scope": pre_trial_verify.get("verification_scope") if pre_trial_verify else None,
            "post_trial_verify_scope": post_trial_verify.get("verification_scope") if post_trial_verify else None,
            "post_verify": post_verify_json,
        }
        (out_resolved / "repack-verify-report.json").write_text(
            json.dumps(repack_summary, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        return repack_summary


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Safe local firmware checker, importer, and offline dual-root bundle repacker.")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="Read-only firmware check (default)")
    mode.add_argument("--import", dest="do_import", action="store_true", help="Import firmware into offline rootfs copy")
    mode.add_argument("--repack-bundle", action="store_true", help="Import firmware into offline bundle copy, repack & verify")
    ap.add_argument("--strict", action="store_true", help="Require all hardware_required firmware to be PRESENT AND VERIFIED against trusted hashes")
    ap.add_argument("--source", type=Path, help="Local directory containing user's authorized firmware files")
    ap.add_argument("--target", type=Path, help="Offline target rootfs directory (for --check or --import)")
    ap.add_argument("--bundle", type=Path, help="Original candidate bundle directory (for --repack-bundle)")
    ap.add_argument("--out", type=Path, help="New output directory (for --repack-bundle)")
    ap.add_argument("--manifest", type=Path, default=None, help="Path to firmware-manifest.json (auto-resolved from bundle/script if omitted)")
    ap.add_argument("--hashes", type=Path, default=None, help="Trusted origin SHA256 map JSON ({rel_path: sha256_hex}); required for --strict acceptance")
    ap.add_argument("--verify-bundle-py", type=Path, default=None, help="Path to verify_bundle.py (auto-resolved from bundle/script)")
    ap.add_argument("--verify-trial-py", type=Path, default=None, help="Path to verify_trial_candidate.py (auto-resolved from bundle/script)")
    ap.add_argument("--mkbootimg-dir", type=Path, default=None, help="Path to offline pinned mkbootimg tools dir (auto-resolved from bundle/tools/mkbootimg)")
    ap.add_argument("--inject-early-adsp-fw", action="store_true", help="Local-only hook: stage hash-verified adsp.mbn + adsp_dtb.mbn into trial initramfs & rebuild boot-trial-usb-v2.img")
    ap.add_argument("--allow-limited-trial-verify", action="store_true", help="Run trial verifier in --limited-local scope (for synthetic non-ARM64 fixtures; never reports STRICT_DELIVERY_PASSED)")
    args = ap.parse_args(argv)

    trusted_hashes = load_trusted_hashes(args.hashes)
    manifest_path = resolve_manifest_path(args.manifest, bundle_dir=args.bundle)

    if args.do_import:
        if not args.source or not args.target:
            ap.error("--import requires --source and --target")
        res = import_firmware(args.source, args.target, manifest_path, expected_hashes=trusted_hashes)
        print(json.dumps(res, indent=2, ensure_ascii=False))
        if args.strict and not res["firmware_status"]["strict_ready"]:
            return 2
        return 0

    if args.repack_bundle:
        if not args.bundle or not args.source or not args.out:
            ap.error("--repack-bundle requires --bundle, --source, and --out")
        res = repack_bundle(
            args.bundle,
            args.source,
            args.out,
            manifest_path,
            expected_hashes=trusted_hashes,
            verify_bundle_py=args.verify_bundle_py,
            verify_trial_py=args.verify_trial_py,
            mkbootimg_dir=args.mkbootimg_dir,
            strict=True,
            inject_early_adsp_fw=args.inject_early_adsp_fw,
            allow_limited_trial_verify=args.allow_limited_trial_verify,
        )
        print(json.dumps(res, indent=2, ensure_ascii=False))
        if not res["firmware_import"]["firmware_status"]["strict_ready"]:
            return 2
        return 0

    if not args.target:
        ap.error("--check requires --target")
    summary, rc = check_firmware(args.target, manifest_path, strict=args.strict, expected_hashes=trusted_hashes)
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return rc


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except StrictFirmwareAcceptanceError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(2)
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
