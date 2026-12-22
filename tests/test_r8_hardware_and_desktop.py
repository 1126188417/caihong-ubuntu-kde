#!/usr/bin/env python3
"""R8 Enhanced regression suite: kernel-only reuse policy, PowerDevil 6.6 (3 modes),
C-KDE desktop/zram/OOM/firstboot, single-system protection, dual-root ext4 audit,
and optional auto-brightness fake-sensor degradation tests."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))
import verify_r8_dual_root as r8_dual


def _load_auto_brightness_module():
    path = REPO_ROOT / "overlay/usr/local/sbin/caihong-auto-brightness-opt"
    loader = importlib.machinery.SourceFileLoader("caihong_auto_brightness_opt", str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = mod
    loader.exec_module(mod)
    return mod


def _eval_reuse_policy(
    *,
    force_full: str = "false",
    repo: str = "1126188417/caihong-ubuntu-kde",
    rid: str = "50947960403",
    input_reuse: str = "",
    commit: str = "e13234f06963bd9b9269e2f84ade54d95b71a1bc",
    git_objs: dict | None = None,
    run_meta: dict | None = None,
    artifacts_list: list | None = None,
    api_error: bool = False,
):
    """Mirror the exact R8 workflow reuse decision function against mock inputs."""
    pins = {
        "sources.lock": "514a4f3f83d27d2ae186d249301677fc56891d5c",
        "scripts/kernel.sh": "f1a0442a12ff39a3ae697ad79aace6b0c526439f",
        "patches": "5283d86e16d1b50aad85850979a246222696d607",
    }
    artifacts = {
        "kernel-control": (17503201756, "sha256:e88732b8628e430c28d152c9d2c9b899b66d15b9e77f8dd4a6bdf98a384db9fa"),
        "kernel-candidate": (17504181017, "sha256:2b8e7e1786f814781bf872fc1c8eda7aba9c4484e000194d05140fde017e1574"),
    }
    if git_objs is None:
        git_objs = dict(pins)
    if run_meta is None:
        run_meta = {"id": 50947960403, "head_sha": commit, "status": "completed", "conclusion": "success"}
    if artifacts_list is None:
        artifacts_list = [
            {"name": "kernel-control", "id": 17503201756, "digest": artifacts["kernel-control"][1], "expired": False},
            {"name": "kernel-candidate", "id": 17504181017, "digest": artifacts["kernel-candidate"][1], "expired": False},
        ]

    try:
        if force_full != "false":
            return "", "force full build"
        if repo != "1126188417/caihong-ubuntu-kde" or rid != "50947960403":
            return "", "unknown repository or baseline"
        if input_reuse not in ("", rid):
            return "", "unapproved run ID"
        for path, obj in pins.items():
            if git_objs.get(path) != obj:
                return "", "kernel input changed: " + path
        if api_error:
            raise OSError("simulated API outage")
        if (str(run_meta["id"]) != rid or run_meta["head_sha"] != commit
                or run_meta["status"] != "completed" or run_meta["conclusion"] != "success"):
            return "", "baseline run mismatch"
        for name, pin in artifacts.items():
            matches = [a for a in artifacts_list if a["name"] == name]
            if len(matches) != 1:
                return "", "missing or duplicate " + name
            a = matches[0]
            if a["expired"] is not False or (a["id"], a["digest"]) != pin:
                return "", "expired or changed " + name
        return rid, "verified R3 kernels only"
    except (OSError, KeyError, ValueError, TypeError) as exc:
        return "", "metadata unavailable: " + type(exc).__name__


class TestR8HardwareAndDesktop(unittest.TestCase):
    def test_1_kernel_reuse_matrix_11_scenarios(self):
        # Normal hit -> reuses R3 kernels only
        rid, reason = _eval_reuse_policy()
        self.assertEqual(rid, "50947960403")
        self.assertIn("verified R3 kernels only", reason)

        # Force full build
        self.assertEqual(_eval_reuse_policy(force_full="true")[0], "")
        # Unknown run ID
        self.assertEqual(_eval_reuse_policy(input_reuse="99999999")[0], "")
        # Wrong commit SHA
        self.assertEqual(_eval_reuse_policy(run_meta={"id": 50947960403, "head_sha": "deadbeef", "status": "completed", "conclusion": "success"})[0], "")
        # Expired artifact
        self.assertEqual(_eval_reuse_policy(artifacts_list=[
            {"name": "kernel-control", "id": 17503201756, "digest": "sha256:e88732b8628e430c28d152c9d2c9b899b66d15b9e77f8dd4a6bdf98a384db9fa", "expired": True},
            {"name": "kernel-candidate", "id": 17504181017, "digest": "sha256:2b8e7e1786f814781bf872fc1c8eda7aba9c4484e000194d05140fde017e1574", "expired": False},
        ])[0], "")
        # Missing artifact
        self.assertEqual(_eval_reuse_policy(artifacts_list=[
            {"name": "kernel-control", "id": 17503201756, "digest": "sha256:e88732b8628e430c28d152c9d2c9b899b66d15b9e77f8dd4a6bdf98a384db9fa", "expired": False},
        ])[0], "")
        # Duplicate artifact
        self.assertEqual(_eval_reuse_policy(artifacts_list=[
            {"name": "kernel-control", "id": 17503201756, "digest": "sha256:e88732b8628e430c28d152c9d2c9b899b66d15b9e77f8dd4a6bdf98a384db9fa", "expired": False},
            {"name": "kernel-control", "id": 17503201756, "digest": "sha256:e88732b8628e430c28d152c9d2c9b899b66d15b9e77f8dd4a6bdf98a384db9fa", "expired": False},
            {"name": "kernel-candidate", "id": 17504181017, "digest": "sha256:2b8e7e1786f814781bf872fc1c8eda7aba9c4484e000194d05140fde017e1574", "expired": False},
        ])[0], "")
        # Digest mismatch
        self.assertEqual(_eval_reuse_policy(artifacts_list=[
            {"name": "kernel-control", "id": 17503201756, "digest": "sha256:0000", "expired": False},
            {"name": "kernel-candidate", "id": 17504181017, "digest": "sha256:2b8e7e1786f814781bf872fc1c8eda7aba9c4484e000194d05140fde017e1574", "expired": False},
        ])[0], "")
        # API unavailable
        self.assertEqual(_eval_reuse_policy(api_error=True)[0], "")
        # Kernel input changed
        self.assertEqual(_eval_reuse_policy(git_objs={
            "sources.lock": "0000000000000000000000000000000000000000",
            "scripts/kernel.sh": "f1a0442a12ff39a3ae697ad79aace6b0c526439f",
            "patches": "5283d86e16d1b50aad85850979a246222696d607",
        })[0], "")

        # Verify actual build.yml rootfs-base job has NO reuse skip condition
        wf = (REPO_ROOT / ".github/workflows/build.yml").read_text(encoding="utf-8")
        self.assertNotIn("Download rootfs-base (reused run)", wf)
        self.assertIn("needs.rootfs-base.result == 'success'", wf)

    def test_2_powerdevil_three_modes_and_logind_delegation(self):
        pd = (REPO_ROOT / "overlay/etc/xdg/powerdevilrc").read_text(encoding="utf-8")
        self.assertEqual(r8_dual.audit_powerdevil_text(pd), [])
        self.assertFalse((REPO_ROOT / "overlay/etc/xdg/powermanagementprofilesrc").exists())

        # Negative: altering AC timeout or missing LowBattery must fail audit
        bad_pd = pd.replace("TurnOffDisplayIdleTimeoutSec=600", "TurnOffDisplayIdleTimeoutSec=999")
        self.assertTrue(len(r8_dual.audit_powerdevil_text(bad_pd)) > 0)

        logind = (REPO_ROOT / "overlay/etc/systemd/logind.conf.d/60-caihong-power.conf").read_text(encoding="utf-8")
        self.assertIn("HandlePowerKey=ignore", logind)
        self.assertIn("HandlePowerKeyLongPress=poweroff", logind)

    def test_3_single_system_protection_and_no_hardcoded_regdom(self):
        for rel in (
            "overlay/usr/local/sbin/caihong-slot",
            "overlay/usr/local/sbin/caihong-mark-boot-successful",
            "overlay/etc/systemd/system/caihong-grow-rootfs.service",
            "overlay/etc/systemd/system/caihong-zram.service",
            "overlay/etc/modprobe.d/99-caihong-wifi.conf",
        ):
            self.assertFalse((REPO_ROOT / rel).exists(), f"Forbidden file must not exist: {rel}")

        prov = json.loads((REPO_ROOT / "overlay/usr/share/caihong/r8-upstream-provenance.json").read_text(encoding="utf-8"))
        self.assertEqual(prov["hardware_test"], "NOT_TESTED")
        self.assertEqual(prov["arch_restore"], "NOT_VERIFIED")
        self.assertIs(prov["device_write_authorized"], False)

    def test_4_auto_brightness_fake_sensor_clamps_hysteresis_manual_pause_and_screen_off(self):
        ab = _load_auto_brightness_module()
        with tempfile.TemporaryDirectory(prefix="caihong-ab-test-") as td:
            bl = Path(td) / "ktz8866-backlight"
            bl.mkdir()
            (bl / "max_brightness").write_text("4095\n", encoding="utf-8")
            (bl / "brightness").write_text("1000\n", encoding="utf-8")
            (bl / "bl_power").write_text("0\n", encoding="utf-8")

            ctrl = ab.BacklightController(bl, ab.AutoBrightnessConfig(min_pct=5.0, max_pct=90.0, hysteresis_pct=4.0, manual_pause_secs=300.0))

            # 1. Competing writer active (e.g. PowerDevil) -> skip
            r = ctrl.step(500.0, now=10.0, other_writer_active=True)
            self.assertEqual(r["action"], "skip_other_writer_active")

            # 2. Missing sensor -> graceful degrade
            r = ctrl.step(None, now=11.0)
            self.assertEqual(r["action"], "degrade_missing_sensor")

            # 3. Min clamp (0 lux -> 5%)
            r = ctrl.step(0.0, now=12.0)
            self.assertEqual(r["action"], "applied")
            self.assertEqual(r["target_pct"], 5.0)

            # 4. Hysteresis deadband (tiny change -> skip)
            r = ctrl.step(1.0, now=13.0)
            self.assertEqual(r["action"], "skip_hysteresis")

            # 5. Max clamp (100000 lux -> 90%)
            r = ctrl.step(100000.0, now=14.0)
            self.assertEqual(r["action"], "applied")
            self.assertEqual(r["target_pct"], 90.0)

            # 6. Manual user adjustment -> pauses auto-brightness
            (bl / "brightness").write_text("2048\n", encoding="utf-8")
            r = ctrl.step(500.0, now=20.0)
            self.assertEqual(r["action"], "paused_manual_override")
            r2 = ctrl.step(500.0, now=50.0)
            self.assertEqual(r2["action"], "skip_paused")

            # 7. Screen off (bl_power=4) -> NEVER lights up display
            (bl / "bl_power").write_text("4\n", encoding="utf-8")
            (bl / "brightness").write_text("0\n", encoding="utf-8")
            r = ctrl.step(5000.0, now=500.0)
            self.assertEqual(r["action"], "skip_screen_off")
            self.assertEqual((bl / "brightness").read_text(encoding="utf-8").strip(), "0")

            # 8. Missing backlight sysfs -> graceful degrade
            ctrl_missing = ab.BacklightController(Path(td) / "nonexistent-bl")
            self.assertEqual(ctrl_missing.step(300.0, now=10.0)["action"], "degrade_missing_backlight")

    def test_5_dual_root_ext4_audit_passes_valid_and_rejects_missing_or_forbidden(self):
        with tempfile.TemporaryDirectory(prefix="caihong-dual-ext4-") as td:
            t = Path(td)
            stage = t / "rfs"
            subprocess.run(["cp", "-a", str(REPO_ROOT / "overlay/."), str(stage)], check=True)
            img = t / "test.ext4"
            subprocess.run(["truncate", "-s", "8M", str(img)], check=True)
            subprocess.run(["/sbin/mke2fs", "-q", "-t", "ext4", "-b", "4096", "-d", str(stage), str(img)], check=True)

            res = r8_dual.audit_ext4_root(img, "test_valid")
            self.assertTrue(res["passed"], f"Expected pass, got: {res}")

            # Negative: inject forbidden caihong-slot and remove powerdevilrc -> MUST FAIL
            (stage / "usr/local/sbin/caihong-slot").write_text("#!/bin/sh\n", encoding="utf-8")
            (stage / "etc/xdg/powerdevilrc").unlink()
            img_bad = t / "test_bad.ext4"
            subprocess.run(["truncate", "-s", "8M", str(img_bad)], check=True)
            subprocess.run(["/sbin/mke2fs", "-q", "-t", "ext4", "-b", "4096", "-d", str(stage), str(img_bad)], check=True)
            res_bad = r8_dual.audit_ext4_root(img_bad, "test_bad")
            self.assertFalse(res_bad["passed"])
            self.assertIn("/etc/xdg/powerdevilrc", res_bad["missing_required_paths"])
            self.assertIn("/usr/local/sbin/caihong-slot", res_bad["forbidden_paths_present"])

    def test_6_firstboot_service_ordering_and_zero_password_logging(self):
        svc = (REPO_ROOT / "overlay/etc/systemd/system/caihong-firstboot.service").read_text(encoding="utf-8")
        self.assertIn("Before=sddm.service getty@tty1.service", svc)
        script = (REPO_ROOT / "overlay/usr/local/sbin/caihong-firstboot-setup.sh").read_text(encoding="utf-8")
        self.assertIn("umask 077", script)
        self.assertNotIn("chpasswd", script)
        self.assertNotIn("echo \"$PASS", script)


if __name__ == "__main__":
    unittest.main()
