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


def _build_standalone_bundle(bundle_dir: Path, tmp_work: Path, use_real_sparse: bool, use_real_zstd: bool) -> Path:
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
    else:
        sp = raw_ext4
    if use_real_zstd:
        subprocess.run(["zstd", "-q", "-1", "-f", str(sp), "-o", str(sparse_zst)], check=True)
    else:
        shutil.copy2(sp, sparse_zst)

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
        self.use_real_zstd = bool(shutil.which("zstd"))
        self.use_real_sparse = bool(shutil.which("img2simg") and shutil.which("simg2img"))
        self.shim_dir = self.root / "shim_bin"
        self.shim_dir.mkdir()
        if not self.use_real_zstd:
            (self.shim_dir / "zstd").write_text(
                "#!/usr/bin/env python3\nimport shutil, sys\n"
                "if '-t' in sys.argv: sys.exit(0)\n"
                "i = sys.argv.index('-o'); shutil.copy2(sys.argv[i-1], sys.argv[i+1])\n",
                encoding="utf-8",
            )
            (self.shim_dir / "zstd").chmod(0o755)
        if not self.use_real_sparse:
            (self.shim_dir / "simg2img").write_text(
                "#!/usr/bin/env python3\nimport shutil, sys\nshutil.copy2(sys.argv[1], sys.argv[2])\n",
                encoding="utf-8",
            )
            (self.shim_dir / "img2simg").write_text(
                "#!/usr/bin/env python3\nimport shutil, sys\nshutil.copy2(sys.argv[1], sys.argv[2])\n",
                encoding="utf-8",
            )
            for s in (self.shim_dir / "simg2img", self.shim_dir / "img2simg"):
                s.chmod(0o755)

        self.bundle = _build_standalone_bundle(
            self.root / "standalone_bundle", self.root / "work", self.use_real_sparse, self.use_real_zstd
        )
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
        if not (self.use_real_sparse and self.use_real_zstd):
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



    def _attach_paired_trial_artifacts(self, bundle_dir: Path, trial_uuid: str = "22222222-3333-4444-8555-666666666666") -> Path:
        """Attach a complete paired trial-usb/ directory + kernel-candidate.config to a standalone bundle."""
        tdir = bundle_dir / "trial-usb"
        tdir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO_ROOT / "scripts/verify_trial_candidate.py", bundle_dir / "verify_trial_candidate.py")
        shutil.copy2(REPO_ROOT / "scripts/trial_usb_guard.py", bundle_dir / "trial_usb_guard.py")
        (bundle_dir / "kernel-candidate.config").write_text(
            "CONFIG_BLK_DEV_INITRD=y\nCONFIG_RD_ZSTD=y\nCONFIG_USB=y\nCONFIG_USB_OTG=y\n"
            "CONFIG_USB_DWC3=y\nCONFIG_USB_DWC3_QCOM=y\nCONFIG_USB_DWC3_DUAL_ROLE=y\n"
            "CONFIG_USB_XHCI_HCD=y\nCONFIG_USB_XHCI_PLATFORM=y\nCONFIG_PHY_QCOM_QMP=y\n"
            "CONFIG_PHY_QCOM_QMP_COMBO=y\nCONFIG_PHY_SNPS_EUSB2=y\nCONFIG_PHY_QCOM_EUSB2_REPEATER=y\n"
            "CONFIG_SPMI=y\nCONFIG_SPMI_MSM_PMIC_ARB=y\nCONFIG_MFD_SPMI_PMIC=y\n"
            "CONFIG_REGULATOR_QCOM_SPMI=y\nCONFIG_REGULATOR_QCOM_RPMH=y\n"
            "CONFIG_SCSI=y\nCONFIG_BLK_DEV_SD=y\nCONFIG_USB_STORAGE=y\nCONFIG_EXT4_FS=y\n"
            "CONFIG_TYPEC=y\nCONFIG_TYPEC_UCSI=y\nCONFIG_UCSI_PMIC_GLINK=y\n"
            "CONFIG_QCOM_PMIC_GLINK=y\nCONFIG_RPMSG_QCOM_GLINK_SMEM=y\nCONFIG_QCOM_Q6V5_PAS=m\n",
            encoding="utf-8",
        )

        # Build minimal valid unpacked initramfs -> cpio.zst
        ir = self.root / f"trial_ir_{bundle_dir.name}"
        for d in ("proc", "sys", "dev", "newroot", "run", "tmp", "bin", "sbin", "usr/bin", "usr/local/sbin", "etc"):
            (ir / d).mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO_ROOT / "trial-usb/initramfs-trial-usb-init.sh", ir / "init")
        (ir / "init").chmod(0o755)
        shutil.copy2(REPO_ROOT / "scripts/trial_usb_guard.py", ir / "usr/local/sbin/trial_usb_guard.py")
        (ir / "usr/local/sbin/trial_usb_guard.py").chmod(0o755)
        for b in ("bin/sh", "bin/mount", "bin/umount", "sbin/blkid", "sbin/switch_root", "usr/bin/python3"):
            (ir / b).write_text("#!/bin/sh\n", encoding="utf-8")
            (ir / b).chmod(0o755)
        (ir / "etc/trial-initramfs-modules.list").write_text("", encoding="utf-8")

        cpio_raw = self.root / f"trial_{bundle_dir.name}.cpio"
        rel_list = subprocess.check_output(["find", ".", "-mindepth", "1"], cwd=str(ir), text=True)
        with cpio_raw.open("wb") as fh:
            subprocess.run(["cpio", "-o", "-H", "newc", "--quiet"], input=rel_list.encode(), stdout=fh, cwd=str(ir), check=True)
        cpio_zst = tdir / "initramfs-trial-usb.cpio.zst"
        subprocess.run(["zstd", "-q", "-1", "-f", str(cpio_raw), "-o", str(cpio_zst)], env=self._env_with_tools(), check=True)

        # Build trial ext4 image with matching UUID and all isolation policy files
        trfs = self.root / f"trial_rfs_{bundle_dir.name}"
        for d in ("sbin", "etc/systemd/system/multi-user.target.wants", "etc/systemd/system-generators", "etc/udev/rules.d", "etc/xdg",
                  "usr/local/sbin", "etc/sddm.conf.d", "usr/share/wayland-sessions", "lib/modules/" + KREL + "/kernel/drivers"):
            (trfs / d).mkdir(parents=True, exist_ok=True)
        (trfs / "sbin/init").write_text("#!/bin/sh\n", encoding="utf-8")
        (trfs / "sbin/init").chmod(0o755)
        os.symlink("/lib/systemd/system/graphical.target", trfs / "etc/systemd/system/default.target")
        (trfs / "etc/systemd/system/caihong-firstboot.service").write_text("[Unit]\n", encoding="utf-8")
        (trfs / "usr/local/sbin/caihong-firstboot-setup.sh").write_text("#!/bin/bash\n", encoding="utf-8")
        (trfs / "usr/local/sbin/caihong-firstboot-setup.sh").chmod(0o755)
        (trfs / "etc/sddm.conf.d/10-caihong-wayland.conf").write_text("[General]\nDisplayServer=wayland\n", encoding="utf-8")
        (trfs / "usr/share/wayland-sessions/plasma.desktop").write_text("[Desktop Entry]\n", encoding="utf-8")
        (trfs / "etc/fstab").write_text(
            f"UUID={trial_uuid} / ext4 errors=remount-ro,noatime 0 1\n", encoding="utf-8"
        )
        (trfs / ".caihong-ubuntu-trial-root").write_text(
            f"TRIAL_UUID={trial_uuid}\nISOLATED_FROM_INTERNAL_UFS=1\n", encoding="utf-8"
        )
        shutil.copy2(REPO_ROOT / "trial-usb/policy/etc/udev/rules.d/99-caihong-trial-hide-ufs.rules", trfs / "etc/udev/rules.d/99-caihong-trial-hide-ufs.rules")
        shutil.copy2(REPO_ROOT / "trial-usb/policy/etc/xdg/kded_device_automounterrc", trfs / "etc/xdg/kded_device_automounterrc")
        os.symlink("/dev/null", trfs / "etc/systemd/system/udisks2.service")
        os.symlink("/dev/null", trfs / "etc/systemd/system-generators/systemd-gpt-auto-generator")
        (trfs / "lib/modules" / KREL / "kernel/drivers/mod1.ko").write_bytes(b"\x7fELF\x00vermagic=" + KREL.encode() + b" SMP\x00")
        (trfs / "lib/modules" / KREL / "modules.dep").write_text("kernel/drivers/mod1.ko:\n", encoding="utf-8")

        mke2fs = vb.find_bin("mke2fs")
        t_raw = self.root / f"trial_{bundle_dir.name}.ext4"
        t_raw.write_bytes(b"\x00" * (16 * 1024 * 1024))
        subprocess.run([mke2fs, "-q", "-t", "ext4", "-b", "4096", "-U", trial_uuid, "-L", "caihong-trial", "-d", str(trfs), str(t_raw)], check=True)
        t_zst = tdir / "ubuntu-caihong-trial-usb-arm64.ext4.img.zst"
        subprocess.run(["zstd", "-q", "-1", "-f", str(t_raw), "-o", str(t_zst)], env=self._env_with_tools(), check=True)

        # Trial boot image (distinct bytes from install boot) + stub mkbootimg/unpack_bootimg that handles both install and trial
        (tdir / "boot-trial-usb-v2.img").write_bytes(b"ANDROID!TRIAL" + b"\x00" * 4083)
        (tdir / "trial-initramfs-manifest.json").write_text(
            json.dumps({
                "trial_uuid": trial_uuid,
                "kernel_release": KREL,
                "initramfs_sha256": ft.sha256_file(cpio_zst),
                "trial_rootfs_bytes": t_zst.stat().st_size,
                "trial_rootfs_sha256": ft.sha256_file(t_zst),
            }, indent=2) + "\n",
            encoding="utf-8",
        )

        # Update stub mkbootimg.py & unpack_bootimg.py so they faithfully serialize & inspect header v2 offsets
        (bundle_dir / "tools/mkbootimg/mkbootimg.py").write_text(
            "#!/usr/bin/env python3\nimport argparse, json, pathlib\n"
            "ap = argparse.ArgumentParser()\n"
            "for a in ('--header_version','--kernel','--ramdisk','--dtb','--cmdline','--pagesize','--base','--kernel_offset','--ramdisk_offset','--second_offset','--tags_offset','--dtb_offset','--board','--os_version','--os_patch_level','--output'):\n"
            "    ap.add_argument(a, default='')\n"
            "args = ap.parse_args()\n"
            "meta = json.dumps({'hv': args.header_version, 'ps': args.pagesize, 'k': args.kernel_offset, 'r': args.ramdisk_offset, 's': args.second_offset or '0x00f00000', 't': args.tags_offset, 'd': args.dtb_offset, 'cmd': args.cmdline}).encode()\n"
            "pathlib.Path(args.output).write_bytes(b'ANDROID!HDR2:' + str(len(meta)).encode() + b':' + meta + pathlib.Path(args.ramdisk).read_bytes())\n",
            encoding="utf-8",
        )
        (bundle_dir / "tools/mkbootimg/unpack_bootimg.py").write_text(
            f"#!/usr/bin/env python3\nimport argparse, json, pathlib, shutil\n"
            f"ap = argparse.ArgumentParser(); ap.add_argument('--boot_img'); ap.add_argument('--out')\n"
            f"a = ap.parse_args(); out = pathlib.Path(a.out); bi = pathlib.Path(a.boot_img)\n"
            f"k = bytearray(128); k[0x38:0x3C] = b'ARM\\x64'; (out/'kernel').write_bytes(bytes(k))\n"
            f"(out/'dtb').write_bytes(bytes.fromhex('d00dfeed0000006f0000003800000064000000280000001100000010000000000000000b0000002c0000000000000000000000000000000000000001000000000000000300000010000000006f6e65706c75732c636169686f6e67000000000200000009636f6d70617469626c6500'))\n"
            f"raw = bi.read_bytes()\n"
            f"if raw.startswith(b'ANDROID!HDR2:'):\n"
            f"    rest = raw[len(b'ANDROID!HDR2:'):]\n"
            f"    ln_s, tail = rest.split(b':', 1)\n"
            f"    mlen = int(ln_s)\n"
            f"    meta = json.loads(tail[:mlen].decode())\n"
            f"    (out/'ramdisk').write_bytes(tail[mlen:])\n"
            f"    print('kernel_size: 128')\n"
            f"    print('kernel load address:', meta['k'])\n"
            f"    print('ramdisk size:', (out/'ramdisk').stat().st_size)\n"
            f"    print('ramdisk load address:', meta['r'])\n"
            f"    print('second bootloader load address:', meta['s'])\n"
            f"    print('kernel tags load address:', meta['t'])\n"
            f"    print('page size:', meta['ps'])\n"
            f"    print('os version: None')\n"
            f"    print('os patch level: None')\n"
            f"    print('boot image header version:', meta['hv'])\n"
            f"    print('product name: ')\n"
            f"    print('command line args:', meta['cmd'])\n"
            f"    print('dtb size:', (out/'dtb').stat().st_size)\n"
            f"    print('dtb address:', meta['d'])\n"
            f"elif 'trial' in bi.name:\n"
            f"    shutil.copy2(bi.parent / 'initramfs-trial-usb.cpio.zst', out/'ramdisk')\n"
            f"    print('kernel_size: 128')\n"
            f"    print('kernel load address: 0x00008000')\n"
            f"    print('ramdisk size:', (out/'ramdisk').stat().st_size)\n"
            f"    print('ramdisk load address: 0x01000000')\n"
            f"    print('second bootloader load address: 0x00f00000')\n"
            f"    print('kernel tags load address: 0x00000100')\n"
            f"    print('page size: 4096')\n"
            f"    print('os version: None')\n"
            f"    print('os patch level: None')\n"
            f"    print('boot image header version: 2')\n"
            f"    print('product name: ')\n"
            f"    print('command line args: console=tty0 ro caihong.trial_usb=1 caihong.trial_uuid={trial_uuid} systemd.gpt_auto=0 rd.fstab=0')\n"
            f"    print('dtb size:', (out/'dtb').stat().st_size)\n"
            f"    print('dtb address: 0x0000000004000000')\n"
            f"else:\n"
            f"    print('boot image header version: 2')\n"
            f"    print('page size: 4096')\n"
            f"    print('ramdisk size: 0')\n"
            f"    print('command line args: console=tty0 rw root=PARTLABEL=userdata rootfstype=ext4 rootwait')\n",
            encoding="utf-8",
        )

        # Update manifest.json & SHA256SUMS
        man = json.loads((bundle_dir / "manifest.json").read_text(encoding="utf-8"))
        man["trial_uuid"] = trial_uuid
        man["trial_rootfs_raw_bytes"] = t_raw.stat().st_size
        (bundle_dir / "manifest.json").write_text(json.dumps(man, indent=2) + "\n", encoding="utf-8")
        hashed = [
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
        (bundle_dir / "SHA256SUMS").write_text(
            "\n".join(f"{ft.sha256_file(bundle_dir / r)}  {r}" for r in hashed) + "\n",
            encoding="utf-8",
        )
        return tdir

    def test_7_r6_dual_root_repack_valid_and_early_adsp_hook(self):
        """R6 Priority 3 Case 1: Valid strict dual-root repack + trial metadata round-trip + headroom + synthetic early-ADSP hook."""
        dual_bundle = self.root / "dual_bundle_ok"
        shutil.copytree(self.bundle, dual_bundle)
        self._attach_paired_trial_artifacts(dual_bundle)

        out_bundle = self.root / "dual_repacked_ok"
        proc = subprocess.run(
            [
                sys.executable,
                str(dual_bundle / "firmware_tool.py"),
                "--repack-bundle",
                "--strict",
                "--inject-early-adsp-fw",
                "--allow-limited-trial-verify",
                "--bundle", str(dual_bundle),
                "--source", str(self.fw_src),
                "--out", str(out_bundle),
                "--hashes", str(self.hashes_file),
            ],
            cwd=str(self.root),
            env=self._env_with_tools(),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
        rep = json.loads((out_bundle / "repack-verify-report.json").read_text(encoding="utf-8"))
        self.assertEqual(rep["repack_status"], "PASSED")
        self.assertTrue(rep["trial_rootfs_sync"]["synchronized"])
        self.assertTrue(rep["trial_rootfs_sync"]["metadata_roundtrip"]["passed"])
        self.assertTrue(rep["trial_rootfs_sync"]["early_adsp_firmware"]["staged"])
        self.assertIn(rep["post_trial_verify_scope"], ("STRICT_DELIVERY_PASSED", "LIMITED_LOCAL_INCOMPLETE"))
        new_man = json.loads((out_bundle / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(new_man["trial_rootfs_raw_bytes"], rep["trial_rootfs_sync"]["trial_rootfs_raw_bytes"])
        t_man = json.loads((out_bundle / "trial-usb/trial-initramfs-manifest.json").read_text(encoding="utf-8"))
        self.assertTrue(t_man["early_adsp_firmware_staged"])
        self.assertTrue(t_man["firmware_strict_ready"])
        self.assertFalse(t_man["dev_incomplete"])

    def test_8_r6_dual_root_repack_rejects_missing_required_firmware(self):
        """R6 Priority 3 Case 2: Strict dual-root repack rejects missing required firmware with exit 2."""
        dual_bundle = self.root / "dual_bundle_miss_fw"
        shutil.copytree(self.bundle, dual_bundle)
        self._attach_paired_trial_artifacts(dual_bundle)

        partial_fw = self.root / "partial_fw"
        shutil.copytree(self.fw_src, partial_fw)
        (partial_fw / "qcom/sm8650/Oneplus/caihong/adsp.mbn").unlink()

        out_bundle = self.root / "dual_repacked_miss_fw"
        proc = subprocess.run(
            [
                sys.executable,
                str(dual_bundle / "firmware_tool.py"),
                "--repack-bundle",
                "--strict",
                "--bundle", str(dual_bundle),
                "--allow-limited-trial-verify",
                "--source", str(partial_fw),
                "--out", str(out_bundle),
                "--hashes", str(self.hashes_file),
            ],
            cwd=str(self.root),
            env=self._env_with_tools(),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 2, f"Expected rc=2, got {proc.returncode}\nSTDERR:{proc.stderr}")
        self.assertIn("Strict firmware acceptance failed", proc.stderr)

    def test_9_r6_dual_root_repack_rejects_mismatched_trial_rootfs_uuid(self):
        """R6 Priority 3 Case 3: Dual-root repack rejects mismatched trial ext4 superblock UUID vs manifest."""
        dual_bundle = self.root / "dual_bundle_bad_uuid"
        shutil.copytree(self.bundle, dual_bundle)
        self._attach_paired_trial_artifacts(dual_bundle, trial_uuid="22222222-3333-4444-8555-666666666666")
        # Tamper manifest trial_uuid (and re-hash SHA256SUMS so pre-repack verify_trial_candidate catches it!)
        tman_p = dual_bundle / "trial-usb/trial-initramfs-manifest.json"
        tman = json.loads(tman_p.read_text(encoding="utf-8"))
        tman["trial_uuid"] = "99999999-8888-4777-8666-555555555555"
        tman_p.write_text(json.dumps(tman, indent=2) + "\n", encoding="utf-8")
        sums_lines = []
        for ln in (dual_bundle / "SHA256SUMS").read_text(encoding="utf-8").splitlines():
            if not ln.strip():
                continue
            rel = ln.split(None, 1)[1].strip()
            sums_lines.append(f"{ft.sha256_file(dual_bundle / rel)}  {rel}")
        (dual_bundle / "SHA256SUMS").write_text("\n".join(sums_lines) + "\n", encoding="utf-8")

        out_bundle = self.root / "dual_repacked_bad_uuid"
        proc = subprocess.run(
            [
                sys.executable,
                str(dual_bundle / "firmware_tool.py"),
                "--repack-bundle",
                "--strict",
                "--allow-limited-trial-verify",
                "--bundle", str(dual_bundle),
                "--source", str(self.fw_src),
                "--out", str(out_bundle),
                "--hashes", str(self.hashes_file),
            ],
            cwd=str(self.root),
            env=self._env_with_tools(),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("TRIAL_UUID_MISMATCH_MANIFEST", proc.stderr)

    def test_10_r6_dual_root_repack_rejects_corrupted_trial_metadata(self):
        """R6 Priority 3 Case 4: Trial ext4 metadata comparison rejects lost mode/symlink/marker/xattr."""
        before = {
            "/sbin/init": {"inode": 10, "type": "regular", "mode": "0755", "uid": 0, "gid": 0, "links": 1, "symlink_target": None, "xattrs": {}},
            "/etc/fstab": {"inode": 12, "type": "regular", "mode": "0644", "uid": 0, "gid": 0, "links": 1, "symlink_target": None, "xattrs": {}},
            "/etc/caihong-trial-usb.marker": {"inode": 13, "type": "regular", "mode": "0644", "uid": 0, "gid": 0, "links": 1, "symlink_target": None, "xattrs": {}},
            "/etc/systemd/system/default.target": {"inode": 14, "type": "symlink", "mode": "0777", "uid": 0, "gid": 0, "links": 1, "symlink_target": "/lib/systemd/system/graphical.target", "xattrs": {}},
        }
        after_bad = json.loads(json.dumps(before))
        after_bad["/etc/caihong-trial-usb.marker"]["mode"] = "0600"
        after_bad["/etc/systemd/system/default.target"]["symlink_target"] = "/lib/systemd/system/rescue.target"
        res = ft.compare_ext4_metadata(before, after_bad)
        self.assertFalse(res["passed"])
        fields = {d["field"] for d in res["diffs"]}
        self.assertIn("mode", fields)
        self.assertIn("symlink_target", fields)


    def test_11_r7_p0_boot_repack_preserves_exact_dtb_second_offsets_and_rejects_altered_dtb(self):
        """R7 P0: Early ADSP boot repack preserves dtb_addr=0x04000000 & second_load_addr=0x00f00000, refreshes all manifest fields, and rejects altered dtb_addr."""
        dual_bundle = self.root / "dual_r7_layout"
        shutil.copytree(self.bundle, dual_bundle)
        self._attach_paired_trial_artifacts(dual_bundle)

        out_bundle = self.root / "dual_r7_layout_out"
        proc = subprocess.run(
            [
                sys.executable, str(dual_bundle / "firmware_tool.py"),
                "--repack-bundle", "--strict", "--inject-early-adsp-fw", "--allow-limited-trial-verify",
                "--bundle", str(dual_bundle), "--source", str(self.fw_src),
                "--out", str(out_bundle), "--hashes", str(self.hashes_file),
            ],
            cwd=str(self.root), env=self._env_with_tools(), capture_output=True, text=True, check=False,
        )
        self.assertEqual(proc.returncode, 0, f"STDERR:\n{proc.stderr}")
        rep = json.loads((out_bundle / "repack-verify-report.json").read_text(encoding="utf-8"))
        blv = rep["trial_rootfs_sync"]["early_adsp_firmware"]["boot_layout_verification"]
        self.assertTrue(blv["preserved"])
        self.assertEqual(blv["field_comparison"]["dtb_addr"]["after"], "0x04000000")
        self.assertEqual(blv["field_comparison"]["second_load_addr"]["after"], "0x00f00000")

        # Verify ALL trial manifest fields refreshed
        tman = json.loads((out_bundle / "trial-usb/trial-initramfs-manifest.json").read_text(encoding="utf-8"))
        for k in ("boot_image_bytes", "boot_image_sha256", "initramfs_bytes", "initramfs_sha256", "trial_rootfs_raw_bytes", "trial_rootfs_bytes", "trial_rootfs_sha256"):
            self.assertIn(k, tman)
        self.assertEqual(tman["boot_image_sha256"], ft.sha256_file(out_bundle / "trial-usb/boot-trial-usb-v2.img"))
        self.assertEqual(tman["initramfs_sha256"], ft.sha256_file(out_bundle / "trial-usb/initramfs-trial-usb.cpio.zst"))

        # Negative: verify_boot_repack_preserved MUST reject altered dtb_addr=0x01f00000
        before = {"header_version": 2, "pagesize": 4096, "kernel_load_addr": "0x00008000", "ramdisk_load_addr": "0x01000000", "second_load_addr": "0x00f00000", "tags_load_addr": "0x00000100", "dtb_addr": "0x04000000", "os_version": None, "os_patch_level": None, "product_name": "", "cmdline": "ro", "kernel_bytes": 128, "kernel_sha256": "a", "dtb_bytes": 111, "dtb_sha256": "b"}
        bad_after = dict(before, dtb_addr="0x01f00000")
        with self.assertRaises(RuntimeError) as ctx:
            ft.verify_boot_repack_preserved(before, bad_after)
        self.assertIn("BOOT_LAYOUT_MISMATCH", str(ctx.exception))

    def test_12_r7_p1_repack_never_silently_downgrades_to_limited_local_without_explicit_flag(self):
        """R7 P1: firmware_tool.py MUST fail closed in strict mode if QEMU/AArch64 evidence is missing unless --allow-limited-trial-verify is explicitly requested."""
        dual_bundle = self.root / "dual_r7_no_downgrade"
        shutil.copytree(self.bundle, dual_bundle)
        self._attach_paired_trial_artifacts(dual_bundle)

        out_bundle = self.root / "dual_r7_no_downgrade_out"
        proc = subprocess.run(
            [
                sys.executable, str(dual_bundle / "firmware_tool.py"),
                "--repack-bundle", "--strict",
                "--bundle", str(dual_bundle), "--source", str(self.fw_src),
                "--out", str(out_bundle), "--hashes", str(self.hashes_file),
            ],
            cwd=str(self.root), env=self._env_with_tools(), capture_output=True, text=True, check=False,
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("STRICT_DELIVERY_EVIDENCE_MISSING", proc.stderr)


if __name__ == "__main__":
    unittest.main()
