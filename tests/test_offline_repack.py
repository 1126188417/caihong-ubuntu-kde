"""Clean-directory, no-repo-tree, offline bundle repack end-to-end tests (R3)."""
import hashlib
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts"))
import firmware_tool as ft  # noqa: E402
import verify_bundle as vb  # noqa: E402

MANIFEST_PATH = REPO_ROOT / "overlay/usr/share/caihong/firmware-manifest.json"
PIN = "d2bb0af5ba6d3198a3e99529c97eda1be0b5a093"
KREL = "6.18.0-caihong-candidate"


def _build_standalone_bundle(bundle_dir: Path, tmp_work: Path, use_real_sparse: bool) -> Path:
    """Create a self-contained candidate bundle outside the repo tree."""
    (bundle_dir / "INSTALL-ONLY-DO-NOT-BOOT").mkdir(parents=True)
    (bundle_dir / "tools/mkbootimg").mkdir(parents=True)

    # Copy production scripts & manifest into standalone bundle (just like pack.sh)
    shutil.copy2(MANIFEST_PATH, bundle_dir / "firmware-manifest.json")
    shutil.copy2(REPO_ROOT / "scripts/firmware_tool.py", bundle_dir / "firmware_tool.py")
    shutil.copy2(REPO_ROOT / "scripts/local-firmware-import.sh", bundle_dir / "local-firmware-import.sh")
    shutil.copy2(REPO_ROOT / "scripts/verify_bundle.py", bundle_dir / "verify_bundle.py")
    shutil.copy2(REPO_ROOT / "scripts/verify.sh", bundle_dir / "verify.sh")

    # Local offline pinned mkbootimg tools
    (bundle_dir / "tools/mkbootimg/MKBOOTIMG_COMMIT").write_text(PIN + "\n", encoding="utf-8")
    (bundle_dir / "tools/mkbootimg/mkbootimg.py").write_text("#!/usr/bin/env python3\n", encoding="utf-8")
    (bundle_dir / "tools/mkbootimg/unpack_bootimg.py").write_text(
        "#!/usr/bin/env python3\nimport argparse, pathlib, struct\n"
        "ap = argparse.ArgumentParser(); ap.add_argument('--boot_img'); ap.add_argument('--out')\n"
        "a = ap.parse_args(); out = pathlib.Path(a.out)\n"
        "k = bytearray(128); k[0x38:0x3C] = b'ARM\\x64'; (out/'kernel').write_bytes(bytes(k))\n"
        "(out/'dtb').write_bytes(bytes.fromhex('d00dfeed0000006f0000003800000064000000280000001100000010000000000000000b0000002c0000000000000000000000000000000000000001000000000000000300000010000000006f6e65706c75732c636169686f6e67000000000200000009636f6d70617469626c6500'))\n"
        "print('boot image header version: 2')\n"
        "print('page size: 4096')\n"
        "print('ramdisk size: 0')\n"
        "print('command line args: console=tty0 rw root=PARTLABEL=userdata rootfstype=ext4 rootwait')\n",
        encoding="utf-8",
    )

    # Build a real ext4 rootfs with permissions, symlinks, and 2 valid kernel modules
    rfs = tmp_work / "rfs"
    (rfs / "sbin").mkdir(parents=True)
    (rfs / "sbin/init").write_text("#!/bin/sh\n", encoding="utf-8")
    (rfs / "sbin/init").chmod(0o755)
    (rfs / "etc/systemd/system/multi-user.target.wants").mkdir(parents=True)
    os.symlink("/lib/systemd/system/graphical.target", rfs / "etc/systemd/system/default.target")
    (rfs / "etc/systemd/system/caihong-firstboot.service").write_text("[Unit]\n", encoding="utf-8")
    os.symlink(
        "/etc/systemd/system/caihong-firstboot.service",
        rfs / "etc/systemd/system/multi-user.target.wants/caihong-firstboot.service",
    )
    (rfs / "usr/local/sbin").mkdir(parents=True)
    (rfs / "usr/local/sbin/caihong-firstboot-setup.sh").write_text("#!/bin/bash\n", encoding="utf-8")
    (rfs / "usr/local/sbin/caihong-firstboot-setup.sh").chmod(0o755)
    (rfs / "etc/sddm.conf.d").mkdir(parents=True)
    (rfs / "etc/sddm.conf.d/10-caihong-wayland.conf").write_text("[General]\nDisplayServer=wayland\n", encoding="utf-8")
    (rfs / "usr/share/wayland-sessions").mkdir(parents=True)
    (rfs / "usr/share/wayland-sessions/plasma.desktop").write_text("[Desktop Entry]\n", encoding="utf-8")
    mod_dir = rfs / "lib/modules" / KREL / "kernel/drivers"
    mod_dir.mkdir(parents=True)
    (mod_dir / "mod1.ko").write_bytes(b"\x7fELF\x00vermagic=" + KREL.encode() + b" SMP\x00")
    (mod_dir / "mod2.ko").write_bytes(b"\x7fELF\x00vermagic=" + KREL.encode() + b" SMP\x00")
    (rfs / "lib/modules" / KREL / "modules.dep").write_text(
        "kernel/drivers/mod1.ko:\nkernel/drivers/mod2.ko: kernel/drivers/mod1.ko\n",
        encoding="utf-8",
    )

    mke2fs = vb.find_bin("mke2fs")
    raw_ext4 = tmp_work / "orig.ext4"
    raw_ext4.write_bytes(b"\x00" * (16 * 1024 * 1024))
    subprocess.run([mke2fs, "-q", "-t", "ext4", "-b", "4096", "-d", str(rfs), str(raw_ext4)], check=True)

    sparse_zst = bundle_dir / "ubuntu-caihong-arm64.ext4.sparse.img.zst"
    if use_real_sparse:
        sp = tmp_work / "orig.sparse"
        subprocess.run(["img2simg", str(raw_ext4), str(sp), "4096"], check=True)
        subprocess.run(["zstd", "-q", "-1", str(sp), "-o", str(sparse_zst)], check=True)
    else:
        shutil.copy2(raw_ext4, sparse_zst)

    (bundle_dir / "INSTALL-ONLY-DO-NOT-BOOT/boot-userdata-v2.img").write_bytes(b"ANDROID!" + b"\x00" * 4088)
    (bundle_dir / "sources.lock").write_text(
        f'AOSP_MKBOOTIMG_COMMIT="{PIN}"\nHIST_BOOT_B_BYTES=201326592\nHIST_SDA14_BYTES=235670663168\n',
        encoding="utf-8",
    )
    (bundle_dir / "packages.tsv").write_text("plasma-session-wayland\t4:6.6.4-0ubuntu2\tarm64\n", encoding="utf-8")
    (bundle_dir / "dtb-firmware-audit.json").write_text(json.dumps({"passed": True}) + "\n", encoding="utf-8")
    fw_status, _ = ft.check_firmware(rfs, MANIFEST_PATH, strict=False)
    (bundle_dir / "firmware-status.json").write_text(json.dumps(fw_status, indent=2) + "\n", encoding="utf-8")
    (bundle_dir / "manifest.json").write_text(
        json.dumps({
            "target": "caihong-8gb-ubuntu-26.04-arm64-kde",
            "kernel_release": KREL,
            "mkbootimg_commit": PIN,
            "boot_cmdline": "console=tty0 rw root=PARTLABEL=userdata rootfstype=ext4 rootwait",
            "ext4_raw_bytes": raw_ext4.stat().st_size,
            "firmware_missing_count": fw_status["missing_count"],
            "firmware_missing_required_count": fw_status["missing_required_count"],
            "firmware_verified_required_count": 0,
            "firmware_unverified_required_count": 0,
            "firmware_strict_ready": False,
            "dtb_firmware_audit_passed": True,
            "dev_incomplete": True,
            "hardware_test": "NOT_TESTED",
            "device_write_authorized": False,
        }, indent=2) + "\n",
        encoding="utf-8",
    )
    hashed = [
        "INSTALL-ONLY-DO-NOT-BOOT/boot-userdata-v2.img",
        "ubuntu-caihong-arm64.ext4.sparse.img.zst",
        "manifest.json",
        "sources.lock",
        "packages.tsv",
        "firmware-status.json",
        "dtb-firmware-audit.json",
    ]
    (bundle_dir / "SHA256SUMS").write_text(
        "\n".join(f"{ft.sha256_file(bundle_dir / r)}  {r}" for r in hashed) + "\n",
        encoding="utf-8",
    )
    return bundle_dir


class TestOfflineStandaloneRepack(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
        self.use_real_sparse = bool(shutil.which("zstd") and shutil.which("img2simg") and shutil.which("simg2img"))
        self.shim_dir = self.root / "shim_bin"
        self.shim_dir.mkdir()
        if not self.use_real_sparse:
            (self.shim_dir / "zstd").write_text(
                "#!/usr/bin/env python3\nimport shutil, sys\n"
                "if '-t' in sys.argv: sys.exit(0)\n"
                "i = sys.argv.index('-o'); shutil.copy2(sys.argv[i-1], sys.argv[i+1])\n",
                encoding="utf-8",
            )
            (self.shim_dir / "simg2img").write_text(
                "#!/usr/bin/env python3\nimport shutil, sys\nshutil.copy2(sys.argv[1], sys.argv[2])\n",
                encoding="utf-8",
            )
            (self.shim_dir / "img2simg").write_text(
                "#!/usr/bin/env python3\nimport shutil, sys\nshutil.copy2(sys.argv[1], sys.argv[2])\n",
                encoding="utf-8",
            )
            for s in (self.shim_dir / "zstd", self.shim_dir / "simg2img", self.shim_dir / "img2simg"):
                s.chmod(0o755)

        self.bundle = _build_standalone_bundle(self.root / "standalone_bundle", self.root / "work", self.use_real_sparse)
        self.fw_src = self.root / "user_fw"
        self.trusted_hashes = {}
        for item in self.manifest["items"]:
            if item.get("hardware_required", True):
                p = self.fw_src / item["path"]
                p.parent.mkdir(parents=True, exist_ok=True)
                data = f"authorized-fw-{item['id']}".encode("utf-8")
                p.write_bytes(data)
                self.trusted_hashes[item["path"]] = hashlib.sha256(data).hexdigest()
        self.hashes_file = self.root / "trusted-hashes.json"
        self.hashes_file.write_text(json.dumps(self.trusted_hashes, indent=2), encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def _env_with_tools(self) -> dict:
        env = os.environ.copy()
        if not self.use_real_sparse:
            env["PATH"] = f"{self.shim_dir}:{env.get('PATH', '')}"
        return env

    def test_1_standalone_offline_repack_succeeds_outside_repo_and_preserves_dtb_audit(self):
        out_bundle = self.root / "repacked_ok"
        clean_cwd = self.root / "clean_cwd"
        clean_cwd.mkdir()

        # Run ONLY the script inside the standalone bundle from a clean directory outside the repo!
        proc = subprocess.run(
            [
                sys.executable,
                str(self.bundle / "firmware_tool.py"),
                "--repack-bundle",
                "--strict",
                "--bundle", str(self.bundle),
                "--source", str(self.fw_src),
                "--out", str(out_bundle),
                "--hashes", str(self.hashes_file),
            ],
            cwd=str(clean_cwd),
            env=self._env_with_tools(),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
        rep = json.loads((out_bundle / "repack-verify-report.json").read_text(encoding="utf-8"))
        self.assertEqual(rep["repack_status"], "PASSED")
        self.assertTrue(rep["dtb_audit_preserved_in_sha256sums"])
        self.assertTrue(rep["metadata_roundtrip"]["passed"])
        self.assertGreaterEqual(rep["metadata_roundtrip"]["probed_path_count"], 4)
        self.assertEqual(rep["post_verify"]["rootfs_inspection"]["modules_verified"], 2)

        new_manifest = json.loads((out_bundle / "manifest.json").read_text(encoding="utf-8"))
        self.assertTrue(new_manifest["firmware_strict_ready"])
        self.assertFalse(new_manifest["dev_incomplete"])
        self.assertEqual(new_manifest["firmware_verified_required_count"], 15)

        sums_text = (out_bundle / "SHA256SUMS").read_text(encoding="utf-8")
        self.assertIn("dtb-firmware-audit.json", sums_text)

    def test_2_repack_fails_explicitly_when_verify_or_mkbootimg_missing(self):
        broken_bundle = self.root / "broken_no_verifier"
        shutil.copytree(self.bundle, broken_bundle)
        (broken_bundle / "verify_bundle.py").unlink()
        out_dir = self.root / "repacked_should_fail"
        clean_cwd = self.root / "clean_cwd2"
        clean_cwd.mkdir()
        proc = subprocess.run(
            [
                sys.executable,
                str(broken_bundle / "firmware_tool.py"),
                "--repack-bundle",
                "--bundle", str(broken_bundle),
                "--source", str(self.fw_src),
                "--out", str(out_dir),
                "--hashes", str(self.hashes_file),
            ],
            cwd=str(clean_cwd),
            env=self._env_with_tools(),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("refusing to skip verification", proc.stderr)

    def test_3_repack_rejects_tampered_original_bundle_before_repacking(self):
        tampered = self.root / "tampered_bundle"
        shutil.copytree(self.bundle, tampered)
        with (tampered / "packages.tsv").open("ab") as fh:
            fh.write(b"# tamper\n")
        out_dir = self.root / "repacked_tampered"
        proc = subprocess.run(
            [
                sys.executable,
                str(tampered / "firmware_tool.py"),
                "--repack-bundle",
                "--bundle", str(tampered),
                "--source", str(self.fw_src),
                "--out", str(out_dir),
                "--hashes", str(self.hashes_file),
            ],
            cwd=str(self.root),
            env=self._env_with_tools(),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("Pre-repack verification", proc.stderr)

    def test_4_repack_strict_rejects_unverified_origin_without_hashes(self):
        out_dir = self.root / "repacked_unverified"
        proc = subprocess.run(
            [
                sys.executable,
                str(self.bundle / "firmware_tool.py"),
                "--repack-bundle",
                "--strict",
                "--bundle", str(self.bundle),
                "--source", str(self.fw_src),
                "--out", str(out_dir),
            ],
            cwd=str(self.root),
            env=self._env_with_tools(),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("Strict firmware acceptance failed", proc.stderr)



    def test_5_repack_cli_without_strict_flag_rejects_unverified_with_rc2(self):
        """R4 Priority 2.1: CLI --repack-bundle WITHOUT --strict MUST still enforce strict mode and exit 2."""
        out_dir = self.root / "repacked_default_strict_fail"
        clean_cwd = self.root / "clean_cwd5"
        clean_cwd.mkdir()
        proc = subprocess.run(
            [
                sys.executable,
                str(self.bundle / "firmware_tool.py"),
                "--repack-bundle",
                "--bundle", str(self.bundle),
                "--source", str(self.fw_src),
                "--out", str(out_dir),
            ],
            cwd=str(clean_cwd),
            env=self._env_with_tools(),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 2, f"Expected exit code 2 without --strict, got {proc.returncode}\nSTDERR:{proc.stderr}")
        self.assertIn("Strict firmware acceptance failed", proc.stderr)

    def test_6_metadata_roundtrip_rejects_changed_mode_xattr_hardlink_or_empty(self):
        """R4 Priority 2.2: Identical paths with changed mode/xattr/symlink/hardlink or empty evidence MUST FAIL."""
        base = {
            "/sbin/init": {"inode": 10, "type": "regular", "mode": "0755", "uid": 0, "gid": 0, "links": 1, "symlink_target": None, "xattrs": {}},
            "/usr/bin/sudo": {"inode": 11, "type": "regular", "mode": "04755", "uid": 0, "gid": 0, "links": 2, "symlink_target": None, "xattrs": {"security.capability": "0x01"}},
            "/usr/bin/sudoedit": {"inode": 11, "type": "regular", "mode": "04755", "uid": 0, "gid": 0, "links": 2, "symlink_target": None, "xattrs": {"security.capability": "0x01"}},
        }
        self.assertTrue(ft.compare_ext4_metadata(base, base)["passed"])

        # Same paths, lost setuid bit (04755 -> 0755)
        bad_mode = json.loads(json.dumps(base))
        bad_mode["/usr/bin/sudo"]["mode"] = "0755"
        cmp_mode = ft.compare_ext4_metadata(base, bad_mode)
        self.assertFalse(cmp_mode["passed"])
        self.assertTrue(any(d["field"] == "mode" for d in cmp_mode["diffs"]))

        # Same paths, lost security.capability xattr
        bad_xattr = json.loads(json.dumps(base))
        bad_xattr["/usr/bin/sudo"]["xattrs"] = {}
        cmp_xattr = ft.compare_ext4_metadata(base, bad_xattr)
        self.assertFalse(cmp_xattr["passed"])
        self.assertTrue(any(d["field"] == "xattrs" for d in cmp_xattr["diffs"]))

        # Same paths, broken hardlink grouping (different inodes)
        bad_hl = json.loads(json.dumps(base))
        bad_hl["/usr/bin/sudoedit"]["inode"] = 99
        cmp_hl = ft.compare_ext4_metadata(base, bad_hl)
        self.assertFalse(cmp_hl["passed"])
        self.assertTrue(any(d["field"] == "hardlink_groups" for d in cmp_hl["diffs"]))

        # Empty metadata snapshot MUST NOT pass
        cmp_empty = ft.compare_ext4_metadata({}, {})
        self.assertFalse(cmp_empty["passed"])


if __name__ == "__main__":
    unittest.main()
