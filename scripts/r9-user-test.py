"""Exercise the real first-boot script twice in the throwaway ARM container."""
import os
from pathlib import Path
import pwd
import secrets
import subprocess

if not Path("/r9-disposable").is_file() or Path("/run/systemd/container").read_text().strip() != "systemd-nspawn":
    raise SystemExit("Disposable test container required")
if os.geteuid() != 0:
    raise SystemExit("Run via the desktop test harness")
setup = "/usr/local/sbin/caihong-firstboot-setup.sh"
password = secrets.token_urlsafe(32)
entry = ("r9guest\n" + (password + "\n") * 2).encode()
# passwd reads from stdin when there is no controlling terminal.
p = subprocess.run([setup], input=entry, capture_output=True, timeout=40, start_new_session=True)
if password.encode() in p.stdout + p.stderr:
    raise RuntimeError("Firstboot exposed a test value")
if p.returncode != 0:
    raise RuntimeError(f"Firstboot failed with status {p.returncode}; output suppressed")
u = pwd.getpwnam("r9guest")
assert u.pw_uid >= 1000 and u.pw_dir == "/home/r9guest" and Path(u.pw_dir).is_dir()
assert subprocess.check_output(["passwd", "-S", "r9guest"]).split()[1] == b"P"
subprocess.run([setup], stdin=subprocess.DEVNULL, capture_output=True, check=True, timeout=8)
assert pwd.getpwnam("r9guest").pw_uid == u.pw_uid
print("R9_DISPOSABLE_FIRSTBOOT_AND_SECOND_RUN=PASS")
