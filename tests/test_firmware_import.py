import json
import os
import tempfile
import unittest
from pathlib import Path

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import firmware_tool as ft


class TestFirmwareImport(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.manifest_path = self.root / "manifest.json"
        self.manifest = {
            "target": "oneplus,caihong",
            "items": [
                {
                    "id": "touch",
                    "component": "Touch",
                    "path": "novatek/DT-novatek-nt36532.bin",
                    "hardware_required": True,
                    "cloud_redistributable": False,
                    "default_missing_status": "LOCAL_ONLY",
                },
                {
                    "id": "cal",
                    "component": "Optional Cal",
                    "path": "awinic/caihong-aw88261-speaker-cal.bin",
                    "hardware_required": False,
                    "cloud_redistributable": False,
                    "default_missing_status": "LOCAL_ONLY",
                },
            ],
        }
        self.manifest_path.write_text(json.dumps(self.manifest), encoding="utf-8")
        self.src = self.root / "src"
        self.dst = self.root / "target_rootfs"
        self.src.mkdir()
        self.dst.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def test_strict_check_fails_when_required_missing(self):
        summary, rc = ft.check_firmware(self.dst, self.manifest_path, strict=True)
        self.assertEqual(rc, 2)
        self.assertFalse(summary["strict_ready"])
        self.assertEqual(summary["missing_required_count"], 1)

    def test_import_valid_and_idempotent_reimport(self):
        f = self.src / "novatek/DT-novatek-nt36532.bin"
        f.parent.mkdir(parents=True)
        f.write_bytes(b"SYNTHETIC-NT36532-FW-DATA")

        res1 = ft.import_firmware(self.src, self.dst, self.manifest_path)
        self.assertEqual(len(res1["imported"]), 1)
        self.assertTrue(res1["firmware_status"]["strict_ready"])

        # Re-importing identical file is idempotent
        res2 = ft.import_firmware(self.src, self.dst, self.manifest_path)
        self.assertEqual(len(res2["imported"]), 0)
        self.assertEqual(res2["skipped_identical"], ["novatek/DT-novatek-nt36532.bin"])

    def test_rejects_empty_file(self):
        f = self.src / "novatek/DT-novatek-nt36532.bin"
        f.parent.mkdir(parents=True)
        f.write_bytes(b"")
        with self.assertRaises(ValueError):
            ft.import_firmware(self.src, self.dst, self.manifest_path)

    def test_rejects_conflicting_overwrite(self):
        f = self.src / "novatek/DT-novatek-nt36532.bin"
        f.parent.mkdir(parents=True)
        f.write_bytes(b"VERSION-1")
        ft.import_firmware(self.src, self.dst, self.manifest_path)

        f.write_bytes(b"VERSION-2-CONFLICT")
        with self.assertRaises(ValueError):
            ft.import_firmware(self.src, self.dst, self.manifest_path)

    def test_rejects_path_traversal_in_manifest(self):
        bad_manifest = self.root / "bad.json"
        bad_manifest.write_text(json.dumps({
            "items": [{"id": "x", "path": "../escape.bin", "hardware_required": True}]
        }), encoding="utf-8")
        with self.assertRaises(ValueError):
            ft.check_firmware(self.dst, bad_manifest, strict=True)

    def test_rejects_escaping_symlink_in_source(self):
        outside = self.root / "outside_secret.bin"
        outside.write_bytes(b"SECRET")
        link = self.src / "novatek/DT-novatek-nt36532.bin"
        link.parent.mkdir(parents=True)
        os.symlink(outside, link)
        with self.assertRaises(ValueError):
            ft.import_firmware(self.src, self.dst, self.manifest_path)

    def test_merged_usr_symlink_stays_inside_target_rootfs(self):
        # Simulate Ubuntu merged-usr: target/lib -> usr/lib
        (self.dst / "usr/lib/firmware").mkdir(parents=True)
        os.symlink("usr/lib", self.dst / "lib")
        f = self.src / "novatek/DT-novatek-nt36532.bin"
        f.parent.mkdir(parents=True)
        f.write_bytes(b"MERGED-USR-FW")

        ft.import_firmware(self.src, self.dst, self.manifest_path)
        self.assertTrue((self.dst / "usr/lib/firmware/novatek/DT-novatek-nt36532.bin").is_file())


if __name__ == "__main__":
    unittest.main()
