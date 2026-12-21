"""Tests exercising real production scripts/trial_usb_guard.py CLI & functions on fake sysfs/dev trees."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
GUARD_CLI = REPO_ROOT / "scripts/trial_usb_guard.py"
sys.path.insert(0, str(REPO_ROOT / "scripts"))
import trial_usb_guard as tug  # noqa: E402

TRIAL_UUID = "11111111-2222-3333-4444-555555555555"


class TestTrialUsbIsolationProduction(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.sysfs = self.root / "sys"
        (self.sysfs / "class/block").mkdir(parents=True)

        # Realistic USB controller sysfs path (deliberately named sda1 to prove we DO NOT rely on /dev/sda prefix!)
        self.usb_real = self.sysfs / "devices/platform/soc@0/a600000.usb/xhci-hcd.0.auto/usb2/2-1/2-1:1.0/host1/target1:0:0/1:0:0:0"
        self.usb_real.mkdir(parents=True)
        (self.usb_real / "uevent").write_text("DRIVER=sd\nID_BUS=usb\n", encoding="utf-8")
        (self.sysfs / "class/block/sda").mkdir()
        os.symlink(self.usb_real, self.sysfs / "class/block/sda/device")
        (self.sysfs / "class/block/sda1").mkdir()

        # Realistic internal SM8650 UFS controller sysfs path (deliberately named sdb14 to test non-sda internal disk)
        self.ufs_real = self.sysfs / "devices/platform/soc@0/1d84000.ufshc/host0/target0:0:0/0:0:0:0"
        self.ufs_real.mkdir(parents=True)
        (self.ufs_real / "uevent").write_text("DRIVER=sd\n", encoding="utf-8")
        (self.sysfs / "class/block/sdb").mkdir()
        os.symlink(self.ufs_real, self.sysfs / "class/block/sdb/device")
        (self.sysfs / "class/block/sdb14").mkdir()

        # Marker directories
        self.usb_probe = self.root / "probe_usb"
        self.usb_probe.mkdir()
        (self.usb_probe / tug.MARKER_FILENAME).write_text(
            f"TRIAL_UUID={TRIAL_UUID}\nISOLATED_FROM_INTERNAL_UFS=1\n", encoding="utf-8"
        )
        self.ufs_probe = self.root / "probe_ufs"
        self.ufs_probe.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def _run_cli(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, str(GUARD_CLI), *args],
            capture_output=True,
            text=True,
            check=False,
        )

    def test_usb_named_sda1_passes_by_sysfs_bus_topology(self):
        inv = self.root / "inv_ok.json"
        inv.write_text(
            json.dumps(
                [
                    {"dev_name": "sdb14", "uuid": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee", "partlabel": "userdata", "mount_probe_dir": str(self.ufs_probe)},
                    {"dev_name": "sda1", "uuid": TRIAL_UUID, "partlabel": "ubuntu-trial", "mount_probe_dir": str(self.usb_probe)},
                ]
            ),
            encoding="utf-8",
        )
        proc = self._run_cli("select", "--expected-uuid", TRIAL_UUID, "--inventory", str(inv), "--sysfs-root", str(self.sysfs))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = json.loads(proc.stdout)
        self.assertEqual(out["selected_device"], "/dev/sda1")
        self.assertEqual(out["transport"], "usb")
        self.assertFalse(out["internal_ufs_touched"])

    def test_internal_ufs_named_sdb14_rejected_even_with_matching_uuid_and_marker(self):
        # Put valid marker on internal UFS probe too; transport check MUST still reject it.
        (self.ufs_probe / tug.MARKER_FILENAME).write_text(
            f"TRIAL_UUID={TRIAL_UUID}\nISOLATED_FROM_INTERNAL_UFS=1\n", encoding="utf-8"
        )
        inv = self.root / "inv_ufs.json"
        inv.write_text(
            json.dumps(
                [{"dev_name": "sdb14", "uuid": TRIAL_UUID, "partlabel": "linuxroot", "mount_probe_dir": str(self.ufs_probe)}]
            ),
            encoding="utf-8",
        )
        proc = self._run_cli("select", "--expected-uuid", TRIAL_UUID, "--inventory", str(inv), "--sysfs-root", str(self.sysfs))
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("NON_USB_TRANSPORT", proc.stderr)

    def test_missing_uuid_refuses_fallback_to_userdata(self):
        inv = self.root / "inv_missing.json"
        inv.write_text(
            json.dumps(
                [{"dev_name": "sdb14", "uuid": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee", "partlabel": "userdata", "mount_probe_dir": str(self.ufs_probe)}]
            ),
            encoding="utf-8",
        )
        proc = self._run_cli("select", "--expected-uuid", TRIAL_UUID, "--inventory", str(inv), "--sysfs-root", str(self.sysfs))
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("UUID_NOT_FOUND", proc.stderr)

    def test_duplicate_uuid_rejected(self):
        inv = self.root / "inv_dup.json"
        inv.write_text(
            json.dumps(
                [
                    {"dev_name": "sda1", "uuid": TRIAL_UUID, "partlabel": "trial1", "mount_probe_dir": str(self.usb_probe)},
                    {"dev_name": "sdb14", "uuid": TRIAL_UUID, "partlabel": "trial2", "mount_probe_dir": str(self.ufs_probe)},
                ]
            ),
            encoding="utf-8",
        )
        proc = self._run_cli("select", "--expected-uuid", TRIAL_UUID, "--inventory", str(inv), "--sysfs-root", str(self.sysfs))
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("UUID_DUPLICATE", proc.stderr)

    def test_wrong_marker_rejected(self):
        (self.usb_probe / tug.MARKER_FILENAME).write_text("TRIAL_UUID=wrong-uuid\nISOLATED_FROM_INTERNAL_UFS=1\n", encoding="utf-8")
        inv = self.root / "inv_bad_marker.json"
        inv.write_text(
            json.dumps(
                [{"dev_name": "sda1", "uuid": TRIAL_UUID, "partlabel": "ubuntu-trial", "mount_probe_dir": str(self.usb_probe)}]
            ),
            encoding="utf-8",
        )
        proc = self._run_cli("select", "--expected-uuid", TRIAL_UUID, "--inventory", str(inv), "--sysfs-root", str(self.sysfs))
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("MARKER_UUID_MISMATCH", proc.stderr)

    def test_fstab_audit_rejects_userdata_raw_sdx_and_disk_swap(self):
        good_fstab = self.root / "fstab_good"
        good_fstab.write_text(f"UUID={TRIAL_UUID} / ext4 defaults,noatime 0 1\n", encoding="utf-8")
        proc_ok = self._run_cli("audit-fstab", "--expected-uuid", TRIAL_UUID, "--fstab", str(good_fstab))
        self.assertEqual(proc_ok.returncode, 0, proc_ok.stderr)

        bad_fstab = self.root / "fstab_bad"
        bad_fstab.write_text(
            f"UUID={TRIAL_UUID} / ext4 defaults 0 1\n"
            "PARTLABEL=userdata /mnt/arch ext4 defaults 0 2\n"
            "/dev/sda2 none swap sw 0 0\n",
            encoding="utf-8",
        )
        proc_bad = self._run_cli("audit-fstab", "--expected-uuid", TRIAL_UUID, "--fstab", str(bad_fstab))
        self.assertNotEqual(proc_bad.returncode, 0)
        self.assertIn("FSTAB_ISOLATION_VIOLATION", proc_bad.stderr)

    def test_automount_policy_audit(self):
        rfs = self.root / "rfs"
        (rfs / "etc/xdg").mkdir(parents=True)
        proc_missing = self._run_cli("audit-automount", "--rootfs", str(rfs))
        self.assertNotEqual(proc_missing.returncode, 0)

        (rfs / "etc/xdg/kded_device_automounterrc").write_text("[General]\nAutomountEnabled=false\n", encoding="utf-8")
        proc_ok = self._run_cli("audit-automount", "--rootfs", str(rfs))
        self.assertEqual(proc_ok.returncode, 0, proc_ok.stderr)


if __name__ == "__main__":
    unittest.main()
