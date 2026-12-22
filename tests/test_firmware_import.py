"""Regression tests for scripts/firmware_tool.py including R3 strict-origin checks."""
import hashlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts"))
import firmware_tool as ft  # noqa: E402

MANIFEST_PATH = REPO_ROOT / "overlay/usr/share/caihong/firmware-manifest.json"


class TestFirmwareImport(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))

    def tearDown(self):
        self.tmp.cleanup()

    def _populate_all_required(self, base_dir: Path) -> dict:
        hashes = {}
        for item in self.manifest["items"]:
            if item.get("hardware_required", True):
                p = base_dir / item["path"]
                p.parent.mkdir(parents=True, exist_ok=True)
                content = f"synthetic-firmware-{item['id']}".encode("utf-8")
                p.write_bytes(content)
                hashes[item["path"]] = hashlib.sha256(content).hexdigest()
        return hashes

    def test_strict_check_fails_when_required_missing(self):
        target = self.root / "empty_rootfs"
        target.mkdir()
        summary, rc = ft.check_firmware(target, MANIFEST_PATH, strict=True)
        self.assertEqual(rc, 2)
        self.assertFalse(summary["strict_ready"])
        self.assertTrue(summary["dev_incomplete"])
        self.assertGreater(summary["missing_required_count"], 0)

    def test_r3_strict_check_rejects_present_unverified_origin(self):
        """R3 regression: 15 present non-empty files WITHOUT trusted hashes MUST FAIL strict mode."""
        target = self.root / "unverified_rootfs"
        fw_root = target / "lib/firmware"
        self._populate_all_required(fw_root)

        # Non-strict check reports present files (rc=0), but strict_ready=False & dev_incomplete=True
        summary_plain, rc_plain = ft.check_firmware(target, MANIFEST_PATH, strict=False)
        self.assertEqual(rc_plain, 0)
        self.assertEqual(summary_plain["missing_required_count"], 0)
        self.assertEqual(summary_plain["verified_required_count"], 0)
        self.assertEqual(summary_plain["unverified_required_count"], 15)
        self.assertFalse(summary_plain["strict_ready"])
        self.assertTrue(summary_plain["dev_incomplete"])

        # Strict check MUST exit 2 when origin is unverified!
        summary_strict, rc_strict = ft.check_firmware(target, MANIFEST_PATH, strict=True)
        self.assertEqual(rc_strict, 2)
        self.assertFalse(summary_strict["strict_ready"])
        self.assertTrue(summary_strict["dev_incomplete"])

    def test_r3_strict_check_passes_only_with_matching_trusted_hashes(self):
        target = self.root / "verified_rootfs"
        fw_root = target / "lib/firmware"
        trusted = self._populate_all_required(fw_root)

        summary_ok, rc_ok = ft.check_firmware(target, MANIFEST_PATH, strict=True, expected_hashes=trusted)
        self.assertEqual(rc_ok, 0)
        self.assertTrue(summary_ok["strict_ready"])
        self.assertFalse(summary_ok["dev_incomplete"])
        self.assertEqual(summary_ok["verified_required_count"], 15)
        self.assertEqual(summary_ok["unverified_required_count"], 0)

        # Corrupt one hash -> MUST FAIL strict mode with HASH_MISMATCH
        bad_trusted = dict(trusted)
        first_key = next(iter(bad_trusted))
        bad_trusted[first_key] = "0" * 64
        summary_bad, rc_bad = ft.check_firmware(target, MANIFEST_PATH, strict=True, expected_hashes=bad_trusted)
        self.assertEqual(rc_bad, 2)
        self.assertFalse(summary_bad["strict_ready"])
        self.assertTrue(summary_bad["dev_incomplete"])

    def test_import_valid_and_idempotent_reimport(self):
        src = self.root / "src_fw"
        target = self.root / "target_rootfs"
        target.mkdir()
        trusted = self._populate_all_required(src)

        res1 = ft.import_firmware(src, target, MANIFEST_PATH, expected_hashes=trusted)
        self.assertEqual(len(res1["imported"]), 15)
        self.assertTrue(res1["firmware_status"]["strict_ready"])
        self.assertFalse(res1["firmware_status"]["dev_incomplete"])

        res2 = ft.import_firmware(src, target, MANIFEST_PATH, expected_hashes=trusted)
        self.assertEqual(len(res2["imported"]), 0)
        self.assertEqual(len(res2["skipped_identical"]), 15)

    def test_rejects_empty_file(self):
        src = self.root / "src_empty"
        target = self.root / "target_empty"
        target.mkdir()
        p = src / "novatek/DT-novatek-nt36532.bin"
        p.parent.mkdir(parents=True)
        p.write_bytes(b"")
        with self.assertRaises(ValueError):
            ft.import_firmware(src, target, MANIFEST_PATH)

    def test_rejects_conflicting_overwrite(self):
        src = self.root / "src_conflict"
        target = self.root / "target_conflict"
        existing = target / "lib/firmware/novatek/DT-novatek-nt36532.bin"
        existing.parent.mkdir(parents=True)
        existing.write_bytes(b"original-bytes")
        new_f = src / "novatek/DT-novatek-nt36532.bin"
        new_f.parent.mkdir(parents=True)
        new_f.write_bytes(b"different-bytes")
        with self.assertRaises(ValueError):
            ft.import_firmware(src, target, MANIFEST_PATH)

    def test_rejects_path_traversal_in_manifest(self):
        bad_manifest = self.root / "bad_manifest.json"
        bad_manifest.write_text(json.dumps({"items": [{"id": "bad", "path": "../etc/passwd"}]}), encoding="utf-8")
        target = self.root / "t_trav"
        target.mkdir()
        with self.assertRaises(ValueError):
            ft.check_firmware(target, bad_manifest)

    def test_rejects_escaping_symlink_in_source(self):
        outside = self.root / "outside.bin"
        outside.write_bytes(b"secret")
        src = self.root / "src_sym"
        (src / "novatek").mkdir(parents=True)
        os.symlink(outside, src / "novatek/DT-novatek-nt36532.bin")
        target = self.root / "t_sym"
        target.mkdir()
        with self.assertRaises(ValueError):
            ft.import_firmware(src, target, MANIFEST_PATH)

    def test_merged_usr_symlink_stays_inside_target_rootfs(self):
        target = self.root / "merged_usr"
        (target / "usr/lib").mkdir(parents=True)
        os.symlink("usr/lib", target / "lib")
        src = self.root / "src_merged"
        p = src / "novatek/DT-novatek-nt36532.bin"
        p.parent.mkdir(parents=True)
        p.write_bytes(b"touch-fw")
        ft.import_firmware(src, target, MANIFEST_PATH)
        self.assertTrue((target / "usr/lib/firmware/novatek/DT-novatek-nt36532.bin").is_file())


if __name__ == "__main__":
    unittest.main()
