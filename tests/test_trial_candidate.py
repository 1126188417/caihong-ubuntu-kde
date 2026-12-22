"""Offline verification tests for standalone USB trial boot candidate & initramfs verifier."""
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts"))
import verify_trial_candidate as vtc  # noqa: E402


class TestTrialCandidateVerifier(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _make_valid_unpacked_initramfs(self, root: Path) -> None:
        for d in ("proc", "sys", "dev", "newroot", "run", "tmp", "bin", "sbin", "usr/bin", "usr/local/sbin"):
            (root / d).mkdir(parents=True, exist_ok=True)
        init_dst = root / "init"
        init_dst.write_text((REPO_ROOT / "trial-usb/initramfs-trial-usb-init.sh").read_text(encoding="utf-8"), encoding="utf-8")
        init_dst.chmod(0o755)
        guard_dst = root / "usr/local/sbin/trial_usb_guard.py"
        guard_dst.write_text((REPO_ROOT / "scripts/trial_usb_guard.py").read_text(encoding="utf-8"), encoding="utf-8")
        guard_dst.chmod(0o755)
        for b in ("bin/sh", "bin/mount", "bin/umount", "sbin/blkid", "sbin/switch_root", "usr/bin/python3"):
            bp = root / b
            bp.write_text("#!/bin/sh\n", encoding="utf-8")
            bp.chmod(0o755)

    def test_valid_unpacked_initramfs_passes(self):
        ir = self.root / "ir_ok"
        self._make_valid_unpacked_initramfs(ir)
        rep = vtc.verify_unpacked_initramfs(ir, require_userland_bins=True)
        self.assertTrue(rep["init_executable"])
        self.assertTrue(rep["ro_noload_before_audit_before_rw"])
        self.assertTrue(rep["writable_rescue_shell_absent"])

    def test_rejects_non_executable_init(self):
        ir = self.root / "ir_noexec"
        self._make_valid_unpacked_initramfs(ir)
        (ir / "init").chmod(0o644)
        with self.assertRaises(vtc.TrialCandidateError) as ctx:
            vtc.verify_unpacked_initramfs(ir, require_userland_bins=True)
        self.assertEqual(ctx.exception.code, "INIT_NOT_EXECUTABLE")

    def test_rejects_missing_runtime_dirs_or_bins(self):
        ir = self.root / "ir_nodir"
        self._make_valid_unpacked_initramfs(ir)
        (ir / "newroot").rmdir()
        with self.assertRaises(vtc.TrialCandidateError) as ctx:
            vtc.verify_unpacked_initramfs(ir, require_userland_bins=True)
        self.assertEqual(ctx.exception.code, "RUNTIME_DIRS_MISSING")

        ir2 = self.root / "ir_nobin"
        self._make_valid_unpacked_initramfs(ir2)
        (ir2 / "sbin/switch_root").unlink()
        with self.assertRaises(vtc.TrialCandidateError) as ctx:
            vtc.verify_unpacked_initramfs(ir2, require_userland_bins=True)
        self.assertEqual(ctx.exception.code, "INITRAMFS_BINS_MISSING")

    def test_rejects_install_boot_renamed_as_trial(self):
        td = self.root / "trial_dir"
        td.mkdir()
        inst = self.root / "boot-userdata-v2.img"
        inst.write_bytes(b"SAME_BYTES" * 100)
        (td / "boot-trial-usb-v2.img").write_bytes(b"SAME_BYTES" * 100)
        with self.assertRaises(vtc.TrialCandidateError) as ctx:
            vtc.verify_trial_boot_candidate(td, self.root, install_boot_img=inst)
        self.assertEqual(ctx.exception.code, "INSTALL_BOOT_RENAMED_AS_TRIAL")

    def test_build_script_syntax_valid(self):
        proc = subprocess.run(["bash", "-n", str(REPO_ROOT / "scripts/build-trial-initramfs.sh")], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)



    def test_r5_cmdline_uuid_validation_rejects_r4_missing_duplicate_invalid(self):
        valid_u = "11111111-2222-4333-8444-555555555555"
        ok = f"console=tty0 ro caihong.trial_usb=1 caihong.trial_uuid={valid_u} systemd.gpt_auto=0 rd.fstab=0"
        self.assertEqual(vtc.extract_cmdline_trial_uuid(ok), valid_u)

        r4_cmd = "console=tty0 ro caihong.trial_usb=1 systemd.gpt_auto=0 rd.fstab=0"
        with self.assertRaises(vtc.TrialCandidateError) as ctx:
            vtc.extract_cmdline_trial_uuid(r4_cmd)
        self.assertEqual(ctx.exception.code, "TRIAL_CMDLINE_MISSING_UUID")

        dup_cmd = f"{ok} caihong.trial_uuid={valid_u}"
        with self.assertRaises(vtc.TrialCandidateError) as ctx:
            vtc.extract_cmdline_trial_uuid(dup_cmd)
        self.assertEqual(ctx.exception.code, "TRIAL_CMDLINE_DUPLICATE_UUID")

        bad_cmd = "console=tty0 ro caihong.trial_usb=1 caihong.trial_uuid=bad-uuid systemd.gpt_auto=0 rd.fstab=0"
        with self.assertRaises(vtc.TrialCandidateError) as ctx:
            vtc.extract_cmdline_trial_uuid(bad_cmd)
        self.assertEqual(ctx.exception.code, "TRIAL_CMDLINE_INVALID_UUID")

    def test_r5_kernel_config_audit_detects_builtin_modular_and_blockers(self):
        kdir = self.root / "kref"
        kdir.mkdir()
        (kdir / "config").write_text(
            "CONFIG_BLK_DEV_INITRD=y\n"
            "CONFIG_RD_ZSTD=y\n"
            "CONFIG_USB=y\n"
            "CONFIG_USB_DWC3=y\n"
            "CONFIG_USB_DWC3_QCOM=y\n"
            "CONFIG_USB_XHCI_HCD=y\n"
            "CONFIG_USB_XHCI_PLATFORM=y\n"
            "CONFIG_PHY_QCOM_QMP_USB=y\n"
            "CONFIG_SCSI=y\n"
            "CONFIG_BLK_DEV_SD=y\n"
            "CONFIG_USB_STORAGE=m\n"
            "CONFIG_EXT4_FS=y\n",
            encoding="utf-8",
        )
        ir = self.root / "ir_cfg"
        (ir / "etc").mkdir(parents=True)
        (ir / "etc/trial-initramfs-modules.list").write_text("usb-storage\n", encoding="utf-8")
        rep = vtc.audit_kernel_early_boot_config(kdir, ir, "6.19.0-caihong-candidate")
        self.assertTrue(rep["audited"])
        self.assertEqual(rep["symbols"]["CONFIG_USB_STORAGE"], "m")
        self.assertEqual(rep["kernel_driver_blockers"], [])

        # Missing CONFIG_RD_ZSTD must surface as explicit blocker
        (kdir / "config").write_text("# CONFIG_RD_ZSTD is not set\nCONFIG_EXT4_FS=y\n", encoding="utf-8")
        rep2 = vtc.audit_kernel_early_boot_config(kdir, ir, "6.19.0-caihong-candidate")
        self.assertIn("CONFIG_RD_ZSTD=n", rep2["kernel_driver_blockers"])


if __name__ == "__main__":
    unittest.main()
