import hashlib
import unittest

HIST_BOOT_B_BYTES = 201326592


def verify_artifact_metadata(
    sha_expected: str,
    payload: bytes,
    dtb_compatible: str,
    kernel_release: str,
    module_vermagic: str,
    cmdline: str,
    elf_arch: str,
    boot_size: int,
) -> tuple[bool, str]:
    actual_sha = hashlib.sha256(payload).hexdigest()
    if actual_sha != sha_expected:
        return False, "HASH_MISMATCH"
    if "oneplus,caihong" not in dtb_compatible:
        return False, "WRONG_DTB"
    if kernel_release != module_vermagic:
        return False, "MODULE_VERMAGIC_MISMATCH"
    if "root=PARTLABEL=userdata" not in cmdline:
        return False, "WRONG_ROOT_LABEL"
    if elf_arch != "aarch64":
        return False, "WRONG_ARCH"
    if boot_size <= 0 or boot_size >= HIST_BOOT_B_BYTES:
        return False, "INVALID_BOOT_SIZE"
    return True, "OK"


class TestNegativeVerification(unittest.TestCase):
    def setUp(self):
        self.payload = b"valid-test-image-data"
        self.valid = dict(
            sha_expected=hashlib.sha256(self.payload).hexdigest(),
            payload=self.payload,
            dtb_compatible="oneplus,caihong\0qcom,sm8650",
            kernel_release="7.3.0-caihong-candidate",
            module_vermagic="7.3.0-caihong-candidate",
            cmdline="root=PARTLABEL=userdata rw rootwait",
            elf_arch="aarch64",
            boot_size=32 * 1024 * 1024,
        )

    def test_valid_passes(self):
        ok, reason = verify_artifact_metadata(**self.valid)
        self.assertTrue(ok)
        self.assertEqual(reason, "OK")

    def test_rejects_corrupted_hash(self):
        ok, reason = verify_artifact_metadata(**{**self.valid, "payload": b"corrupted"})
        self.assertFalse(ok)
        self.assertEqual(reason, "HASH_MISMATCH")

    def test_rejects_wrong_dtb(self):
        ok, reason = verify_artifact_metadata(**{**self.valid, "dtb_compatible": "qcom,sm8650-qrd"})
        self.assertFalse(ok)
        self.assertEqual(reason, "WRONG_DTB")

    def test_rejects_mismatched_modules(self):
        ok, reason = verify_artifact_metadata(**{**self.valid, "module_vermagic": "7.3.0-caihong-control"})
        self.assertFalse(ok)
        self.assertEqual(reason, "MODULE_VERMAGIC_MISMATCH")

    def test_rejects_wrong_root_label(self):
        ok, reason = verify_artifact_metadata(**{**self.valid, "cmdline": "root=/dev/sda14 rw"})
        self.assertFalse(ok)
        self.assertEqual(reason, "WRONG_ROOT_LABEL")

    def test_rejects_wrong_arch(self):
        ok, reason = verify_artifact_metadata(**{**self.valid, "elf_arch": "x86_64"})
        self.assertFalse(ok)
        self.assertEqual(reason, "WRONG_ARCH")

    def test_rejects_oversized_or_zero_boot(self):
        for bad_size in (0, HIST_BOOT_B_BYTES, HIST_BOOT_B_BYTES + 4096):
            ok, reason = verify_artifact_metadata(**{**self.valid, "boot_size": bad_size})
            self.assertFalse(ok)
            self.assertEqual(reason, "INVALID_BOOT_SIZE")


if __name__ == "__main__":
    unittest.main()
