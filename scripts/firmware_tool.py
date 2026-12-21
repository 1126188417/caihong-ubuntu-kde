#!/usr/bin/env python3
"""Safe local firmware checker, importer, and offline bundle repacker for caihong.

Safety invariants:
- Default mode is read-only (--check); never modifies files unless --import or --repack-bundle is passed.
- Never reads host /lib/firmware or /usr/lib/firmware, never writes to block devices or host system paths.
- Rejects path traversal, escaping symlinks, empty files, and conflicting overwrites.
"""
import argparse
import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

FORBIDDEN_ROOTS = {
    Path("/"),
    Path("/lib"),
    Path("/lib/firmware"),
    Path("/usr"),
    Path("/usr/lib"),
    Path("/usr/lib/firmware"),
    Path("/etc"),
    Path("/boot"),
    Path("/dev"),
}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def ensure_safe_target_root(target: Path) -> Path:
    if target.exists() and stat.S_ISBLK(target.stat().st_mode):
        raise ValueError(f"Refusing to operate on block device: {target}")
    resolved = target.resolve()
    if resolved in FORBIDDEN_ROOTS or str(resolved).startswith("/dev/"):
        raise ValueError(f"Refusing to write to host system path: {resolved}")
    return resolved


def resolve_target_fw_root(target_rootfs: Path) -> Path:
    """Resolve firmware directory inside target_rootfs without following symlinks to host."""
    usr_fw = target_rootfs / "usr" / "lib" / "firmware"
    lib_dir = target_rootfs / "lib"
    if lib_dir.is_symlink():
        # Merged-usr inside target rootfs: always anchor under target_rootfs/usr/lib/firmware
        return usr_fw
    if usr_fw.exists() or not (target_rootfs / "lib" / "firmware").exists():
        return usr_fw
    return target_rootfs / "lib" / "firmware"


def safe_rel_path(rel_str: str) -> Path:
    p = Path(rel_str)
    if p.is_absolute() or ".." in p.parts:
        raise ValueError(f"Unsafe manifest/firmware relative path: {rel_str}")
    return p


def safe_source_file(source_root: Path, rel: Path) -> Path | None:
    """Locate rel under source_root (or source_root/lib/firmware) and reject escaping symlinks."""
    source_resolved = source_root.resolve()
    candidates = [
        source_root / rel,
        source_root / "lib" / "firmware" / rel,
        source_root / "usr" / "lib" / "firmware" / rel,
    ]
    for cand in candidates:
        if not cand.exists() and not cand.is_symlink():
            continue
        if cand.is_symlink():
            target = cand.resolve()
            try:
                target.relative_to(source_resolved)
            except ValueError:
                raise ValueError(f"Refusing escaping symlink in source: {cand} -> {target}")
        resolved = cand.resolve()
        try:
            resolved.relative_to(source_resolved)
        except ValueError:
            raise ValueError(f"Source path escapes source root: {cand}")
        if not resolved.is_file():
            raise ValueError(f"Source firmware entry is not a regular file: {cand}")
        if resolved.stat().st_size == 0:
            raise ValueError(f"Refusing empty (0-byte) firmware file: {cand}")
        return resolved
    return None


def check_firmware(target_rootfs: Path, manifest_path: Path, strict: bool = False):
    target_resolved = target_rootfs.resolve()
    fw_root = resolve_target_fw_root(target_resolved)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    items_out = []
    missing_required = 0
    for item in manifest["items"]:
        rel = safe_rel_path(item["path"])
        dest = fw_root / rel
        present = False
        verified = False
        digest = None
        status = item.get("default_missing_status", "MISSING")

        if dest.is_symlink():
            resolved = dest.resolve()
            try:
                resolved.relative_to(target_resolved)
            except ValueError:
                status = "ESCAPE_SYMLINK_ERROR"
                missing_required += 1 if item.get("hardware_required", True) else 0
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
            expected = item.get("expected_sha256")
            if expected:
                verified = (digest == expected)
                status = "VERIFIED" if verified else "HASH_MISMATCH"
            else:
                verified = False
                status = "PRESENT_UNVERIFIED_ORIGIN"
        else:
            if dest.exists() and dest.stat().st_size == 0:
                status = "EMPTY_FILE_ERROR"
            if item.get("hardware_required", True):
                missing_required += 1

        items_out.append({
            **item,
            "present": present,
            "verified": verified,
            "sha256": digest,
            "status": status,
        })

    # In strict mode, any required item that is missing, empty, mismatched, or unverified fails
    strict_failures = [
        it for it in items_out
        if it.get("hardware_required", True)
        and it["status"] not in ("VERIFIED", "PRESENT_UNVERIFIED_ORIGIN")
    ]
    summary = {
        "target": manifest.get("target", "oneplus,caihong"),
        "missing_count": sum(1 for r in items_out if not r["present"]),
        "missing_required_count": missing_required,
        "strict_ready": len(strict_failures) == 0,
        "items": items_out,
    }
    return summary, (0 if (not strict or len(strict_failures) == 0) else 2)


def import_firmware(source_dir: Path, target_rootfs: Path, manifest_path: Path, expected_hashes: dict | None = None):
    target_resolved = ensure_safe_target_root(target_rootfs)
    if not source_dir.is_dir():
        raise ValueError(f"Source directory does not exist: {source_dir}")
    fw_root = resolve_target_fw_root(target_resolved)
    fw_root.mkdir(parents=True, exist_ok=True)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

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
        if expected_hashes and item["path"] in expected_hashes:
            if src_hash != expected_hashes[item["path"]]:
                raise ValueError(
                    f"SHA256 mismatch for {item['path']}: got {src_hash}, expected {expected_hashes[item['path']]}"
                )
        dest = fw_root / rel
        if dest.is_symlink():
            raise ValueError(f"Refusing to overwrite symlink in target: {dest}")
        dest.parent.mkdir(parents=True, exist_ok=True)
        # Ensure dest stays inside target_resolved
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

    summary, _ = check_firmware(target_resolved, manifest_path, strict=False)
    return {
        "imported": imported,
        "skipped_identical": skipped_same,
        "still_missing": missing,
        "firmware_status": summary,
    }


def repack_bundle(bundle_dir: Path, source_dir: Path, out_dir: Path, manifest_path: Path, verify_script: Path | None):
    out_resolved = ensure_safe_target_root(out_dir)
    if out_resolved == bundle_dir.resolve():
        raise ValueError("Refusing to repack in-place over original bundle directory")
    out_resolved.mkdir(parents=True, exist_ok=True)

    sparse_zst = bundle_dir / "ubuntu-caihong-arm64.ext4.sparse.img.zst"
    if not sparse_zst.is_file():
        raise FileNotFoundError(f"Missing sparse rootfs image: {sparse_zst}")

    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        sparse_img = tmp / "in.sparse.img"
        raw_img = tmp / "in.ext4"
        stage = tmp / "rootfs-stage"
        stage.mkdir()

        subprocess.run(["zstd", "-dc", str(sparse_zst), "-o", str(sparse_img)], check=True)
        subprocess.run(["simg2img", str(sparse_img), str(raw_img)], check=True)
        subprocess.run(["debugfs", "-R", f"rdump / {stage}", str(raw_img)], check=True)

        report = import_firmware(source_dir, stage, manifest_path)

        used_kb = int(subprocess.check_output(["du", "-sk", str(stage)], text=True).split()[0])
        img_mb = (used_kb // 1024) + 1024
        new_raw = tmp / "out.ext4"
        subprocess.run(["truncate", "-s", f"{img_mb}M", str(new_raw)], check=True)
        subprocess.run(
            ["mke2fs", "-t", "ext4", "-b", "4096", "-L", "ubuntu-caihong", "-d", str(stage), "-O", "^metadata_csum_seed", str(new_raw)],
            check=True,
        )
        new_sparse = tmp / "out.sparse.img"
        subprocess.run(["img2simg", str(new_raw), str(new_sparse), "4096"], check=True)

        # Copy non-rootfs bundle files into new output copy
        for item in bundle_dir.iterdir():
            if item.name in ("ubuntu-caihong-arm64.ext4.sparse.img.zst", "SHA256SUMS", "firmware-status.json", "manifest.json"):
                continue
            dst = out_resolved / item.name
            if item.is_dir():
                shutil.copytree(item, dst, dirs_exist_ok=True)
            else:
                shutil.copy2(item, dst)

        out_zst = out_resolved / "ubuntu-caihong-arm64.ext4.sparse.img.zst"
        subprocess.run(["zstd", "-T0", "-9", str(new_sparse), "-o", str(out_zst)], check=True)

        (out_resolved / "firmware-status.json").write_text(
            json.dumps(report["firmware_status"], indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        orig_manifest = json.loads((bundle_dir / "manifest.json").read_text(encoding="utf-8"))
        orig_manifest["ext4_raw_bytes"] = new_raw.stat().st_size
        orig_manifest["firmware_missing_count"] = report["firmware_status"]["missing_count"]
        orig_manifest["firmware_missing_required_count"] = report["firmware_status"]["missing_required_count"]
        orig_manifest["dev_incomplete"] = report["firmware_status"]["missing_required_count"] > 0
        (out_resolved / "manifest.json").write_text(
            json.dumps(orig_manifest, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )

        # Regenerate SHA256SUMS
        files_to_hash = [
            "INSTALL-ONLY-DO-NOT-BOOT/boot-userdata-v2.img",
            "ubuntu-caihong-arm64.ext4.sparse.img.zst",
            "manifest.json",
            "sources.lock",
            "packages.tsv",
            "firmware-status.json",
        ]
        lines = [f"{sha256_file(out_resolved / f)}  {f}" for f in files_to_hash if (out_resolved / f).exists()]
        (out_resolved / "SHA256SUMS").write_text("\n".join(lines) + "\n", encoding="utf-8")

        if verify_script and verify_script.is_file():
            rep_dir = tmp / "repack-verify"
            subprocess.run(
                ["bash", str(verify_script), "--input", str(out_resolved), "--report", str(rep_dir)],
                check=True,
            )

    return report


def main():
    ap = argparse.ArgumentParser(description="Safe local firmware checker, importer, and offline bundle repacker.")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="Read-only firmware check (default)")
    mode.add_argument("--import", dest="do_import", action="store_true", help="Import firmware into offline rootfs copy")
    mode.add_argument("--repack-bundle", action="store_true", help="Import firmware into offline bundle copy, repack & verify")
    ap.add_argument("--strict", action="store_true", help="Exit non-zero if any required firmware is missing/invalid")
    ap.add_argument("--source", type=Path, help="Local directory containing user's authorized firmware files")
    ap.add_argument("--target", type=Path, help="Offline target rootfs directory (for --check or --import)")
    ap.add_argument("--bundle", type=Path, help="Original candidate bundle directory (for --repack-bundle)")
    ap.add_argument("--out", type=Path, help="New output directory (for --repack-bundle)")
    ap.add_argument("--manifest", type=Path, default=Path("overlay/usr/share/caihong/firmware-manifest.json"))
    ap.add_argument("--hashes", type=Path, help="Optional JSON map of {rel_path: expected_sha256}")
    ap.add_argument("--verify-script", type=Path, default=Path("scripts/verify.sh"))
    args = ap.parse_args()

    expected_hashes = json.loads(args.hashes.read_text(encoding="utf-8")) if args.hashes else None

    if args.do_import:
        if not args.source or not args.target:
            ap.error("--import requires --source and --target")
        res = import_firmware(args.source, args.target, args.manifest, expected_hashes)
        print(json.dumps(res, indent=2, ensure_ascii=False))
        if args.strict and not res["firmware_status"]["strict_ready"]:
            sys.exit(2)
        return

    if args.repack_bundle:
        if not args.bundle or not args.source or not args.out:
            ap.error("--repack-bundle requires --bundle, --source, and --out")
        res = repack_bundle(args.bundle, args.source, args.out, args.manifest, args.verify_script)
        print(json.dumps(res, indent=2, ensure_ascii=False))
        if args.strict and not res["firmware_status"]["strict_ready"]:
            sys.exit(2)
        return

    # Default: read-only --check
    if not args.target:
        ap.error("--check requires --target")
    summary, rc = check_firmware(args.target, args.manifest, strict=args.strict)
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    sys.exit(rc)


if __name__ == "__main__":
    main()
