"""Tests exercising real production scripts/trial_usb_guard.py CLI & initramfs candidate on fake sysfs/dev/mount trees."""
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
GUARD_CLI = REPO_ROOT / "scripts/trial_usb_guard.py"
INITRAMFS_SCRIPT = REPO_ROOT / "trial-usb/initramfs-trial-usb-init.sh"
sys.path.insert(0, str(REPO_ROOT / "scripts"))
import trial_usb_guard as tug  # noqa: E402

TRIAL_UUID = "11111111-2222-3333-4444-555555555555"


class TestTrialUsbIsolationProduction(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.sysfs = self.root / "sys"
        self.dev_root = self.root / "dev"
        self.dev_root.mkdir()
        (self.sysfs / "class/block").mkdir(parents=True)

        # Realistic USB controller sysfs path (deliberately named sda1 to prove we DO NOT rely on /dev/sda prefix!)
        self.usb_real = self.sysfs / "devices/platform/soc@0/a600000.usb/xhci-hcd.0.auto/usb2/2-1/2-1:1.0/host1/target1:0:0/1:0:0:0"
        self.usb_real.mkdir(parents=True)
        (self.usb_real / "uevent").write_text("DRIVER=sd\nID_BUS=usb\n", encoding="utf-8")
        (self.sysfs / "class/block/sda").mkdir()
        os.symlink(self.usb_real, self.sysfs / "class/block/sda/device")
        (self.sysfs / "class/block/sda1").mkdir()

        # Realistic internal SM8650 UFS controller sysfs path (deliberately named sdb14)
        self.ufs_real = self.sysfs / "devices/platform/soc@0/1d84000.ufshc/host0/target0:0:0/0:0:0:0"
        self.ufs_real.mkdir(parents=True)
        (self.ufs_real / "uevent").write_text("DRIVER=sd\n", encoding="utf-8")
        (self.sysfs / "class/block/sdb").mkdir()
        os.symlink(self.ufs_real, self.sysfs / "class/block/sdb/device")
        (self.sysfs / "class/block/sdb14").mkdir()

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

    def _make_fake_cmds(self, blkid_text: str, mount_map: dict[str, Path], mount_log: Path):
        fake_blkid = self.root / "fake_blkid.sh"
        blkid_data = self.root / "blkid.txt"
        blkid_data.write_text(blkid_text, encoding="utf-8")
        fake_blkid.write_text(f"#!/bin/sh\ncat \"{blkid_data}\"\n", encoding="utf-8")
        fake_blkid.chmod(0o755)

        map_file = self.root / "mount_map.json"
        map_file.write_text(json.dumps({k: str(v) for k, v in mount_map.items()}), encoding="utf-8")
        fake_mount = self.root / "fake_mount.py"
        fake_mount.write_text(
            "#!/usr/bin/env python3\nimport json, pathlib, shutil, sys\n"
            f"log = pathlib.Path({str(mount_log)!r})\n"
            "dev, mnt = sys.argv[-2], pathlib.Path(sys.argv[-1])\n"
            "with log.open('a') as f: f.write(f'MOUNT:{dev}\\n')\n"
            f"mp = json.loads(pathlib.Path({str(map_file)!r}).read_text())\n"
            "if dev not in mp: sys.exit(1)\n"
            "src = pathlib.Path(mp[dev])\n"
            "for item in src.iterdir():\n"
            "    dst = mnt / item.name\n"
            "    if item.is_file(): shutil.copy2(item, dst)\n",
            encoding="utf-8",
        )
        fake_mount.chmod(0o755)

        fake_umount = self.root / "fake_umount.sh"
        fake_umount.write_text(f"#!/bin/sh\necho \"UMOUNT:$1\" >> \"{mount_log}\"\nexit 0\n", encoding="utf-8")
        fake_umount.chmod(0o755)
        return str(fake_blkid), str(fake_mount), str(fake_umount)

    def test_usb_named_sda1_passes_by_sysfs_bus_topology(self):
        inv = self.root / "inv_ok.json"
        inv.write_text(
            json.dumps([
                {"dev_name": "sdb14", "uuid": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee", "partlabel": "userdata", "mount_probe_dir": str(self.ufs_probe)},
                {"dev_name": "sda1", "uuid": TRIAL_UUID, "partlabel": "ubuntu-trial", "mount_probe_dir": str(self.usb_probe)},
            ]),
            encoding="utf-8",
        )
        proc = self._run_cli("select", "--expected-uuid", TRIAL_UUID, "--inventory", str(inv), "--sysfs-root", str(self.sysfs))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = json.loads(proc.stdout)
        self.assertEqual(out["selected_device"], "/dev/sda1")
        self.assertEqual(out["transport"], "usb")
        self.assertFalse(out["internal_ufs_touched"])

    def test_internal_ufs_named_sdb14_rejected_even_with_matching_uuid_and_marker(self):
        (self.ufs_probe / tug.MARKER_FILENAME).write_text(
            f"TRIAL_UUID={TRIAL_UUID}\nISOLATED_FROM_INTERNAL_UFS=1\n", encoding="utf-8"
        )
        inv = self.root / "inv_ufs.json"
        inv.write_text(
            json.dumps([{"dev_name": "sdb14", "uuid": TRIAL_UUID, "partlabel": "linuxroot", "mount_probe_dir": str(self.ufs_probe)}]),
            encoding="utf-8",
        )
        proc = self._run_cli("select", "--expected-uuid", TRIAL_UUID, "--inventory", str(inv), "--sysfs-root", str(self.sysfs))
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("NON_USB_TRANSPORT", proc.stderr)

    def test_missing_uuid_refuses_fallback_to_userdata(self):
        inv = self.root / "inv_missing.json"
        inv.write_text(
            json.dumps([{"dev_name": "sdb14", "uuid": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee", "partlabel": "userdata", "mount_probe_dir": str(self.ufs_probe)}]),
            encoding="utf-8",
        )
        proc = self._run_cli("select", "--expected-uuid", TRIAL_UUID, "--inventory", str(inv), "--sysfs-root", str(self.sysfs))
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("UUID_NOT_FOUND", proc.stderr)

    def test_duplicate_uuid_rejected(self):
        inv = self.root / "inv_dup.json"
        inv.write_text(
            json.dumps([
                {"dev_name": "sda1", "uuid": TRIAL_UUID, "partlabel": "trial1", "mount_probe_dir": str(self.usb_probe)},
                {"dev_name": "sdb14", "uuid": TRIAL_UUID, "partlabel": "trial2", "mount_probe_dir": str(self.ufs_probe)},
            ]),
            encoding="utf-8",
        )
        proc = self._run_cli("select", "--expected-uuid", TRIAL_UUID, "--inventory", str(inv), "--sysfs-root", str(self.sysfs))
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("UUID_DUPLICATE", proc.stderr)

    def test_wrong_marker_rejected(self):
        (self.usb_probe / tug.MARKER_FILENAME).write_text("TRIAL_UUID=wrong-uuid\nISOLATED_FROM_INTERNAL_UFS=1\n", encoding="utf-8")
        inv = self.root / "inv_bad_marker.json"
        inv.write_text(
            json.dumps([{"dev_name": "sda1", "uuid": TRIAL_UUID, "partlabel": "ubuntu-trial", "mount_probe_dir": str(self.usb_probe)}]),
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

    # --- R3 tests: real sysfs/blkid enumeration + device-bound marker mount ---

    def test_r3_enumerate_select_binds_marker_mount_to_exact_usb_device(self):
        blkid_out = (
            "DEVNAME=/dev/sdb14\nUUID=aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee\nPARTLABEL=userdata\nTYPE=ext4\n\n"
            f"DEVNAME=/dev/sda1\nUUID={TRIAL_UUID}\nPARTLABEL=ubuntu-trial\nTYPE=ext4\n"
        )
        mount_log = self.root / "mnt_ok.log"
        dev_sda1 = str(self.dev_root / "sda1")
        f_blkid, f_mount, f_umount = self._make_fake_cmds(blkid_out, {dev_sda1: self.usb_probe}, mount_log)

        proc = self._run_cli(
            "enumerate-select",
            "--expected-uuid", TRIAL_UUID,
            "--sysfs-root", str(self.sysfs),
            "--dev-root", str(self.dev_root),
            "--blkid-cmd", f_blkid,
            "--mount-cmd", f_mount,
            "--umount-cmd", f_umount,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = json.loads(proc.stdout)
        self.assertEqual(out["selected_device"], dev_sda1)
        self.assertTrue(out["marker_bound_to_device"])
        self.assertFalse(out["fallback_allowed"])
        log_lines = mount_log.read_text(encoding="utf-8").splitlines()
        self.assertIn(f"MOUNT:{dev_sda1}", log_lines)
        self.assertTrue(any(ln.startswith("UMOUNT:") for ln in log_lines))

    def test_r3_enumerate_select_rejects_duplicate_uuid_across_usb_and_ufs_without_mounting(self):
        blkid_out = (
            f"DEVNAME=/dev/sdb14\nUUID={TRIAL_UUID}\nPARTLABEL=arch\nTYPE=ext4\n\n"
            f"DEVNAME=/dev/sda1\nUUID={TRIAL_UUID}\nPARTLABEL=ubuntu-trial\nTYPE=ext4\n"
        )
        mount_log = self.root / "mnt_dup.log"
        f_blkid, f_mount, f_umount = self._make_fake_cmds(blkid_out, {}, mount_log)
        proc = self._run_cli(
            "enumerate-select",
            "--expected-uuid", TRIAL_UUID,
            "--sysfs-root", str(self.sysfs),
            "--dev-root", str(self.dev_root),
            "--blkid-cmd", f_blkid,
            "--mount-cmd", f_mount,
            "--umount-cmd", f_umount,
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("UUID_DUPLICATE", proc.stderr)
        self.assertFalse(mount_log.exists())

    def test_r3_enumerate_select_rejects_internal_ufs_without_ever_mounting_it(self):
        blkid_out = f"DEVNAME=/dev/sdb14\nUUID={TRIAL_UUID}\nPARTLABEL=linuxroot\nTYPE=ext4\n"
        mount_log = self.root / "mnt_ufs.log"
        f_blkid, f_mount, f_umount = self._make_fake_cmds(blkid_out, {}, mount_log)
        proc = self._run_cli(
            "enumerate-select",
            "--expected-uuid", TRIAL_UUID,
            "--sysfs-root", str(self.sysfs),
            "--dev-root", str(self.dev_root),
            "--blkid-cmd", f_blkid,
            "--mount-cmd", f_mount,
            "--umount-cmd", f_umount,
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("NON_USB_TRANSPORT", proc.stderr)
        self.assertFalse(mount_log.exists())

    def test_r3_initramfs_candidate_script_syntax_and_fail_closed_invariants(self):
        self.assertTrue(INITRAMFS_SCRIPT.is_file())
        proc = subprocess.run(["sh", "-n", str(INITRAMFS_SCRIPT)], capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        text = INITRAMFS_SCRIPT.read_text(encoding="utf-8")
        self.assertIn("OFFLINE_AUDIT_CANDIDATE_NOT_BOOT_TESTED", text)
        self.assertIn("enumerate-select", text)
        self.assertIn("audit-fstab", text)
        self.assertIn("audit-automount", text)
        self.assertIn("root=PARTLABEL=userdata", text)


if __name__ == "__main__":
    unittest.main()
