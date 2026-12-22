"""Negative & positive verification tests exercising real scripts/verify_bundle.py code.

R3 additions:
- Exhaustive all-module verification on a REAL mke2fs ext4 image: 1st module valid,
  2nd module wrong vermagic -> MUST FAIL (proves no single-module sampling).
- Full CLI entrypoint (`verify_bundle.main()`) negative test on a complete bundle
  whose restored ext4 rootfs is missing a required file or has a bad module.
"""
import json
import os
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts"))
import verify_bundle as vb  # noqa: E402


def _make_minimal_arm64_kernel() -> bytes:
    buf = bytearray(128)
    buf[0x38:0x3C] = b"ARM\x64"
    return bytes(buf)


def _make_minimal_fdt(compat: str) -> bytes:
    """Build a spec-compliant FDT v17 blob with root /compatible property (passes real fdtget)."""
    val = compat.encode("ascii") + b"\x00"
    val_padded = val + b"\x00" * ((-len(val)) % 4)
    dt_struct = (
        struct.pack(">I", 1) + b"\x00\x00\x00\x00"
        + struct.pack(">III", 3, len(val), 0) + val_padded
        + struct.pack(">II", 2, 9)
    )
    dt_strings = b"compatible\x00"
    mem_rsvmap = b"\x00" * 16
    off_mem_rsvmap = 40
    off_dt_struct = off_mem_rsvmap + len(mem_rsvmap)
    off_dt_strings = off_dt_struct + len(dt_struct)
    totalsize = off_dt_strings + len(dt_strings)
    header = struct.pack(
        ">10I",
        0xD00DFEED, totalsize, off_dt_struct, off_dt_strings, off_mem_rsvmap,
        17, 16, 0, len(dt_strings), len(dt_struct),
    )
    return header + mem_rsvmap + dt_struct + dt_strings


def _build_valid_rootfs_tree(rfs: Path, krel: str, second_ko_krel: str | None = None) -> None:
    (rfs / "sbin").mkdir(parents=True, exist_ok=True)
    (rfs / "sbin/init").write_text("#!/bin/sh\n", encoding="utf-8")
    (rfs / "sbin/init").chmod(0o755)
    (rfs / "etc/systemd/system/multi-user.target.wants").mkdir(parents=True, exist_ok=True)
    os.symlink("/lib/systemd/system/graphical.target", rfs / "etc/systemd/system/default.target")
    (rfs / "etc/systemd/system/caihong-firstboot.service").write_text("[Unit]\n", encoding="utf-8")
    os.symlink(
        "/etc/systemd/system/caihong-firstboot.service",
        rfs / "etc/systemd/system/multi-user.target.wants/caihong-firstboot.service",
    )
    (rfs / "usr/local/sbin").mkdir(parents=True, exist_ok=True)
    (rfs / "usr/local/sbin/caihong-firstboot-setup.sh").write_text("#!/bin/bash\n", encoding="utf-8")
    (rfs / "usr/local/sbin/caihong-firstboot-setup.sh").chmod(0o755)
    (rfs / "etc/sddm.conf.d").mkdir(parents=True, exist_ok=True)
    (rfs / "etc/sddm.conf.d/10-caihong-wayland.conf").write_text("[General]\nDisplayServer=wayland\n", encoding="utf-8")
    (rfs / "usr/share/wayland-sessions").mkdir(parents=True, exist_ok=True)
    (rfs / "usr/share/wayland-sessions/plasma.desktop").write_text("[Desktop Entry]\n", encoding="utf-8")

    mod_dir = rfs / "lib/modules" / krel / "kernel/drivers"
    mod_dir.mkdir(parents=True, exist_ok=True)
    (mod_dir / "a_first.ko").write_bytes(b"\x7fELF\x00vermagic=" + krel.encode() + b" SMP\x00")
    k2 = second_ko_krel or krel
    (mod_dir / "z_second.ko").write_bytes(b"\x7fELF\x00vermagic=" + k2.encode() + b" SMP\x00")
    (rfs / "lib/modules" / krel / "modules.dep").write_text(
        "kernel/drivers/a_first.ko:\n"
        "kernel/drivers/z_second.ko: kernel/drivers/a_first.ko\n",
        encoding="utf-8",
    )


class TestVerifyBundleProduction(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_1_hash_mismatch_rejected(self):
        bundle = self.root / "b1"
        bundle.mkdir()
        f = bundle / "manifest.json"
        f.write_text('{"ok": true}\n', encoding="utf-8")
        (bundle / "SHA256SUMS").write_text(f"{'0' * 64}  manifest.json\n", encoding="utf-8")
        with self.assertRaises(vb.VerificationError) as ctx:
            vb.verify_sha256sums(bundle)
        self.assertEqual(ctx.exception.code, "HASH_MISMATCH")

    def test_2_dtb_mismatch_and_invalid_magic_rejected(self):
        bad_magic = self.root / "not.dtb"
        bad_magic.write_bytes(b"NOT_A_DTB" * 10)
        with self.assertRaises(vb.VerificationError) as ctx:
            vb.verify_dtb_compatible(bad_magic)
        self.assertEqual(ctx.exception.code, "DTB_MAGIC_INVALID")

        wrong_board = self.root / "wrong.dtb"
        wrong_board.write_bytes(_make_minimal_fdt("qcom,sm8650-qrd"))
        with self.assertRaises(vb.VerificationError) as ctx:
            vb.verify_dtb_compatible(wrong_board)
        self.assertEqual(ctx.exception.code, "DTB_COMPATIBLE_INVALID")

    def test_3_module_vermagic_and_modules_dep_verified(self):
        good_ko = b"\x7fELF" + b"\x00" * 16 + b"vermagic=6.18.0-caihong-candidate SMP preempt mod_unload aarch64\x00"
        vm = vb.verify_vermagic(good_ko, "6.18.0-caihong-candidate")
        self.assertTrue(vm.startswith("6.18.0-caihong-candidate "))

        with self.assertRaises(vb.VerificationError) as ctx:
            vb.verify_vermagic(good_ko, "6.18.0-caihong-control")
        self.assertEqual(ctx.exception.code, "VERMAGIC_MISMATCH")

        with self.assertRaises(vb.VerificationError) as ctx:
            vb.verify_vermagic(b"\x7fELF_no_vermagic", "6.18.0-caihong-candidate")
        self.assertEqual(ctx.exception.code, "VERMAGIC_MISSING")

    def test_4_cmdline_root_token_exact_and_unique(self):
        vb.verify_cmdline_root_token("console=tty0 rw root=PARTLABEL=userdata rootfstype=ext4 rootwait")
        with self.assertRaises(vb.VerificationError) as ctx:
            vb.verify_cmdline_root_token("console=tty0 root=PARTLABEL=userdata2 rw")
        self.assertEqual(ctx.exception.code, "CMDLINE_ROOT_INVALID")

        with self.assertRaises(vb.VerificationError) as ctx:
            vb.verify_cmdline_root_token("root=PARTLABEL=userdata root=/dev/sda1 rw")
        self.assertEqual(ctx.exception.code, "CMDLINE_ROOT_INVALID")

        with self.assertRaises(vb.VerificationError) as ctx:
            vb.verify_cmdline_root_token("console=tty0 rw rootwait")
        self.assertEqual(ctx.exception.code, "CMDLINE_ROOT_INVALID")

    def test_5_boot_size_empty_or_oversized_rejected(self):
        empty = self.root / "empty.img"
        empty.write_bytes(b"")
        with self.assertRaises(vb.VerificationError) as ctx:
            vb.verify_boot_size(empty, 201326592)
        self.assertEqual(ctx.exception.code, "BOOT_SIZE_INVALID")

        oversized = self.root / "big.img"
        oversized.write_bytes(b"\x00" * 1024)
        with self.assertRaises(vb.VerificationError) as ctx:
            vb.verify_boot_size(oversized, 1024)
        self.assertEqual(ctx.exception.code, "BOOT_SIZE_INVALID")

    def test_6_rootfs_tree_missing_firstboot_rejected_and_complete_passes(self):
        rfs = self.root / "rootfs"
        krel = "6.18.0-caihong-candidate"
        _build_valid_rootfs_tree(rfs, krel)
        (rfs / "etc/systemd/system/caihong-firstboot.service").unlink()

        with self.assertRaises(vb.VerificationError) as ctx:
            vb.verify_rootfs_tree_dir(rfs, krel)
        self.assertEqual(ctx.exception.code, "FIRSTBOOT_MISSING")

        (rfs / "etc/systemd/system/caihong-firstboot.service").write_text("[Unit]\n", encoding="utf-8")
        res = vb.verify_rootfs_tree_dir(rfs, krel)
        self.assertEqual(res["modules_total"], 2)
        self.assertEqual(res["modules_verified"], 2)
        self.assertEqual(res["modules_failed"], 0)

    def test_7_wrong_arch_kernel_rejected_and_arm64_accepted(self):
        vb.verify_arm64_kernel_magic(_make_minimal_arm64_kernel())
        x86_stub = b"\x7fELF\x02\x01\x01" + b"\x00" * 120
        with self.assertRaises(vb.VerificationError) as ctx:
            vb.verify_arm64_kernel_magic(x86_stub)
        self.assertEqual(ctx.exception.code, "KERNEL_ARCH_INVALID")

    def test_8_manifest_pin_mismatch_rejected(self):
        bundle = self.root / "b8"
        bundle.mkdir()
        lock = {"AOSP_MKBOOTIMG_COMMIT": "d2bb0af5ba6d3198a3e99529c97eda1be0b5a093"}
        manifest = {
            "mkbootimg_commit": "1111111111111111111111111111111111111111",
            "boot_cmdline": "console=tty0 root=PARTLABEL=userdata rw",
            "hardware_test": "NOT_TESTED",
            "device_write_authorized": False,
            "ext4_raw_bytes": 4096,
        }
        (bundle / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        with self.assertRaises(vb.VerificationError) as ctx:
            vb.verify_manifest_consistency(bundle, lock, expected_ext4_bytes=4096)
        self.assertEqual(ctx.exception.code, "PIN_MISMATCH")

    def test_9_exhaustive_modules_rejects_later_bad_module_on_real_ext4(self):
        """R3 regression: 1st module valid, 2nd module wrong vermagic MUST FAIL on real ext4."""
        mke2fs = vb.find_bin("mke2fs")
        krel = "6.18.0-caihong-candidate"

        # Case A: all 2 modules valid -> passes with total=2, verified=2, skipped=0, failed=0
        rfs_ok = self.root / "rfs_ok"
        _build_valid_rootfs_tree(rfs_ok, krel)
        ext4_ok = self.root / "ok.ext4"
        ext4_ok.write_bytes(b"\x00" * (4 * 1024 * 1024))
        subprocess.run([mke2fs, "-q", "-t", "ext4", "-b", "4096", "-d", str(rfs_ok), str(ext4_ok)], check=True)
        res_ok = vb.verify_rootfs_ext4_debugfs(ext4_ok, krel)
        self.assertEqual(res_ok["mode"], "exhaustive_all_modules")
        self.assertEqual(res_ok["modules_total"], 2)
        self.assertEqual(res_ok["modules_verified"], 2)
        self.assertEqual(res_ok["modules_skipped"], 0)
        self.assertEqual(res_ok["modules_failed"], 0)

        # Case B: 1st module valid, 2nd module has wrong vermagic -> MUST FAIL!
        rfs_bad = self.root / "rfs_bad"
        _build_valid_rootfs_tree(rfs_bad, krel, second_ko_krel="6.18.0-caihong-control")
        ext4_bad = self.root / "bad.ext4"
        ext4_bad.write_bytes(b"\x00" * (4 * 1024 * 1024))
        subprocess.run([mke2fs, "-q", "-t", "ext4", "-b", "4096", "-d", str(rfs_bad), str(ext4_bad)], check=True)
        with self.assertRaises(vb.VerificationError) as ctx:
            vb.verify_rootfs_ext4_debugfs(ext4_bad, krel)
        self.assertEqual(ctx.exception.code, "VERMAGIC_MISMATCH")
        self.assertIn("z_second.ko", ctx.exception.message)

    def test_10_full_entrypoint_rejects_bad_rootfs_in_complete_bundle(self):
        """R3 regression: full verify_bundle.main() CLI rejects a bundle with a bad rootfs."""
        mke2fs = vb.find_bin("mke2fs")
        krel = "6.18.0-caihong-candidate"
        bundle = self.root / "full_bad_bundle"
        (bundle / "INSTALL-ONLY-DO-NOT-BOOT").mkdir(parents=True)

        # Build a bad rootfs (2nd module mismatched vermagic)
        rfs_bad = self.root / "rfs_full_bad"
        _build_valid_rootfs_tree(rfs_bad, krel, second_ko_krel="6.18.0-wrong-ver")
        ext4_img = self.root / "full_bad.ext4"
        ext4_img.write_bytes(b"\x00" * (4 * 1024 * 1024))
        subprocess.run([mke2fs, "-q", "-t", "ext4", "-b", "4096", "-d", str(rfs_bad), str(ext4_img)], check=True)

        # Provide minimal offline stub tools in a temp bin dir ONLY if zstd/simg2img aren't installed
        shim_dir = self.root / "shim_bin"
        shim_dir.mkdir()
        use_real_sparse = shutil.which("zstd") and shutil.which("img2simg") and shutil.which("simg2img")
        sparse_zst = bundle / "ubuntu-caihong-arm64.ext4.sparse.img.zst"
        if use_real_sparse:
            sp = self.root / "full_bad.sparse"
            subprocess.run(["img2simg", str(ext4_img), str(sp), "4096"], check=True)
            subprocess.run(["zstd", "-q", "-1", str(sp), "-o", str(sparse_zst)], check=True)
        else:
            # Copy raw ext4 directly and provide pass-through shims for zstd & simg2img
            shutil.copy2(ext4_img, sparse_zst)
            (shim_dir / "zstd").write_text(
                "#!/usr/bin/env python3\nimport shutil, sys\n"
                "if '-t' in sys.argv: sys.exit(0)\n"
                "i = sys.argv.index('-o'); shutil.copy2(sys.argv[i-1], sys.argv[i+1])\n",
                encoding="utf-8",
            )
            (shim_dir / "simg2img").write_text(
                "#!/usr/bin/env python3\nimport shutil, sys\nshutil.copy2(sys.argv[1], sys.argv[2])\n",
                encoding="utf-8",
            )
            for s in (shim_dir / "zstd", shim_dir / "simg2img"):
                s.chmod(0o755)

        # Create minimal offline unpack_bootimg.py stub for deterministic boot unpack
        mk_dir = self.root / "mkbootimg"
        mk_dir.mkdir()
        (mk_dir / "unpack_bootimg.py").write_text(
            "#!/usr/bin/env python3\nimport argparse, pathlib, struct\n"
            "ap = argparse.ArgumentParser(); ap.add_argument('--boot_img'); ap.add_argument('--out')\n"
            "a = ap.parse_args(); out = pathlib.Path(a.out)\n"
            "k = bytearray(128); k[0x38:0x3C] = b'ARM\\x64'; (out/'kernel').write_bytes(bytes(k))\n"
            "(out/'dtb').write_bytes(bytes.fromhex('d00dfeed0000006f0000003800000064000000280000001100000010000000000000000b0000002c0000000000000000000000000000000000000001000000000000000300000010000000006f6e65706c75732c636169686f6e67000000000200000009636f6d70617469626c6500'))\n"
            "print('boot image header version: 2')\n"
            "print('page size: 4096')\n"
            "print('ramdisk size: 0')\n"
            "print('command line args: console=tty0 rw root=PARTLABEL=userdata rootwait')\n",
            encoding="utf-8",
        )

        boot_img = bundle / "INSTALL-ONLY-DO-NOT-BOOT/boot-userdata-v2.img"
        boot_img.write_bytes(b"ANDROID!" + b"\x00" * 4088)
        pin = "d2bb0af5ba6d3198a3e99529c97eda1be0b5a093"
        (bundle / "sources.lock").write_text(
            f'AOSP_MKBOOTIMG_COMMIT="{pin}"\nHIST_BOOT_B_BYTES=201326592\nHIST_SDA14_BYTES=235670663168\n',
            encoding="utf-8",
        )
        (bundle / "manifest.json").write_text(
            json.dumps({
                "kernel_release": krel,
                "mkbootimg_commit": pin,
                "boot_cmdline": "console=tty0 rw root=PARTLABEL=userdata rootwait",
                "ext4_raw_bytes": ext4_img.stat().st_size,
                "hardware_test": "NOT_TESTED",
                "device_write_authorized": False,
            }),
            encoding="utf-8",
        )
        rels = [
            "INSTALL-ONLY-DO-NOT-BOOT/boot-userdata-v2.img",
            "ubuntu-caihong-arm64.ext4.sparse.img.zst",
            "manifest.json",
            "sources.lock",
        ]
        (bundle / "SHA256SUMS").write_text(
            "\n".join(f"{vb.sha256_file(bundle / r)}  {r}" for r in rels) + "\n",
            encoding="utf-8",
        )

        old_path = os.environ.get("PATH", "")
        if not use_real_sparse:
            os.environ["PATH"] = f"{shim_dir}:{old_path}"
        try:
            with self.assertRaises(vb.VerificationError) as ctx:
                vb.main([
                    "--input", str(bundle),
                    "--report", str(self.root / "rep"),
                    "--sources-lock", str(bundle / "sources.lock"),
                    "--mkbootimg-dir", str(mk_dir),
                ])
            self.assertEqual(ctx.exception.code, "VERMAGIC_MISMATCH")
        finally:
            os.environ["PATH"] = old_path


if __name__ == "__main__":
    unittest.main()
