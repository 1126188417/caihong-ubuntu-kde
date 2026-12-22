"""Offline verification tests for standalone USB trial boot candidate & initramfs verifier (R4-R6)."""
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Tuple
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts"))
import verify_trial_candidate as vtc  # noqa: E402


VALID_SM8650_CONFIG = (
    "CONFIG_BLK_DEV_INITRD=y\n"
    "CONFIG_RD_ZSTD=y\n"
    "CONFIG_USB=y\n"
    "CONFIG_USB_OTG=y\n"
    "CONFIG_USB_DWC3=y\n"
    "CONFIG_USB_DWC3_QCOM=y\n"
    "CONFIG_USB_DWC3_DUAL_ROLE=y\n"
    "CONFIG_USB_XHCI_HCD=y\n"
    "CONFIG_USB_XHCI_PLATFORM=y\n"
    "CONFIG_PHY_QCOM_QMP=y\n"
    "CONFIG_PHY_QCOM_QMP_COMBO=y\n"
    "CONFIG_PHY_QCOM_QMP_USB=m\n"
    "CONFIG_PHY_SNPS_EUSB2=y\n"
    "CONFIG_PHY_QCOM_EUSB2_REPEATER=y\n"
    "CONFIG_SPMI=y\n"
    "CONFIG_SPMI_MSM_PMIC_ARB=y\n"
    "CONFIG_MFD_SPMI_PMIC=y\n"
    "CONFIG_REGULATOR_QCOM_SPMI=y\n"
    "CONFIG_REGULATOR_QCOM_RPMH=y\n"
    "CONFIG_SCSI=y\n"
    "CONFIG_BLK_DEV_SD=y\n"
    "CONFIG_USB_STORAGE=y\n"
    "CONFIG_EXT4_FS=y\n"
    "CONFIG_TYPEC=y\n"
    "CONFIG_TYPEC_UCSI=y\n"
    "CONFIG_UCSI_PMIC_GLINK=y\n"
    "CONFIG_QCOM_PMIC_GLINK=y\n"
    "CONFIG_RPMSG_QCOM_GLINK_SMEM=y\n"
    "CONFIG_QCOM_Q6V5_PAS=m\n"
)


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

    def _make_fake_trial_dir(self, tdir: Path, krel: str = "6.19.0-caihong-candidate") -> Tuple[Path, Path, str]:
        tdir.mkdir(parents=True, exist_ok=True)
        uuid = "11111111-2222-4333-8444-555555555555"
        ir = self.root / f"ir_src_{tdir.name}"
        self._make_valid_unpacked_initramfs(ir)
        (ir / "etc").mkdir(parents=True, exist_ok=True)
        (ir / "etc/trial-initramfs-modules.list").write_text("", encoding="utf-8")

        cpio_raw = self.root / f"{tdir.name}.cpio"
        rel_list = subprocess.check_output(["find", ".", "-mindepth", "1"], cwd=str(ir), text=True)
        with cpio_raw.open("wb") as fh:
            subprocess.run(["cpio", "-o", "-H", "newc", "--quiet"], input=rel_list.encode(), stdout=fh, cwd=str(ir), check=True)
        cpio_zst = tdir / "initramfs-trial-usb.cpio.zst"
        subprocess.run(["zstd", "-q", "-1", "-f", str(cpio_raw), "-o", str(cpio_zst)], check=True)

        (tdir / "boot-trial-usb-v2.img").write_bytes(b"ANDROID!" + b"\x00" * 4088)
        (tdir / "trial-initramfs-manifest.json").write_text(
            json.dumps({"trial_uuid": uuid, "kernel_release": krel}, indent=2) + "\n",
            encoding="utf-8",
        )

        mk = self.root / f"mk_{tdir.name}"
        mk.mkdir(parents=True, exist_ok=True)
        (mk / "mkbootimg.py").write_text("#!/usr/bin/env python3\n", encoding="utf-8")
        (mk / "unpack_bootimg.py").write_text(
            f"#!/usr/bin/env python3\nimport argparse, pathlib, shutil\n"
            f"ap = argparse.ArgumentParser(); ap.add_argument('--boot_img'); ap.add_argument('--out')\n"
            f"a = ap.parse_args(); out = pathlib.Path(a.out)\n"
            f"k = bytearray(128); k[0x38:0x3C] = b'ARM\\x64'; (out/'kernel').write_bytes(bytes(k))\n"
            f"(out/'dtb').write_bytes(bytes.fromhex('d00dfeed0000006f0000003800000064000000280000001100000010000000000000000b0000002c0000000000000000000000000000000000000001000000000000000300000010000000006f6e65706c75732c636169686f6e67000000000200000009636f6d70617469626c6500'))\n"
            f"shutil.copy2({str(cpio_zst)!r}, out/'ramdisk')\n"
            f"print('boot image header version: 2')\n"
            f"print('page size: 4096')\n"
            f"print('ramdisk size:', (out/'ramdisk').stat().st_size)\n"
            f"print('command line args: console=tty0 ro caihong.trial_usb=1 caihong.trial_uuid={uuid} systemd.gpt_auto=0 rd.fstab=0')\n",
            encoding="utf-8",
        )
        return tdir, mk, uuid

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
        krel = "6.19.0-caihong-candidate"
        kdir = self.root / "kref"
        kdir.mkdir()
        (kdir / "config").write_text(
            VALID_SM8650_CONFIG.replace("CONFIG_USB_STORAGE=y", "CONFIG_USB_STORAGE=m"),
            encoding="utf-8",
        )
        ir = self.root / "ir_cfg"
        (ir / "etc").mkdir(parents=True)
        (ir / "etc/trial-initramfs-modules.list").write_text("usb-storage\n", encoding="utf-8")
        mod_root = ir / "lib/modules" / krel
        (mod_root / "kernel/drivers/usb/storage").mkdir(parents=True)
        (mod_root / "kernel/drivers/usb/storage/usb-storage.ko").write_bytes(
            b"\x7fELF\x00vermagic=" + krel.encode() + b" SMP\x00"
        )
        (mod_root / "modules.dep").write_text("kernel/drivers/usb/storage/usb-storage.ko:\n", encoding="utf-8")

        rep = vtc.audit_kernel_early_boot_config(kdir, ir, krel)
        self.assertTrue(rep["audited"])
        self.assertEqual(rep["symbols"]["CONFIG_USB_STORAGE"], "m")
        self.assertEqual(rep["kernel_driver_blockers"], [])

        # Missing CONFIG_RD_ZSTD must surface as explicit blocker
        (kdir / "config").write_text("# CONFIG_RD_ZSTD is not set\nCONFIG_EXT4_FS=y\n", encoding="utf-8")
        rep2 = vtc.audit_kernel_early_boot_config(kdir, ir, krel)
        self.assertIn("CONFIG_RD_ZSTD=n", rep2["kernel_driver_blockers"])

    def test_r6_repro1_listed_module_missing_ko_dep_or_bad_vermagic_fails(self):
        """R6 Priority 1 Row 1: Listed module missing .ko, missing transitive dep, bad vermagic, or unresolvable MUST FAIL."""
        krel = "6.19.0-caihong-candidate"
        kdir = self.root / "kref_r1"
        kdir.mkdir()
        (kdir / "config").write_text(VALID_SM8650_CONFIG, encoding="utf-8")

        # 1a. Exact R5 repro: phy-qcom-qmp-usb listed, empty modules dir
        ir_empty = self.root / "ir_r1_empty"
        (ir_empty / "etc").mkdir(parents=True)
        (ir_empty / "etc/trial-initramfs-modules.list").write_text("phy-qcom-qmp-usb\n", encoding="utf-8")
        rep_a = vtc.audit_kernel_early_boot_config(kdir, ir_empty, krel)
        self.assertTrue(any(b.startswith("MODULES_DEP_MISSING_IN_INITRAMFS") for b in rep_a["kernel_driver_blockers"]), rep_a["kernel_driver_blockers"])

        # 1b. modules.dep exists, transitive dependency .ko is missing
        ir_dep = self.root / "ir_r1_dep"
        (ir_dep / "etc").mkdir(parents=True)
        (ir_dep / "etc/trial-initramfs-modules.list").write_text("phy-qcom-qmp-usb\n", encoding="utf-8")
        mroot = ir_dep / "lib/modules" / krel
        (mroot / "kernel/drivers/phy").mkdir(parents=True)
        (mroot / "kernel/drivers/phy/phy-qcom-qmp-usb.ko").write_bytes(b"\x7fELF\x00vermagic=" + krel.encode() + b" SMP\x00")
        (mroot / "modules.dep").write_text("kernel/drivers/phy/phy-qcom-qmp-usb.ko: kernel/drivers/phy/missing-dep.ko\n", encoding="utf-8")
        rep_b = vtc.audit_kernel_early_boot_config(kdir, ir_dep, krel)
        self.assertTrue(any(b.startswith("MODULE_FILES_MISSING_IN_INITRAMFS") for b in rep_b["kernel_driver_blockers"]), rep_b["kernel_driver_blockers"])

        # 1c. Wrong vermagic on listed module
        (mroot / "kernel/drivers/phy/missing-dep.ko").write_bytes(b"\x7fELF\x00vermagic=6.1.0-wrong-kernel SMP\x00")
        rep_c = vtc.audit_kernel_early_boot_config(kdir, ir_dep, krel)
        self.assertTrue(any(b.startswith("MODULE_VERMAGIC_MISMATCH") for b in rep_c["kernel_driver_blockers"]), rep_c["kernel_driver_blockers"])

        # 1d. Unresolvable module name not in modules.dep
        (ir_dep / "etc/trial-initramfs-modules.list").write_text("nonexistent-usb-mod\n", encoding="utf-8")
        rep_d = vtc.audit_kernel_early_boot_config(kdir, ir_dep, krel)
        self.assertTrue(any(b.startswith("MODULE_UNRESOLVED_IN_MODULES_DEP") for b in rep_d["kernel_driver_blockers"]), rep_d["kernel_driver_blockers"])

    def test_r6_repro2_qmp_usb_without_board_combo_eusb2_repeater_fails(self):
        """R6 Priority 1 Row 2: QMP_USB=m with QMP_COMBO=n, SNPS_EUSB2=n, QCOM_EUSB2_REPEATER=n MUST FAIL."""
        kdir = self.root / "kref_r2"
        kdir.mkdir()
        (kdir / "config").write_text(
            "CONFIG_BLK_DEV_INITRD=y\nCONFIG_RD_ZSTD=y\nCONFIG_USB=y\nCONFIG_USB_DWC3=y\n"
            "CONFIG_USB_DWC3_QCOM=y\nCONFIG_USB_XHCI_HCD=y\nCONFIG_USB_XHCI_PLATFORM=y\n"
            "CONFIG_PHY_QCOM_QMP_USB=m\n"
            "# CONFIG_PHY_QCOM_QMP_COMBO is not set\n"
            "# CONFIG_PHY_SNPS_EUSB2 is not set\n"
            "# CONFIG_PHY_QCOM_EUSB2_REPEATER is not set\n"
            "CONFIG_SCSI=y\nCONFIG_BLK_DEV_SD=y\nCONFIG_USB_STORAGE=y\nCONFIG_EXT4_FS=y\n",
            encoding="utf-8",
        )
        ir = self.root / "ir_r2"
        (ir / "etc").mkdir(parents=True)
        (ir / "etc/trial-initramfs-modules.list").write_text("", encoding="utf-8")
        rep = vtc.audit_kernel_early_boot_config(kdir, ir, "6.19.0-caihong-candidate")
        self.assertIn("CONFIG_PHY_QCOM_QMP_COMBO=n", rep["kernel_driver_blockers"])
        self.assertIn("CONFIG_PHY_SNPS_EUSB2=n", rep["kernel_driver_blockers"])
        self.assertIn("CONFIG_PHY_QCOM_EUSB2_REPEATER=n", rep["kernel_driver_blockers"])

    def test_r6_repro3_ext4_disabled_blocks_top_level_and_cli_nonzero(self):
        """R6 Priority 1 Row 3: Synthetic CONFIG_EXT4_FS=n MUST set trial_candidate_verified=False and exit non-zero."""
        tdir, mk, _ = self._make_fake_trial_dir(self.root / "trial_r3")
        kdir = self.root / "kref_r3"
        kdir.mkdir()
        (kdir / "config").write_text(
            VALID_SM8650_CONFIG.replace("CONFIG_EXT4_FS=y", "# CONFIG_EXT4_FS is not set"),
            encoding="utf-8",
        )
        rep_out = self.root / "r3-report.json"
        with self.assertRaises(vtc.TrialCandidateError) as ctx:
            vtc.verify_trial_boot_candidate(
                tdir, mk, kernel_ref_dir=kdir, strict_delivery=False, report_out=rep_out
            )
        self.assertEqual(ctx.exception.code, "KERNEL_EARLY_BOOT_BLOCKERS")
        rep = json.loads(rep_out.read_text(encoding="utf-8"))
        self.assertFalse(rep["trial_candidate_verified"])
        self.assertEqual(rep["verification_scope"], "FAILED")
        self.assertIn("CONFIG_EXT4_FS=n", rep["blocking_errors"])

        # CLI must return non-zero
        proc = subprocess.run(
            [sys.executable, str(REPO_ROOT / "scripts/verify_trial_candidate.py"),
             "--trial-dir", str(tdir), "--mkbootimg-dir", str(mk), "--kernel-ref", str(kdir), "--limited-local"],
            capture_output=True, text=True, check=False,
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("KERNEL_EARLY_BOOT_BLOCKERS", proc.stderr)

    def test_r6_repro4_strict_delivery_vs_limited_local(self):
        """R6 Priority 1 Row 4: Missing evidence fails --strict-delivery and marks --limited-local as LIMITED_LOCAL_INCOMPLETE."""
        tdir, mk, _ = self._make_fake_trial_dir(self.root / "trial_r4")
        # Strict delivery without kernel_ref or trial_rootfs MUST FAIL
        with self.assertRaises(vtc.TrialCandidateError) as ctx:
            vtc.verify_trial_boot_candidate(tdir, mk, kernel_ref_dir=None, strict_delivery=True)
        self.assertEqual(ctx.exception.code, "STRICT_DELIVERY_EVIDENCE_MISSING")

        # Limited local without kernel_ref/trial_rootfs MUST NOT claim STRICT_DELIVERY_PASSED
        rep = vtc.verify_trial_boot_candidate(tdir, mk, kernel_ref_dir=None, strict_delivery=False)
        self.assertEqual(rep["verification_scope"], "LIMITED_LOCAL_INCOMPLETE")

    def test_r6_dependency_matrix_and_bootstrap_cycle_audit(self):
        """R6 Priority 2: Verify SM8650 dependency matrix & ADSP bootstrap cycle assessment."""
        kdir = self.root / "kref_p2"
        kdir.mkdir()
        (kdir / "config").write_text(VALID_SM8650_CONFIG, encoding="utf-8")
        ir = self.root / "ir_p2"
        (ir / "etc").mkdir(parents=True)
        (ir / "etc/trial-initramfs-modules.list").write_text("", encoding="utf-8")
        rep = vtc.audit_kernel_early_boot_config(kdir, ir, "6.19.0-caihong-candidate")
        self.assertEqual(rep["kernel_driver_blockers"], [])
        self.assertGreaterEqual(len(rep["dependency_matrix"]), 6)
        bs = rep["usb_c_bootstrap_analysis"]
        self.assertTrue(bs["usb_role_switch_stack_builtin"])
        self.assertEqual(bs["CONFIG_QCOM_Q6V5_PAS"], "m")
        self.assertFalse(bs["adsp_mbn_in_initramfs"])
        self.assertTrue(bs["potential_bootstrap_cycle"])


    def test_r7_p0_exact_case_adsp_firmware_rejects_lowercase_empty_and_duplicate_masking(self):
        """R7 P0: Exact DTB firmware-name case check rejects lowercase oneplus, empty 0-byte files, and duplicate-case masking."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            # Lowercase oneplus -> MUST NOT pass
            lo = root / "lib/firmware/qcom/sm8650/oneplus/caihong"
            lo.mkdir(parents=True)
            (lo / "adsp.mbn").write_bytes(b"dummy")
            res_lo = vtc._check_exact_case_file(root / "lib/firmware", "qcom/sm8650/Oneplus/caihong/adsp.mbn")
            self.assertFalse(res_lo["present"])

            # Empty 0-byte exact-case file -> MUST NOT pass
            root2 = Path(td) / "r2"
            hi = root2 / "lib/firmware/qcom/sm8650/Oneplus/caihong"
            hi.mkdir(parents=True)
            (hi / "adsp.mbn").write_bytes(b"")
            res_empty = vtc._check_exact_case_file(root2 / "lib/firmware", "qcom/sm8650/Oneplus/caihong/adsp.mbn")
            self.assertFalse(res_empty["present"])
            self.assertEqual(res_empty["reason"], "empty_file_0_bytes")

            # Valid non-empty exact-case file -> passes
            (hi / "adsp.mbn").write_bytes(b"valid-synthetic-adsp")
            res_ok = vtc._check_exact_case_file(root2 / "lib/firmware", "qcom/sm8650/Oneplus/caihong/adsp.mbn")
            self.assertTrue(res_ok["present"])

            # Duplicate-case sibling (both oneplus and Oneplus) -> MUST reject masking
            (root2 / "lib/firmware/qcom/sm8650/oneplus/caihong").mkdir(parents=True)
            res_dup = vtc._check_exact_case_file(root2 / "lib/firmware", "qcom/sm8650/Oneplus/caihong/adsp.mbn")
            self.assertFalse(res_dup["present"])
            self.assertTrue(res_dup["duplicate_case_masking"])

    def test_r7_p1_fdt_parser_multivalue_disabled_parent_and_ucsi_glink_blocker(self):
        """R7 P1: FDT binary parser splits multi-value compatible, propagates disabled parent status, blocks UCSI/PMIC_GLINK=n, and rejects unrelated module substitution."""
        import struct as _st

        def _align4(b: bytes) -> bytes:
            pad = (-len(b)) & 3
            return b + b"\x00" * pad

        def _build_test_dtb(parent_status: str = "okay") -> bytes:
            strings = b""
            s_off = {}
            def _s(name: str) -> int:
                nonlocal strings
                if name not in s_off:
                    s_off[name] = len(strings)
                    strings += name.encode() + b"\x00"
                return s_off[name]

            def _prop(name: str, val: bytes) -> bytes:
                return _st.pack(">III", 3, len(val), _s(name)) + _align4(val)

            def _begin(name: str) -> bytes:
                return _st.pack(">I", 1) + _align4(name.encode() + b"\x00")

            end_node = _st.pack(">I", 2)
            body = (
                _begin("") + _prop("compatible", b"oneplus,caihong\x00qcom,sm8650\x00")
                + _begin("soc@0") + _prop("status", parent_status.encode() + b"\x00")
                + _begin("usb@a600000") + _prop("compatible", b"qcom,sm8650-dwc3\x00qcom,snps-dwc3\x00") + _prop("usb-role-switch", b"") + end_node
                + _begin("remoteproc@6800000") + _prop("compatible", b"qcom,sm8650-adsp-pas\x00") + _prop("firmware-name", b"qcom/sm8650/Oneplus/caihong/adsp.mbn\x00qcom/sm8650/Oneplus/caihong/adsp_dtb.mbn\x00") + end_node
                + end_node
                + end_node
                + _st.pack(">I", 9)
            )
            off_rsv = 40
            rsv = b"\x00" * 16
            off_struct = off_rsv + len(rsv)
            off_strings = off_struct + len(body)
            total = off_strings + len(strings)
            hdr = _st.pack(">10I", 0xD00DFEED, total, off_struct, off_strings, off_rsv, 17, 16, 0, len(strings), len(body))
            return hdr + rsv + body + strings

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            dtb_ok = root / "ok.dtb"
            dtb_ok.write_bytes(_build_test_dtb("okay"))
            parsed_ok = vtc.parse_fdt_binary(dtb_ok)
            self.assertIn("qcom,sm8650-dwc3", parsed_ok["enabled_compatibles"])
            self.assertIn("qcom,snps-dwc3", parsed_ok["enabled_compatibles"])
            self.assertEqual(parsed_ok["enabled_compatibles"]["qcom,sm8650-dwc3"], ["/soc@0/usb@a600000"])
            self.assertEqual(parsed_ok["adsp_firmware_names"], ["qcom/sm8650/Oneplus/caihong/adsp.mbn", "qcom/sm8650/Oneplus/caihong/adsp_dtb.mbn"])

            # Disabled parent MUST propagate to children!
            dtb_dis = root / "dis.dtb"
            dtb_dis.write_bytes(_build_test_dtb("disabled"))
            parsed_dis = vtc.parse_fdt_binary(dtb_dis)
            self.assertNotIn("qcom,sm8650-dwc3", parsed_dis["enabled_compatibles"])
            self.assertIn("qcom,sm8650-dwc3", parsed_dis["disabled_compatibles"])

            # Disabling CONFIG_UCSI_PMIC_GLINK & CONFIG_QCOM_PMIC_GLINK MUST produce role-switch blockers
            ir = root / "ir"
            (ir / "etc").mkdir(parents=True)
            (ir / "etc/trial-initramfs-modules.list").write_text("", encoding="utf-8")
            cfg = root / "no_glink.config"
            cfg.write_text(
                "CONFIG_BLK_DEV_INITRD=y\nCONFIG_RD_ZSTD=y\nCONFIG_USB=y\nCONFIG_USB_DWC3=y\n"
                "CONFIG_USB_DWC3_QCOM=y\nCONFIG_USB_XHCI_HCD=y\nCONFIG_USB_XHCI_PLATFORM=y\n"
                "CONFIG_PHY_QCOM_QMP_COMBO=y\nCONFIG_PHY_SNPS_EUSB2=y\nCONFIG_PHY_QCOM_EUSB2_REPEATER=y\n"
                "CONFIG_SCSI=y\nCONFIG_BLK_DEV_SD=y\nCONFIG_USB_STORAGE=y\nCONFIG_EXT4_FS=y\n"
                "CONFIG_TYPEC=y\nCONFIG_TYPEC_UCSI=y\n# CONFIG_UCSI_PMIC_GLINK is not set\n# CONFIG_QCOM_PMIC_GLINK is not set\n",
                encoding="utf-8",
            )
            audit = vtc.audit_kernel_early_boot_config(cfg, ir, "7.3.0-test")
            self.assertTrue(any("CONFIG_UCSI_PMIC_GLINK" in b for b in audit["kernel_driver_blockers"]))
            self.assertTrue(any("CONFIG_QCOM_PMIC_GLINK" in b for b in audit["kernel_driver_blockers"]))

            # Unrelated module substituting for modular required driver (CONFIG_USB_STORAGE=m with dummy_mod listed) MUST FAIL
            cfg_sub = root / "sub.config"
            cfg_sub.write_text(
                "CONFIG_BLK_DEV_INITRD=y\nCONFIG_RD_ZSTD=y\nCONFIG_USB=y\nCONFIG_USB_DWC3=y\n"
                "CONFIG_USB_DWC3_QCOM=y\nCONFIG_USB_XHCI_HCD=y\nCONFIG_USB_XHCI_PLATFORM=y\n"
                "CONFIG_PHY_QCOM_QMP_COMBO=y\nCONFIG_PHY_SNPS_EUSB2=y\nCONFIG_PHY_QCOM_EUSB2_REPEATER=y\n"
                "CONFIG_SCSI=y\nCONFIG_BLK_DEV_SD=y\nCONFIG_USB_STORAGE=m\nCONFIG_EXT4_FS=y\n"
                "CONFIG_TYPEC=y\nCONFIG_TYPEC_UCSI=y\nCONFIG_UCSI_PMIC_GLINK=y\nCONFIG_QCOM_PMIC_GLINK=y\n",
                encoding="utf-8",
            )
            (ir / "etc/trial-initramfs-modules.list").write_text("dummy_unrelated_mod\n", encoding="utf-8")
            (ir / "lib/modules/7.3.0-test/kernel").mkdir(parents=True)
            (ir / "lib/modules/7.3.0-test/kernel/dummy_unrelated_mod.ko").write_bytes(b"\x7fELF\x00vermagic=7.3.0-test SMP\x00")
            (ir / "lib/modules/7.3.0-test/modules.dep").write_text("kernel/dummy_unrelated_mod.ko:\n", encoding="utf-8")
            audit_sub = vtc.audit_kernel_early_boot_config(cfg_sub, ir, "7.3.0-test")
            self.assertTrue(any("MODULAR_REQUIRED_DRIVER_UNMATCHED:CONFIG_USB_STORAGE" in b for b in audit_sub["kernel_driver_blockers"]))


if __name__ == "__main__":
    unittest.main()
