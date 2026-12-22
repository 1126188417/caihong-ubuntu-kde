"""R8 boundary tests with real pipe reads and tiny compressed fixtures."""
from pathlib import Path
from unittest import TestCase, mock
import json
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import verify_r8_dual_root as audit
import verify_qemu_vm_switch_root as vm


class Delivery(TestCase):
    def case(self, chunks, stops, timeout=2):
        with tempfile.TemporaryDirectory() as d:
            fake = Path(d) / "console"
            fake.write_text("#!" + sys.executable + "\nimport os,time\n"
                            + "".join(f"os.write(1,{x!r});time.sleep(.08)\n" for x in chunks)
                            + "time.sleep(4)\n")
            fake.chmod(0o755)
            disk = Path(d) / "sentinel"
            disk.write_bytes(b"unchanged")
            return vm._run_vm_case("pipe", str(fake), disk, disk, "", disk,
                                   [], timeout, stops, attach_usb_kbd=True)

    def test_nonblocking_login_and_generic_hid(self):
        r = self.case([b"hid-generic mouse\nUbuntu log", b"in: "], ["login:"])
        self.assertEqual(r["stop_pattern_hit"], "login:")
        self.assertFalse(r["usb_kbd_enumerated"])
        self.assertFalse(r["reached_multi_user_target"])
        self.assertTrue(r["simulated_internal_disk"]["final_content_unchanged"])

    def test_partial_failure_code(self):
        r = self.case([b"Product: QEMU USB Keyboard\nFAIL-CLOSED [US", b"B_NOT_FOUND]: test\n"],
                      ["FAIL-CLOSED ["])
        self.assertIn("[USB_NOT_FOUND]", r["fail_closed_line"])
        self.assertTrue(r["usb_kbd_enumerated"])

    def test_stalled_prompt(self):
        r = self.case([b"enter user: "], ["login:"], .4)
        self.assertLess(r["elapsed_secs"], 2.5)
        self.assertFalse(r["systemd_pid1_seen"])

    def test_pack_paths_and_zram_contract(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            report = root / "report.json"
            args = ["--bundle-dir", d, "--report-out", str(report), "--zram", "false"]
            (root / "manifest.json").write_text('{"r8_dual_audit": true, "zram_enabled": false}')
            pack = (ROOT / "scripts/pack.sh").read_text()
            for rel in ("ubuntu-caihong-arm64.ext4.sparse.img.zst",
                        "trial-usb/ubuntu-caihong-trial-usb-arm64.ext4.img.zst"):
                self.assertIn(rel, pack)
                dest = root / rel
                dest.parent.mkdir(exist_ok=True)
                dest.write_bytes(subprocess.check_output(["zstd", "-qc"], input=b"fixture"))
            real = subprocess.run
            def unpack(cmd, **kw):
                if cmd[0] == "simg2img":
                    Path(cmd[2]).write_bytes(Path(cmd[1]).read_bytes())
                    return
                return real(cmd, **kw)
            def examine(path, label, expected):
                self.assertEqual(path.read_bytes(), b"fixture")
                self.assertFalse(expected)
                return {"root_label": label, "passed": True}
            with mock.patch.object(subprocess, "run", unpack), mock.patch.object(audit, "audit_ext4_root", side_effect=examine) as call:
                self.assertEqual(audit.main(args), 0)
                self.assertEqual(call.call_count, 2)
                self.assertTrue(json.loads(report.read_text())["r8_dual_root_audit_passed"])
                with self.assertRaises(RuntimeError):
                    audit.main(args[:-1] + ["true"])
                (root / "ubuntu-caihong-arm64.ext4.sparse.img.zst").unlink()
                with self.assertRaises(FileNotFoundError):
                    audit.main(args)
