"""Negative & positive verification tests exercising real scripts/verify_bundle.py code."""
import json
import os
import struct
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import verify_bundle as vb  # noqa: E402


def _make_minimal_arm64_kernel() -> bytes:
    buf = bytearray(128)
    buf[0x38:0x3C] = b"ARM\x64"
    return bytes(buf)


def _make_minimal_fdt(compat: str) -> bytes:
    # Minimal blob starting with FDT magic 0xd00dfeed and containing NUL-terminated compatible
    header = struct.pack(">I", 0xD00DFEED) + b"\x00" * 36
    return header + compat.encode("ascii") + b"\x00"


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
        # Valid exact token
        vb.verify_cmdline_root_token("console=tty0 rw root=PARTLABEL=userdata rootfstype=ext4 rootwait")

        # Substring attack: userdata2 must be rejected
        with self.assertRaises(vb.VerificationError) as ctx:
            vb.verify_cmdline_root_token("console=tty0 root=PARTLABEL=userdata2 rw")
        self.assertEqual(ctx.exception.code, "CMDLINE_ROOT_INVALID")

        # Duplicate root= token must be rejected
        with self.assertRaises(vb.VerificationError) as ctx:
            vb.verify_cmdline_root_token("root=PARTLABEL=userdata root=/dev/sda1 rw")
        self.assertEqual(ctx.exception.code, "CMDLINE_ROOT_INVALID")

        # Missing root= must be rejected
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
        (rfs / "sbin").mkdir(parents=True)
        (rfs / "sbin/init").write_text("init", encoding="utf-8")
        (rfs / "etc/systemd/system/multi-user.target.wants").mkdir(parents=True)
        os.symlink("/lib/systemd/system/graphical.target", rfs / "etc/systemd/system/default.target")
        (rfs / "etc/sddm.conf.d").mkdir(parents=True)
        (rfs / "etc/sddm.conf.d/10-caihong-wayland.conf").write_text("[General]\nDisplayServer=wayland\n", encoding="utf-8")
        (rfs / "usr/share/wayland-sessions").mkdir(parents=True)
        (rfs / "usr/share/wayland-sessions/plasma.desktop").write_text("[Desktop Entry]\n", encoding="utf-8")
        krel = "6.18.0-caihong-candidate"
        mod_dir = rfs / "lib/modules" / krel / "kernel/drivers"
        mod_dir.mkdir(parents=True)
        (rfs / "lib/modules" / krel / "modules.dep").write_text("kernel/drivers/test.ko:\n", encoding="utf-8")
        (mod_dir / "test.ko").write_bytes(b"\x7fELF\x00vermagic=" + krel.encode() + b" SMP\x00")

        # Missing firstboot unit -> must fail
        with self.assertRaises(vb.VerificationError) as ctx:
            vb.verify_rootfs_tree_dir(rfs, krel)
        self.assertEqual(ctx.exception.code, "FIRSTBOOT_MISSING")

        # Add firstboot wiring -> must pass
        (rfs / "etc/systemd/system/caihong-firstboot.service").write_text("[Unit]\n", encoding="utf-8")
        os.symlink(
            "/etc/systemd/system/caihong-firstboot.service",
            rfs / "etc/systemd/system/multi-user.target.wants/caihong-firstboot.service",
        )
        (rfs / "usr/local/sbin").mkdir(parents=True)
        (rfs / "usr/local/sbin/caihong-firstboot-setup.sh").write_text("#!/bin/bash\n", encoding="utf-8")
        res = vb.verify_rootfs_tree_dir(rfs, krel)
        self.assertEqual(res["sample_vermagic"], f"{krel} SMP")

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


if __name__ == "__main__":
    unittest.main()
