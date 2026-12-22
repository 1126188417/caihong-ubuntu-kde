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


if __name__ == "__main__":
    unittest.main()
