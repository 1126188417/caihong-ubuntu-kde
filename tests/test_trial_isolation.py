"""Production tests for isolated external USB trial-root guard and real /init boot path.

R4 coverage:
- Priority 1.1: fstab strict allowlist rejects unauthorized 2nd physical UUID (/other, pass=0),
  duplicate '/', disk swap, raw /dev/sdX, and userdata, while accepting legitimate virtual FS.
- Priority 1.2: real KConfig/INI parser rejects commented-only AutomountEnabled=false with active
  AutomountEnabled=true, conflicting keys, and user overrides without [$i] lock; plus udev/udisks2
  UFS-hide rule and systemd-gpt-auto-generator mask audits.
- Priority 1.3 & 1.4 & Priority 3: executes REAL `trial-usb/initramfs-trial-usb-init.sh` entrypoint
  from start to finish in a disposable sandbox with command-logging shims recording EVERY blkid,
  mount, umount, and switch_root invocation across all 6 required scenarios:
    1. No USB attached -> fail-closed, zero internal UFS blkid/mount/write
    2. Conflicting/duplicate UUID -> fail-closed, zero mount
    3. Media hot-swap / device name reuse between ro,noload audit and rw mount -> fail-closed, zero rw mount
    4. Missing dependency -> fail-closed
    5. Unqualified rootfs config (unauthorized fstab UUID or commented automount) -> fail-closed under ro,noload, ZERO rw mount
    6. Valid isolated USB root (with delayed enumeration on attempt #2) -> sysfs-first skips internal UFS,
       mounts ro,noload first, audits, unmounts, re-verifies medium identity, mounts rw, moves /proc /sys /dev,
       and invokes switch_root with ZERO internal UFS probes/mounts/writes!
"""
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts"))
import trial_usb_guard as tug  # noqa: E402

VALID_UUID = "11111111-2222-3333-4444-555555555555"


def _make_fake_sysfs(root: Path, dev_name: str, bus: str, major_minor: str = "8:1", partname: str = "") -> Path:
    block = root / "class" / "block" / dev_name
    block.mkdir(parents=True, exist_ok=True)
    (block / "dev").write_text(f"{major_minor}\n", encoding="utf-8")
    if partname:
        (block / "uevent").write_text(f"DEVNAME={dev_name}\nPARTNAME={partname}\n", encoding="utf-8")
    if bus == "usb":
        target = root / "devices/platform/soc@0/a600000.usb/xhci-hcd.0.auto/usb2/2-1/2-1:1.0/host1/target1:0:0/1:0:0:0"
    elif bus == "ufs":
        target = root / "devices/platform/soc@0/1d84000.ufshc/host0/target0:0:0/0:0:0:0"
    else:
        target = root / "devices/virtual/unknown"
    target.mkdir(parents=True, exist_ok=True)
    link = block / "device"
    if link.exists() or link.is_symlink():
        link.unlink()
    os.symlink(target, link)
    return root


def _populate_valid_trial_rootfs(rfs: Path, uuid: str = VALID_UUID) -> None:
    (rfs / "etc/xdg").mkdir(parents=True, exist_ok=True)
    (rfs / "etc/udev/rules.d").mkdir(parents=True, exist_ok=True)
    (rfs / "etc/systemd/system-generators").mkdir(parents=True, exist_ok=True)
    (rfs / "etc/systemd/system").mkdir(parents=True, exist_ok=True)
    (rfs / "sbin").mkdir(parents=True, exist_ok=True)
    (rfs / "sbin/init").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    (rfs / "sbin/init").chmod(0o755)

    (rfs / "etc/fstab").write_text(
        f"UUID={uuid} / ext4 defaults,noatime 0 1\n"
        "proc /proc proc defaults 0 0\n"
        "tmpfs /tmp tmpfs defaults,nosuid,nodev 0 0\n"
        "/dev/zram0 none swap sw 0 0\n",
        encoding="utf-8",
    )
    (rfs / "etc/xdg/kded_device_automounterrc").write_text(
        "[General][$i]\nAutomountEnabled=false\nAutomountOnLogin=false\nAutomountOnPlugin=false\n",
        encoding="utf-8",
    )
    (rfs / "etc/udev/rules.d/99-caihong-trial-hide-ufs.rules").write_text(
        'SUBSYSTEM=="block", DEVPATH=="*ufshc*", ENV{UDISKS_IGNORE}="1", ENV{UDISKS_AUTO}="0"\n',
        encoding="utf-8",
    )
    gen = rfs / "etc/systemd/system-generators/systemd-gpt-auto-generator"
    if gen.exists() or gen.is_symlink():
        gen.unlink()
    os.symlink("/dev/null", gen)
    (rfs / tug.MARKER_FILENAME).write_text(
        f"TRIAL_UUID={uuid}\nISOLATED_FROM_INTERNAL_UFS=1\n",
        encoding="utf-8",
    )


class TestTrialUSBIsolation(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.sysfs = self.root / "sys"

    def tearDown(self):
        self.tmp.cleanup()

    def _write_marker(self, folder: Path, uuid: str, isolated: str = "1") -> Path:
        folder.mkdir(parents=True, exist_ok=True)
        (folder / tug.MARKER_FILENAME).write_text(
            f"TRIAL_UUID={uuid}\nISOLATED_FROM_INTERNAL_UFS={isolated}\n",
            encoding="utf-8",
        )
        return folder

    # --- Existing R2/R3 unit tests preserved ---

    def test_usb_named_sda1_passes_by_sysfs_bus_topology(self):
        _make_fake_sysfs(self.sysfs, "sda1", "usb", "8:1")
        probe = self._write_marker(self.root / "probe_usb", VALID_UUID)
        res = tug.select_isolated_usb_root(
            VALID_UUID,
            [{"dev_name": "sda1", "uuid": VALID_UUID, "partlabel": "ubuntu-trial", "mount_probe_dir": str(probe)}],
            self.sysfs,
        )
        self.assertEqual(res["selected_device"], "/dev/sda1")
        self.assertEqual(res["transport"], "usb")

    def test_internal_ufs_named_sdb14_rejected_even_with_matching_uuid_and_marker(self):
        _make_fake_sysfs(self.sysfs, "sdb14", "ufs", "8:30")
        probe = self._write_marker(self.root / "probe_ufs", VALID_UUID)
        with self.assertRaises(tug.TrialIsolationError) as ctx:
            tug.select_isolated_usb_root(
                VALID_UUID,
                [{"dev_name": "sdb14", "uuid": VALID_UUID, "partlabel": "arch-root", "mount_probe_dir": str(probe)}],
                self.sysfs,
            )
        self.assertEqual(ctx.exception.code, "NON_USB_TRANSPORT")

    def test_duplicate_uuid_rejected(self):
        _make_fake_sysfs(self.sysfs, "sda1", "usb", "8:1")
        _make_fake_sysfs(self.sysfs, "sdb1", "usb", "8:17")
        probe = self._write_marker(self.root / "probe_dup", VALID_UUID)
        with self.assertRaises(tug.TrialIsolationError) as ctx:
            tug.select_isolated_usb_root(
                VALID_UUID,
                [
                    {"dev_name": "sda1", "uuid": VALID_UUID, "partlabel": "t1", "mount_probe_dir": str(probe)},
                    {"dev_name": "sdb1", "uuid": VALID_UUID, "partlabel": "t2", "mount_probe_dir": str(probe)},
                ],
                self.sysfs,
            )
        self.assertEqual(ctx.exception.code, "UUID_DUPLICATE")

    def test_missing_uuid_refuses_fallback_to_userdata(self):
        _make_fake_sysfs(self.sysfs, "sda14", "ufs", "8:14")
        with self.assertRaises(tug.TrialIsolationError) as ctx:
            tug.select_isolated_usb_root(
                VALID_UUID,
                [{"dev_name": "sda14", "uuid": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee", "partlabel": "userdata", "mount_probe_dir": str(self.root)}],
                self.sysfs,
            )
        self.assertEqual(ctx.exception.code, "UUID_NOT_FOUND")

    def test_wrong_marker_rejected(self):
        _make_fake_sysfs(self.sysfs, "sda1", "usb", "8:1")
        probe = self._write_marker(self.root / "probe_bad", "99999999-9999-9999-9999-999999999999")
        with self.assertRaises(tug.TrialIsolationError) as ctx:
            tug.select_isolated_usb_root(
                VALID_UUID,
                [{"dev_name": "sda1", "uuid": VALID_UUID, "partlabel": "ubuntu-trial", "mount_probe_dir": str(probe)}],
                self.sysfs,
            )
        self.assertEqual(ctx.exception.code, "MARKER_UUID_MISMATCH")

    # --- R4 Priority 1.1: fstab strict allowlist ---

    def test_r4_fstab_rejects_unauthorized_second_uuid_on_other_mount(self):
        """R3 review repro: unauthorized 2nd physical UUID at /other with pass=0 MUST FAIL."""
        bad_fstab = (
            f"UUID={VALID_UUID} / ext4 defaults,noatime 0 1\n"
            "UUID=99999999-8888-7777-6666-555555555555 /other ext4 defaults 0 0\n"
        )
        with self.assertRaises(tug.TrialIsolationError) as ctx:
            tug.audit_trial_fstab(bad_fstab, VALID_UUID)
        self.assertEqual(ctx.exception.code, "FSTAB_ISOLATION_VIOLATION")

    def test_r4_fstab_rejects_duplicate_root_disk_swap_and_userdata(self):
        good = (
            f"UUID={VALID_UUID} / ext4 defaults,noatime 0 1\n"
            "proc /proc proc defaults 0 0\n"
            "tmpfs /tmp tmpfs defaults,nosuid,nodev 0 0\n"
            "/dev/zram0 none swap sw 0 0\n"
        )
        res = tug.audit_trial_fstab(good, VALID_UUID)
        self.assertTrue(res["fstab_audited"])

        for bad in (
            f"UUID={VALID_UUID} / ext4 defaults 0 1\nUUID={VALID_UUID} / ext4 defaults 0 1\n",
            f"UUID={VALID_UUID} / ext4 defaults 0 1\nPARTLABEL=userdata /mnt/arch ext4 defaults 0 0\n",
            f"UUID={VALID_UUID} / ext4 defaults 0 1\n/dev/sda14 /mnt/raw ext4 defaults 0 0\n",
            f"UUID={VALID_UUID} / ext4 defaults 0 1\nUUID=aaaa-bbbb none swap sw 0 0\n",
        ):
            with self.assertRaises(tug.TrialIsolationError) as ctx:
                tug.audit_trial_fstab(bad, VALID_UUID)
            self.assertEqual(ctx.exception.code, "FSTAB_ISOLATION_VIOLATION")

    # --- R4 Priority 1.2: Real KConfig/INI automount parser + non-desktop policies ---

    def test_r4_automount_rejects_commented_disable_with_active_enable(self):
        """R3 review repro: commented '# AutomountEnabled=false' + active 'AutomountEnabled=true' MUST FAIL."""
        rfs = self.root / "rfs_commented"
        (rfs / "etc/xdg").mkdir(parents=True)
        (rfs / "etc/xdg/kded_device_automounterrc").write_text(
            "[General]\n# AutomountEnabled=false\nAutomountEnabled=true\n",
            encoding="utf-8",
        )
        with self.assertRaises(tug.TrialIsolationError) as ctx:
            tug.audit_automount_policy(rfs)
        self.assertEqual(ctx.exception.code, "AUTOMOUNT_NOT_DISABLED")

    def test_r4_automount_rejects_conflicting_keys_and_user_override(self):
        rfs = self.root / "rfs_conflict"
        (rfs / "etc/xdg").mkdir(parents=True)
        (rfs / "etc/xdg/kded_device_automounterrc").write_text(
            "[General]\nAutomountEnabled=false\nAutomountEnabled=true\n",
            encoding="utf-8",
        )
        with self.assertRaises(tug.TrialIsolationError) as ctx:
            tug.audit_automount_policy(rfs)
        self.assertEqual(ctx.exception.code, "AUTOMOUNT_CONFIG_CONFLICT")

        # User override without [$i] lock must fail
        rfs2 = self.root / "rfs_override"
        (rfs2 / "etc/xdg").mkdir(parents=True)
        (rfs2 / "home/alice/.config").mkdir(parents=True)
        (rfs2 / "etc/xdg/kded_device_automounterrc").write_text("[General]\nAutomountEnabled=false\n", encoding="utf-8")
        (rfs2 / "home/alice/.config/kded_device_automounterrc").write_text("[General]\nAutomountEnabled=true\n", encoding="utf-8")
        with self.assertRaises(tug.TrialIsolationError) as ctx:
            tug.audit_automount_policy(rfs2)
        self.assertEqual(ctx.exception.code, "AUTOMOUNT_USER_OVERRIDE")

        # With [$i] lock on system config, user override cannot enable automount
        (rfs2 / "etc/xdg/kded_device_automounterrc").write_text("[General][$i]\nAutomountEnabled=false\n", encoding="utf-8")
        res = tug.audit_automount_policy(rfs2)
        self.assertTrue(res["automount_disabled"])
        self.assertTrue(res["immutable_lock"])

    def test_r4_full_rootfs_audit_enforces_udev_and_systemd_isolation(self):
        rfs = self.root / "rfs_full"
        _populate_valid_trial_rootfs(rfs)
        res = tug.audit_trial_rootfs_policies(rfs, VALID_UUID)
        self.assertTrue(res["trial_rootfs_isolated"])

        # Missing udev UFS rule must fail even when KDE config is valid
        (rfs / "etc/udev/rules.d/99-caihong-trial-hide-ufs.rules").unlink()
        with self.assertRaises(tug.TrialIsolationError) as ctx:
            tug.audit_trial_rootfs_policies(rfs, VALID_UUID)
        self.assertEqual(ctx.exception.code, "UDEV_UFS_RULE_MISSING")

        # Restore udev rule, unmask systemd-gpt-auto-generator -> must fail
        (rfs / "etc/udev/rules.d/99-caihong-trial-hide-ufs.rules").write_text(
            'SUBSYSTEM=="block", DEVPATH=="*ufshc*", ENV{UDISKS_IGNORE}="1"\n', encoding="utf-8"
        )
        (rfs / "etc/systemd/system-generators/systemd-gpt-auto-generator").unlink()
        with self.assertRaises(tug.TrialIsolationError) as ctx:
            tug.audit_trial_rootfs_policies(rfs, VALID_UUID)
        self.assertEqual(ctx.exception.code, "SYSTEMD_GPT_GENERATOR_UNMASKED")

    # --- R4 Priority 1.4: Sysfs-first enumeration never probes internal UFS with blkid ---

    def test_r4_sysfs_first_skips_internal_ufs_from_blkid_and_mount(self):
        _make_fake_sysfs(self.sysfs, "sda14", "ufs", "8:14", partname="userdata")
        _make_fake_sysfs(self.sysfs, "sdb1", "usb", "8:17", partname="ubuntu-trial")
        blkid_log = self.root / "blkid.log"
        mount_log = self.root / "mount.log"

        blkid_shim = self.root / "blkid_shim.py"
        blkid_shim.write_text(
            "#!/usr/bin/env python3\nimport sys\n"
            f"open({str(blkid_log)!r}, 'a').write(' '.join(sys.argv[1:]) + '\\n')\n"
            f"print('DEVNAME=/dev/sdb1\\nUUID={VALID_UUID}\\nPARTLABEL=ubuntu-trial\\nTYPE=ext4\\n')\n",
            encoding="utf-8",
        )
        blkid_shim.chmod(0o755)

        mount_shim = self.root / "mount_shim.py"
        mount_shim.write_text(
            "#!/usr/bin/env python3\nimport pathlib, sys\n"
            f"open({str(mount_log)!r}, 'a').write(' '.join(sys.argv[1:]) + '\\n')\n"
            "mnt = pathlib.Path(sys.argv[-1])\n"
            f"(mnt / {tug.MARKER_FILENAME!r}).write_text('TRIAL_UUID={VALID_UUID}\\nISOLATED_FROM_INTERNAL_UFS=1\\n')\n",
            encoding="utf-8",
        )
        mount_shim.chmod(0o755)
        umount_shim = self.root / "umount_shim.py"
        umount_shim.write_text("#!/usr/bin/env python3\n", encoding="utf-8")
        umount_shim.chmod(0o755)

        res = tug.enumerate_and_select_usb_root(
            expected_uuid=VALID_UUID,
            sysfs_root=self.sysfs,
            dev_root=self.root / "dev",
            blkid_cmd=[sys.executable, str(blkid_shim)],
            mount_cmd=[sys.executable, str(mount_shim), "-o", "ro,noload,nosuid,nodev,noexec"],
            umount_cmd=[sys.executable, str(umount_shim)],
        )
        self.assertEqual(res["selected_device"], str(self.root / "dev/sdb1"))
        self.assertEqual(res["usb_devices_probed"], ["sdb1"])
        self.assertEqual(res["internal_devices_skipped"], ["sda14"])
        self.assertFalse(res["internal_ufs_blkid_probed"])
        self.assertFalse(res["internal_ufs_mounted"])
        self.assertNotIn("sda14", blkid_log.read_text(encoding="utf-8"))
        self.assertIn("ro,noload", mount_log.read_text(encoding="utf-8"))

    # --- R4 Priority 3: Real /init entrypoint execution across all 6 required scenarios ---

    def _run_real_init_scenario(self, scenario: str, cmdline_override: str = "", rootfs_mutator=None):
        """Execute REAL trial-usb/initramfs-trial-usb-init.sh in a disposable sandbox with full syscall logging."""
        sim = Path(tempfile.mkdtemp(dir=self.root, prefix=f"sim_{scenario}_"))
        proc_dir = sim / "proc"
        sys_dir = sim / "sys"
        dev_dir = sim / "dev"
        newroot = sim / "newroot"
        bin_dir = sim / "bin"
        for d in (proc_dir, sys_dir / "class/block", dev_dir, bin_dir):
            d.mkdir(parents=True, exist_ok=True)

        # Always attach internal UFS sda14 (Arch userdata) to prove ZERO touch/mount/write
        _make_fake_sysfs(sys_dir, "sda14", "ufs", "8:14", partname="userdata")
        cmd_val = cmdline_override if cmdline_override else (
            f"console=tty0 ro caihong.trial_usb=1 caihong.trial_uuid={VALID_UUID} systemd.gpt_auto=0 rd.fstab=0"
        )
        (proc_dir / "cmdline").write_text(cmd_val + "\n", encoding="utf-8")

        event_log = sim / "events.log"
        attempt_file = sim / "attempt.txt"
        _populate_valid_trial_rootfs(usb_backing := sim / "usb_rootfs_content")
        if rootfs_mutator is not None:
            rootfs_mutator(usb_backing)

        if scenario == "valid_delayed_usb":
            # USB appears on attempt #2 (delayed enumeration)
            pass
        elif scenario == "no_usb":
            pass
        elif scenario == "duplicate_uuid":
            _make_fake_sysfs(sys_dir, "sdb1", "usb", "8:17", partname="trial-a")
            _make_fake_sysfs(sys_dir, "sdc1", "usb", "8:33", partname="trial-b")
        elif scenario == "hot_swap_reuse":
            _make_fake_sysfs(sys_dir, "sdb1", "usb", "8:17", partname="ubuntu-trial")
        elif scenario == "bad_rootfs_config":
            _make_fake_sysfs(sys_dir, "sdb1", "usb", "8:17", partname="ubuntu-trial")
            (usb_backing / "etc/fstab").write_text(
                f"UUID={VALID_UUID} / ext4 defaults 0 1\nUUID=deadbeef-0000 /other ext4 defaults 0 0\n",
                encoding="utf-8",
            )
        elif scenario in ("missing_dep", "custom_usb_present"):
            _make_fake_sysfs(sys_dir, "sdb1", "usb", "8:17", partname="ubuntu-trial")

        # Shim blkid
        blkid_bin = bin_dir / "blkid"
        blkid_bin.write_text(
            f"#!/usr/bin/env python3\n"
            f"import pathlib, sys\n"
            f"open({str(event_log)!r}, 'a').write('BLKID ' + ' '.join(sys.argv[1:]) + '\\n')\n"
            f"scenario = {scenario!r}\n"
            f"att_p = pathlib.Path({str(attempt_file)!r})\n"
            f"att = int(att_p.read_text()) + 1 if att_p.exists() else 1\n"
            f"att_p.write_text(str(att))\n"
            f"if scenario == 'duplicate_uuid':\n"
            f"    print('DEVNAME=/dev/sdb1\\nUUID={VALID_UUID}\\nPARTLABEL=trial-a\\nTYPE=ext4\\n')\n"
            f"    print('DEVNAME=/dev/sdc1\\nUUID={VALID_UUID}\\nPARTLABEL=trial-b\\nTYPE=ext4\\n')\n"
            f"elif scenario in ('valid_delayed_usb', 'hot_swap_reuse', 'bad_rootfs_config', 'custom_usb_present'):\n"
            f"    print('DEVNAME=/dev/sdb1\\nUUID={VALID_UUID}\\nPARTLABEL=ubuntu-trial\\nTYPE=ext4\\n')\n",
            encoding="utf-8",
        )
        blkid_bin.chmod(0o755)

        # Shim mount (simulates ro,noload mount by copying usb_backing; in hot_swap_reuse changes major:minor on umount!)
        mount_bin = bin_dir / "mount"
        mount_bin.write_text(
            f"#!/usr/bin/env python3\n"
            f"import pathlib, shutil, sys\n"
            f"open({str(event_log)!r}, 'a').write('MOUNT ' + ' '.join(sys.argv[1:]) + '\\n')\n"
            f"if '--move' in sys.argv:\n"
            f"    sys.exit(0)\n"
            f"target = pathlib.Path(sys.argv[-1])\n"
            f"if target.exists():\n"
            f"    shutil.rmtree(target)\n"
            f"shutil.copytree({str(usb_backing)!r}, target, symlinks=True)\n",
            encoding="utf-8",
        )
        mount_bin.chmod(0o755)

        umount_bin = bin_dir / "umount"
        umount_bin.write_text(
            f"#!/usr/bin/env python3\n"
            f"import pathlib, shutil, sys\n"
            f"open({str(event_log)!r}, 'a').write('UMOUNT ' + ' '.join(sys.argv[1:]) + '\\n')\n"
            f"target = pathlib.Path(sys.argv[-1])\n"
            f"if {scenario!r} == 'hot_swap_reuse' and target == pathlib.Path({str(newroot)!r}):\n"
            f"    # Simulate unplug + replug of a different device reusing /dev/sdb1 (major:minor changed!)\n"
            f"    pathlib.Path({str(sys_dir / 'class/block/sdb1/dev')!r}).write_text('8:99\\n')\n"
            f"if target.exists() and target == pathlib.Path({str(newroot)!r}):\n"
            f"    shutil.rmtree(target)\n"
            f"    target.mkdir(parents=True, exist_ok=True)\n",
            encoding="utf-8",
        )
        umount_bin.chmod(0o755)

        switch_root_bin = bin_dir / "switch_root"
        if scenario != "missing_dep":
            switch_root_bin.write_text(
                f"#!/usr/bin/env python3\n"
                f"import sys\n"
                f"open({str(event_log)!r}, 'a').write('SWITCH_ROOT ' + ' '.join(sys.argv[1:]) + '\\n')\n"
                f"sys.exit(0)\n",
                encoding="utf-8",
            )
            switch_root_bin.chmod(0o755)

        # In valid_delayed_usb, create sdb1 via a small sleep shim on 1st sleep!
        sleep_shim = bin_dir / "sleep"
        sleep_shim.write_text(
            f"#!/usr/bin/env python3\n"
            f"import os, pathlib\n"
            f"if {scenario!r} == 'valid_delayed_usb':\n"
            f"    blk = pathlib.Path({str(sys_dir / 'class/block/sdb1')!r})\n"
            f"    blk.mkdir(parents=True, exist_ok=True)\n"
            f"    (blk / 'dev').write_text('8:17\\n')\n"
            f"    tgt = pathlib.Path({str(sys_dir / 'devices/platform/soc@0/a600000.usb/xhci-hcd.0.auto/usb2/2-1')!r})\n"
            f"    tgt.mkdir(parents=True, exist_ok=True)\n"
            f"    if not (blk / 'device').exists():\n"
            f"        os.symlink(tgt, blk / 'device')\n",
            encoding="utf-8",
        )
        sleep_shim.chmod(0o755)

        env = os.environ.copy()
        env.update({
            "TRIAL_PATH": f"{bin_dir}:{os.environ.get('PATH', '/usr/bin:/bin')}",
            "TRIAL_PROC_ROOT": str(proc_dir),
            "TRIAL_SYSFS_ROOT": str(sys_dir),
            "TRIAL_DEV_ROOT": str(dev_dir),
            "TRIAL_NEWROOT": str(newroot),
            "TRIAL_GUARD_BIN": str(REPO_ROOT / "scripts/trial_usb_guard.py"),
            "TRIAL_PYTHON_BIN": sys.executable,
            "TRIAL_BLKID_CMD": str(blkid_bin),
            "TRIAL_MOUNT_CMD": str(mount_bin),
            "TRIAL_UMOUNT_CMD": str(umount_bin),
            "TRIAL_SWITCH_ROOT_CMD": str(switch_root_bin) if scenario != "missing_dep" else "/nonexistent/switch_root",
            "TRIAL_MAX_WAIT": "3",
            "TRIAL_SLEEP_SECS": "0",
            "TRIAL_TEST_MODE": "1",
            "TRIAL_ERR_LOG": str(sim / "guard.err"),
        })
        proc = subprocess.run(
            ["/bin/sh", str(REPO_ROOT / "trial-usb/initramfs-trial-usb-init.sh")],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        events = event_log.read_text(encoding="utf-8").splitlines() if event_log.exists() else []
        return proc, events

    def test_r4_real_init_1_no_usb_fails_closed_zero_ufs_touch(self):
        proc, events = self._run_real_init_scenario("no_usb")
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("FAIL-CLOSED [USB_NOT_FOUND]", proc.stderr)
        self.assertEqual(events, [])  # ZERO blkid, ZERO mount on internal UFS!

    def test_r4_real_init_2_duplicate_uuid_fails_closed_zero_mount(self):
        proc, events = self._run_real_init_scenario("duplicate_uuid")
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("FAIL-CLOSED [ISOLATION_REJECTED]", proc.stderr)
        self.assertFalse(any(e.startswith("MOUNT") for e in events))
        self.assertFalse(any("sda14" in e for e in events))

    def test_r4_real_init_3_hot_swap_device_reuse_blocks_rw_mount(self):
        proc, events = self._run_real_init_scenario("hot_swap_reuse")
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("FAIL-CLOSED [MEDIUM_IDENTITY_CHANGED]", proc.stderr)
        self.assertTrue(any("ro,noload" in e for e in events))
        self.assertFalse(any("rw,noatime" in e for e in events))
        self.assertFalse(any(e.startswith("SWITCH_ROOT") for e in events))

    def test_r4_real_init_4_missing_dependency_fails_closed(self):
        proc, events = self._run_real_init_scenario("missing_dep")
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("FAIL-CLOSED [MISSING_DEPENDENCY]", proc.stderr)
        self.assertEqual(events, [])

    def test_r4_real_init_5_unqualified_rootfs_fails_under_ro_noload_zero_rw(self):
        proc, events = self._run_real_init_scenario("bad_rootfs_config")
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("FAIL-CLOSED [ROOTFS_AUDIT_FAILED]", proc.stderr)
        self.assertTrue(any("ro,noload" in e for e in events))
        self.assertFalse(any("rw,noatime" in e for e in events))
        self.assertFalse(any(e.startswith("SWITCH_ROOT") for e in events))

    def test_r4_real_init_6_valid_delayed_usb_completes_switch_root_zero_ufs_touch(self):
        proc, events = self._run_real_init_scenario("valid_delayed_usb")
        self.assertEqual(proc.returncode, 0, f"STDERR:\n{proc.stderr}\nEVENTS:\n{events}")
        # Verify internal UFS sda14 was NEVER probed by blkid or mounted
        self.assertFalse(any("sda14" in e for e in events))
        # Verify strict order: ro,noload mount -> umount -> rw,noatime mount -> mount --move -> switch_root
        ro_idx = next(i for i, e in enumerate(events) if e.startswith("MOUNT -o ro,noload,nosuid,nodev "))
        rw_idx = next(i for i, e in enumerate(events) if e.startswith("MOUNT -o rw,noatime "))
        sw_idx = next(i for i, e in enumerate(events) if e.startswith("SWITCH_ROOT "))
        self.assertLess(ro_idx, rw_idx)
        self.assertLess(rw_idx, sw_idx)
        self.assertTrue(any(e.startswith("MOUNT --move ") for e in events[rw_idx:sw_idx]))



    # --- R5 Mandatory Failure Regressions ---

    def test_r5_exact_r4_cmdline_missing_uuid_fails_zero_calls(self):
        r4_cmdline = "console=tty0 ro caihong.trial_usb=1 systemd.gpt_auto=0 rd.fstab=0"
        proc, events = self._run_real_init_scenario("custom_usb_present", cmdline_override=r4_cmdline)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("FAIL-CLOSED [MISSING_TRIAL_UUID]", proc.stderr)
        self.assertEqual(events, [])

    def test_r5_duplicate_and_malformed_uuid_in_cmdline_rejected_zero_calls(self):
        dup_cmd = (
            f"console=tty0 ro caihong.trial_usb=1 caihong.trial_uuid={VALID_UUID} "
            f"caihong.trial_uuid=99999999-8888-7777-6666-555555555555 systemd.gpt_auto=0 rd.fstab=0"
        )
        proc, events = self._run_real_init_scenario("custom_usb_present", cmdline_override=dup_cmd)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("FAIL-CLOSED [DUPLICATE_TRIAL_UUID_PARAM]", proc.stderr)
        self.assertEqual(events, [])

        bad_cmd = "console=tty0 ro caihong.trial_usb=1 caihong.trial_uuid=not-a-valid-uuid systemd.gpt_auto=0 rd.fstab=0"
        proc2, events2 = self._run_real_init_scenario("custom_usb_present", cmdline_override=bad_cmd)
        self.assertNotEqual(proc2.returncode, 0)
        self.assertIn("FAIL-CLOSED [INVALID_TRIAL_UUID]", proc2.stderr)
        self.assertEqual(events2, [])

    def test_r5_mismatched_uuid_cmdline_vs_usb_rejected_zero_rw(self):
        other_uuid = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
        cmd = f"console=tty0 ro caihong.trial_usb=1 caihong.trial_uuid={other_uuid} systemd.gpt_auto=0 rd.fstab=0"
        proc, events = self._run_real_init_scenario("custom_usb_present", cmdline_override=cmd)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("FAIL-CLOSED [USB_NOT_FOUND]", proc.stderr)
        self.assertFalse(any("rw,noatime" in e for e in events))
        self.assertFalse(any("sda14" in e for e in events))

    def test_r5_bad_marker_or_missing_policy_or_automount_enabled_rejected_zero_rw(self):
        def _bad_marker(rfs: Path):
            (rfs / tug.MARKER_FILENAME).write_text(f"TRIAL_UUID={VALID_UUID}\nISOLATED_FROM_INTERNAL_UFS=0\n", encoding="utf-8")

        def _missing_udev(rfs: Path):
            (rfs / "etc/udev/rules.d/99-caihong-trial-hide-ufs.rules").unlink()

        def _automount_on(rfs: Path):
            (rfs / "etc/xdg/kded_device_automounterrc").write_text(
                "# AutomountEnabled=false\n[General]\nAutomountEnabled=true\n", encoding="utf-8"
            )

        for mutator in (_bad_marker, _missing_udev, _automount_on):
            proc, events = self._run_real_init_scenario("custom_usb_present", rootfs_mutator=mutator)
            self.assertNotEqual(proc.returncode, 0)
            self.assertFalse(any("rw,noatime" in e for e in events))
            self.assertFalse(any(e.startswith("SWITCH_ROOT") for e in events))
            self.assertFalse(any("sda14" in e for e in events))

    def test_r5_sbin_init_symlink_confined_to_rootfs(self):
        rfs = self.root / "rfs_init_link"
        _populate_valid_trial_rootfs(rfs)
        # Replace /sbin/init with an absolute symlink -> /lib/systemd/systemd (Ubuntu merged-usr style)
        (rfs / "sbin/init").unlink()
        (rfs / "lib/systemd").mkdir(parents=True, exist_ok=True)
        (rfs / "lib/systemd/systemd").write_text("#!/bin/sh\n", encoding="utf-8")
        (rfs / "lib/systemd/systemd").chmod(0o755)
        os.symlink("/lib/systemd/systemd", rfs / "sbin/init")
        res = tug.audit_trial_rootfs_policies(rfs, VALID_UUID)
        self.assertTrue(res["sbin_init"]["sbin_init_verified"])
        self.assertEqual(res["sbin_init"]["resolved_in_rootfs"], "/lib/systemd/systemd")

        # Broken target must fail
        (rfs / "lib/systemd/systemd").unlink()
        with self.assertRaises(tug.TrialIsolationError) as ctx:
            tug.audit_trial_rootfs_policies(rfs, VALID_UUID)
        self.assertEqual(ctx.exception.code, "MISSING_SBIN_INIT")



    def test_r6_init_early_module_loading_branches_via_shims(self):
        """R6 Priority 1: /init Step 2b MUST fail closed on missing modprobe, missing modules.dep, or modprobe error (no TEST_MODE bypass)."""
        krel = "6.19.0-caihong-candidate"
        proc_root = self.root / "r6_proc"
        proc_root.mkdir()
        (proc_root / "cmdline").write_text(
            f"console=tty0 ro caihong.trial_usb=1 caihong.trial_uuid={VALID_UUID} systemd.gpt_auto=0 rd.fstab=0\n",
            encoding="utf-8",
        )
        shim = self.root / "r6_mod_shim"
        shim.mkdir()
        log_f = self.root / "r6_mod_log.txt"
        for name in ("mount", "umount", "blkid", "switch_root", "sleep"):
            f = shim / name
            f.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            f.chmod(0o755)

        no_mp_bin = self.root / "r6_no_modprobe_bin"
        no_mp_bin.mkdir()
        for util in ("sh", "uname", "tr", "grep", "sed", "awk", "cat", "head", "mkdir", "rm", "cp", "ls", "printf", "python3"):
            real = shutil.which(util)
            if real:
                os.symlink(real, no_mp_bin / util)

        mod_list = self.root / "r6_mods.list"
        mod_base = self.root / "r6_lib_modules"
        mod_base.mkdir()
        sys_root = self.root / "r6_sys"
        (sys_root / "block").mkdir(parents=True)
        dev_root = self.root / "r6_dev"
        dev_root.mkdir()
        newroot = self.root / "r6_newroot"
        newroot.mkdir()
        err_log = self.root / "r6_err.log"

        def _run_init(path_str: str):
            env = {
                "PATH": path_str,
                "TRIAL_PATH": path_str,
                "TRIAL_TEST_MODE": "1",
                "TRIAL_PROC_ROOT": str(proc_root),
                "TRIAL_SYSFS_ROOT": str(sys_root),
                "TRIAL_DEV_ROOT": str(dev_root),
                "TRIAL_NEWROOT": str(newroot),
                "TRIAL_GUARD_BIN": str(REPO_ROOT / "scripts/trial_usb_guard.py"),
                "TRIAL_MODULES_LIST": str(mod_list),
                "TRIAL_MODULES_ROOT": str(mod_base),
                "TRIAL_KREL": krel,
                "TRIAL_MAX_WAIT": "1",
                "TRIAL_SLEEP_SECS": "0",
                "TRIAL_ERR_LOG": str(err_log),
            }
            return subprocess.run(
                ["/bin/sh", str(REPO_ROOT / "trial-usb/initramfs-trial-usb-init.sh")],
                env=env, capture_output=True, text=True, check=False, timeout=10,
            )

        # Branch A: Empty modules list -> skips Step 2b cleanly and proceeds to USB_NOT_FOUND
        mod_list.write_text("# comment only\n\n", encoding="utf-8")
        pa = _run_init(f"{shim}:{no_mp_bin}")
        self.assertNotEqual(pa.returncode, 0)
        self.assertIn("FAIL-CLOSED [USB_NOT_FOUND]", pa.stderr)

        # Branch B: Listed module + missing modprobe -> FAIL-CLOSED [MODPROBE_MISSING]
        mod_list.write_text("phy-qcom-qmp-usb\n", encoding="utf-8")
        pb = _run_init(f"{shim}:{no_mp_bin}")
        self.assertNotEqual(pb.returncode, 0)
        self.assertIn("FAIL-CLOSED [MODPROBE_MISSING]", pb.stderr)

        # Branch C: modprobe shim present + missing modules.dep -> FAIL-CLOSED [MODULES_DEP_MISSING]
        mp_shim = shim / "modprobe"
        mp_shim.write_text(
            f"#!/bin/sh\necho \"MODPROBE $*\" >> {str(log_f)!r}\nexit 0\n",
            encoding="utf-8",
        )
        mp_shim.chmod(0o755)
        pc = _run_init(f"{shim}:{no_mp_bin}")
        self.assertNotEqual(pc.returncode, 0)
        self.assertIn("FAIL-CLOSED [MODULES_DEP_MISSING]", pc.stderr)

        # Branch D: modules.dep present + modprobe returns non-zero -> FAIL-CLOSED [MODULE_LOAD_FAILED]
        (mod_base / krel).mkdir(parents=True, exist_ok=True)
        (mod_base / krel / "modules.dep").write_text("kernel/drivers/phy/phy-qcom-qmp-usb.ko:\n", encoding="utf-8")
        mp_shim.write_text(
            f"#!/bin/sh\necho \"MODPROBE_FAIL $*\" >> {str(log_f)!r}\nexit 1\n",
            encoding="utf-8",
        )
        pd = _run_init(f"{shim}:{no_mp_bin}")
        self.assertNotEqual(pd.returncode, 0)
        self.assertIn("FAIL-CLOSED [MODULE_LOAD_FAILED]", pd.stderr)

        # Branch E: modules.dep present + modprobe succeeds -> invokes modprobe phy-qcom-qmp-usb and proceeds to Step 3
        log_f.write_text("", encoding="utf-8")
        mp_shim.write_text(
            f"#!/bin/sh\necho \"MODPROBE_OK $*\" >> {str(log_f)!r}\nexit 0\n",
            encoding="utf-8",
        )
        pe = _run_init(f"{shim}:{no_mp_bin}")
        self.assertIn("MODPROBE_OK phy-qcom-qmp-usb", log_f.read_text(encoding="utf-8"))
        self.assertIn("FAIL-CLOSED [USB_NOT_FOUND]", pe.stderr)

    def test_r7_p0_init_reads_proc_osrelease_without_krel_override_or_host_path(self):
        """R7 P0: /init resolves kernel release from /proc/sys/kernel/osrelease with NO TRIAL_KREL and isolated PATH (no host uname)."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            proc_d = root / "proc"
            (proc_d / "sys/kernel").mkdir(parents=True)
            krel = "7.3.0-caihong-candidate-r7test"
            (proc_d / "sys/kernel/osrelease").write_text(krel + "\n", encoding="utf-8")
            (proc_d / "cmdline").write_text(
                "console=tty0 ro caihong.trial_usb=1 caihong.trial_uuid=aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee\n",
                encoding="utf-8",
            )
            mod_root = root / "lib/modules"
            (mod_root / krel).mkdir(parents=True)
            (mod_root / krel / "modules.dep").write_text("kernel/drivers/remoteproc/qcom_q6v5_pas.ko:\n", encoding="utf-8")
            mod_list = root / "etc/trial-initramfs-modules.list"
            mod_list.parent.mkdir(parents=True)
            mod_list.write_text("qcom_q6v5_pas\n", encoding="utf-8")

            # Minimal isolated bin dir WITHOUT uname!
            iso_bin = root / "iso_bin"
            iso_bin.mkdir()
            for tool in ("sh", "awk", "grep", "cat", "mkdir", "sleep"):
                src = shutil.which(tool)
                if src:
                    os.symlink(src, iso_bin / tool)
            modprobe_log = root / "modprobe.log"
            mp_shim = iso_bin / "modprobe"
            mp_shim.write_text(f"#!/bin/sh\necho \"MODPROBE $*\" >> {modprobe_log}\nexit 0\n", encoding="utf-8")
            mp_shim.chmod(0o755)
            # Dummy stubs for blkid/mount/umount/switch_root/python3 (we expect USB_NOT_FOUND AFTER modprobe succeeds!)
            for stub in ("blkid", "mount", "umount", "switch_root"):
                s = iso_bin / stub
                s.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
                s.chmod(0o755)
            os.symlink(sys.executable, iso_bin / "python3")

            env = {
                "PATH": str(iso_bin),
                "TRIAL_PATH": str(iso_bin),
                "TRIAL_TEST_MODE": "1",
                "TRIAL_PROC_ROOT": str(proc_d),
                "TRIAL_SYSFS_ROOT": str(root / "sys"),
                "TRIAL_DEV_ROOT": str(root / "dev"),
                "TRIAL_NEWROOT": str(root / "newroot"),
                "TRIAL_GUARD_BIN": str(REPO_ROOT / "scripts/trial_usb_guard.py"),
                "TRIAL_MODULES_LIST": str(mod_list),
                "TRIAL_MODULES_ROOT": str(mod_root),
                "TRIAL_MAX_WAIT": "1",
                "TRIAL_SLEEP_SECS": "0",
                "TRIAL_ERR_LOG": str(root / "err.log"),
            }
            # Deliberately NO TRIAL_KREL and NO uname in PATH!
            proc = subprocess.run(
                [str(iso_bin / "sh"), str(REPO_ROOT / "trial-usb/initramfs-trial-usb-init.sh")],
                env=env, capture_output=True, text=True, check=False,
            )
            self.assertNotIn("MODULES_DEP_MISSING", proc.stderr)
            self.assertIn("USB_NOT_FOUND", proc.stderr)
            self.assertTrue(modprobe_log.is_file())
            self.assertIn("MODPROBE qcom_q6v5_pas", modprobe_log.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
