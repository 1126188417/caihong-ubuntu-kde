"""Unit tests for hardened overlay/usr/local/sbin/caihong-firstboot-setup.sh."""
import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "overlay/usr/local/sbin/caihong-firstboot-setup.sh"


class TestFirstbootSetup(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.log = self.root / "ops.log"
        self.passwd_file = self.root / "passwd"
        self.passwd_file.write_text("root:x:0:0:root:/root:/bin/bash\nnobody:x:65534:65534::/nonexistent:/usr/sbin/nologin\n", encoding="utf-8")

        self.fake_useradd = self.root / "useradd"
        self.fake_useradd.write_text(f"#!/usr/bin/env bash\necho \"USERADD:$*\" >> \"{self.log}\"\nexit 0\n", encoding="utf-8")
        self.fake_userdel = self.root / "userdel"
        self.fake_userdel.write_text(f"#!/usr/bin/env bash\necho \"USERDEL:$*\" >> \"{self.log}\"\nexit 0\n", encoding="utf-8")
        self.fake_passwd = self.root / "passwd_cmd"
        self.fake_passwd.write_text(f"#!/usr/bin/env bash\necho \"PASSWD:$*\" >> \"{self.log}\"\nexit 0\n", encoding="utf-8")

        for p in (self.fake_useradd, self.fake_userdel, self.fake_passwd):
            p.chmod(p.stat().st_mode | stat.S_IXUSR)

    def tearDown(self):
        self.tmp.cleanup()

    def _run(self, stdin_text: str, passwd_script: str | None = None, max_attempts: int = 3):
        if passwd_script is not None:
            self.fake_passwd.write_text(passwd_script, encoding="utf-8")
            self.fake_passwd.chmod(self.fake_passwd.stat().st_mode | stat.S_IXUSR)
        env = os.environ.copy()
        env.update(
            {
                "CAIHONG_PASSWD_FILE": str(self.passwd_file),
                "CAIHONG_USERADD_CMD": str(self.fake_useradd),
                "CAIHONG_PASSWD_CMD": str(self.fake_passwd),
                "CAIHONG_USERDEL_CMD": str(self.fake_userdel),
                "CAIHONG_MAX_ATTEMPTS": str(max_attempts),
            }
        )
        return subprocess.run(
            ["bash", str(SCRIPT)],
            input=stdin_text,
            text=True,
            capture_output=True,
            env=env,
            check=False,
        )

    def test_skips_when_regular_user_already_exists(self):
        self.passwd_file.write_text("alice:x:1000:1000::/home/alice:/bin/bash\n", encoding="utf-8")
        proc = self._run("")
        self.assertEqual(proc.returncode, 0)
        self.assertFalse(self.log.exists())

    def test_retries_invalid_username_then_succeeds(self):
        proc = self._run("BadUser!\n123bad\ncaihong01\n")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        ops = self.log.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(ops), 2)
        self.assertIn("USERADD:-m -G sudo,video,audio,render,netdev,plugdev -s /bin/bash caihong01", ops[0])
        self.assertEqual(ops[1], "PASSWD:caihong01")

    def test_rolls_back_account_when_passwd_fails_repeatedly(self):
        fail_pw = f"#!/usr/bin/env bash\necho \"PASSWD_FAIL:$*\" >> \"{self.log}\"\nexit 1\n"
        proc = self._run("alice\n", passwd_script=fail_pw, max_attempts=1)
        self.assertNotEqual(proc.returncode, 0)
        ops = self.log.read_text(encoding="utf-8").splitlines()
        self.assertEqual(ops.count("PASSWD_FAIL:alice"), 3)
        self.assertIn("USERDEL:-r alice", ops)


if __name__ == "__main__":
    unittest.main()
