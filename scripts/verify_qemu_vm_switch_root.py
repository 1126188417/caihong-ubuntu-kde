#!/usr/bin/env python3
"""R9: Isolated ARM64 full-system VM (qemu-system-aarch64) PID 1 switch_root verification.

Boots a generic ARM64 virt Linux kernel with the REAL R7 trial initramfs (/init + trial_usb_guard.py +
paired TRIAL_UUID) and a temporary copy of the paired USB trial ext4 image attached via file-backed
virtual USB mass storage (qemu-xhci + usb-storage), alongside an independent file-backed simulated
internal disk (virtio-blk-pci). Zero host block devices, zero USB passthrough, zero real hardware.

Explicitly separates:
  - Generic ARM64 virt VM PID 1 /init -> switch_root -> systemd and service checks
  - SM8650 caihong real hardware USB-C / PMIC GLINK / ADSP / UFS / display (remains NOT_TESTED)
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple


VM_KERNEL_DEB_URL = "http://ports.ubuntu.com/ubuntu-ports/pool/main/l/linux-signed/linux-image-6.8.0-31-generic_6.8.0-31.31_arm64.deb"
VM_KERNEL_DEB_SHA256 = "7d0168a6ea0ebc7263fed3cce3dc45153ddd4e0e4a4b2737f74f0bd72cbaa292"
VM_MODULES_DEB_URL = "http://ports.ubuntu.com/ubuntu-ports/pool/main/l/linux/linux-modules-6.8.0-31-generic_6.8.0-31.31_arm64.deb"
VM_MODULES_DEB_SHA256 = "9586c56b4c20b61edad5c9d871ef9f83cd1a8575f2d31a589b7f110e60fe1016"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _find_bin(name: str) -> str:
    for d in ("/usr/sbin", "/sbin", "/usr/bin", "/bin"):
        cand = Path(d) / name
        if cand.is_file() and os.access(cand, os.X_OK):
            return str(cand)
    found = shutil.which(name)
    if not found:
        raise RuntimeError(f"Required binary not found: {name}")
    return found


def extract_raw_arm64_image(vmlinuz_path: Path, out_image: Path) -> str:
    """Extract raw uncompressed ARM64 Image (magic 'ARMd' at 0x38) from raw, gzip, or EFI zboot vmlinuz."""
    raw = vmlinuz_path.read_bytes()
    if len(raw) >= 0x3C and raw[0x38:0x3C] == b"ARM\x64":
        out_image.write_bytes(raw)
        return "raw_arm64_image"
    if raw[:2] == b"\x1f\x8b":
        dec = gzip.decompress(raw)
        if len(dec) >= 0x3C and dec[0x38:0x3C] == b"ARM\x64":
            out_image.write_bytes(dec)
            return "gzip_decompressed_arm64_image"
    # EFI zboot container: locate embedded gzip stream (\x1f\x8b\x08)
    gz_off = raw.find(b"\x1f\x8b\x08")
    if gz_off >= 0:
        dec = gzip.decompress(raw[gz_off:])
        if len(dec) >= 0x3C and dec[0x38:0x3C] == b"ARM\x64":
            out_image.write_bytes(dec)
            return f"zboot_gzip_decompressed_at_{gz_off}"
    raise RuntimeError(f"Could not extract raw ARM64 Image (magic ARMd at 0x38) from {vmlinuz_path}")


def _prepare_vm_initramfs(
    orig_cpio_zst: Path,
    vm_modules_root: Optional[Path],
    vm_krel: str,
    vm_config_path: Optional[Path],
    out_cpio_zst: Path,
    tmp: Path,
) -> Dict[str, object]:
    """Create a disposable VM-only copy of initramfs, adding ONLY modular VM xHCI/USB-storage/ext4 drivers if needed."""
    ir_dir = tmp / "vm-ir"
    ir_dir.mkdir(parents=True, exist_ok=True)
    raw_cpio = tmp / "vm-ir-in.cpio"
    subprocess.run([_find_bin("zstd"), "-dc", str(orig_cpio_zst), "-o", str(raw_cpio)], check=True, capture_output=True)
    with raw_cpio.open("rb") as fh:
        subprocess.run([_find_bin("cpio"), "-id", "--no-absolute-filenames"], stdin=fh, cwd=str(ir_dir), check=True, capture_output=True)

    # Determine which VM USB/storage drivers are modular in the generic virt kernel
    cfg_text = vm_config_path.read_text(encoding="utf-8", errors="replace") if (vm_config_path and vm_config_path.is_file()) else ""
    wanted_checks = [
        ("CONFIG_USB_XHCI_PCI", "xhci-pci"),
        ("CONFIG_USB_STORAGE", "usb-storage"),
        ("CONFIG_BLK_DEV_SD", "sd_mod"),
        ("CONFIG_EXT4_FS", "ext4"),
    ]
    modular_vm_drivers: List[str] = []
    for sym, mod_name in wanted_checks:
        if f"{sym}=m" in cfg_text:
            modular_vm_drivers.append(mod_name)

    staged_vm_modules: List[str] = []
    if modular_vm_drivers and vm_modules_root and (vm_modules_root / "modules.dep").is_file():
        dep_map: Dict[str, List[str]] = {}
        stem_to_rel: Dict[str, str] = {}
        for ln in (vm_modules_root / "modules.dep").read_text(encoding="utf-8", errors="replace").splitlines():
            if ":" not in ln:
                continue
            lhs, rhs = ln.split(":", 1)
            lhs = lhs.strip()
            deps = [d.strip() for d in rhs.split() if d.strip()]
            dep_map[lhs] = deps
            stem = Path(lhs).name.split(".ko", 1)[0]
            stem_to_rel[stem] = lhs
            stem_to_rel[stem.replace("-", "_")] = lhs
            stem_to_rel[stem.replace("_", "-")] = lhs

        closure: List[str] = []
        seen = set()
        stack: List[str] = []
        for m in modular_vm_drivers:
            rel = stem_to_rel.get(m) or stem_to_rel.get(m.replace("-", "_"))
            if rel:
                stack.append(rel)
        while stack:
            cur = stack.pop()
            if cur in seen:
                continue
            seen.add(cur)
            closure.append(cur)
            for d in dep_map.get(cur, []):
                stack.append(d)

        dst_mod_root = ir_dir / "lib/modules" / vm_krel
        dst_mod_root.mkdir(parents=True, exist_ok=True)
        norm_dep_lines: List[str] = []
        for rel in closure:
            src_ko = vm_modules_root / rel
            if not src_ko.is_file():
                continue
            # Decompress .ko.zst -> .ko so busybox modprobe can load directly without zstd lib
            if rel.endswith(".ko.zst"):
                norm_rel = rel[:-4]
                dst_ko = dst_mod_root / norm_rel
                dst_ko.parent.mkdir(parents=True, exist_ok=True)
                subprocess.run([_find_bin("zstd"), "-dc", str(src_ko), "-o", str(dst_ko)], check=True, capture_output=True)
            else:
                norm_rel = rel
                dst_ko = dst_mod_root / norm_rel
                dst_ko.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src_ko, dst_ko)
            staged_vm_modules.append(norm_rel)
            norm_deps = [d[:-4] if d.endswith(".ko.zst") else d for d in dep_map.get(rel, [])]
            norm_dep_lines.append(f"{norm_rel}: {' '.join(norm_deps)}".rstrip())

        if not staged_vm_modules:
            raise RuntimeError(f"Expected modular VM drivers {modular_vm_drivers} for {vm_krel} but staged 0 .ko files")
        (dst_mod_root / "modules.dep").write_text("\n".join(norm_dep_lines) + "\n", encoding="utf-8")
        for meta_name in ("modules.order", "modules.builtin", "modules.builtin.modinfo"):
            if (vm_modules_root / meta_name).is_file():
                shutil.copy2(vm_modules_root / meta_name, dst_mod_root / meta_name)
        # Generate binary indexes (modules.dep.bin etc.) required by kmod modprobe in the initramfs
        subprocess.run([_find_bin("depmod"), "-b", str(ir_dir), vm_krel], check=True, capture_output=True)
        if not (dst_mod_root / "modules.dep.bin").is_file():
            raise RuntimeError(f"depmod failed to produce {dst_mod_root / 'modules.dep.bin'}")
        mod_list_p = ir_dir / "etc/trial-initramfs-modules.list"
        existing = [ln.strip() for ln in mod_list_p.read_text(encoding="utf-8").splitlines() if ln.strip() and not ln.strip().startswith("#")] if mod_list_p.is_file() else []
        for m in modular_vm_drivers:
            if m not in existing:
                existing.append(m)
        mod_list_p.write_text("\n".join(existing) + "\n", encoding="utf-8")

    # Detect actual modprobe implementation inside the initramfs (kmod vs BusyBox)
    mp_path = ir_dir / "sbin/modprobe"
    if mp_path.is_symlink() and "busybox" in os.readlink(mp_path):
        modprobe_impl = f"busybox_symlink:{os.readlink(mp_path)}"
    elif mp_path.is_file():
        modprobe_impl = "kmod_elf"
    else:
        modprobe_impl = "missing"

    def _run_modprobe_dry_run(root_dir: Path) -> Dict[str, List[str]]:
        """Read-only modprobe dry-run (--show-depends -n) against isolated module dir; never loads host modules."""
        out: Dict[str, List[str]] = {}
        mp_bin = _find_bin("modprobe")
        for m in modular_vm_drivers:
            proc = subprocess.run(
                [mp_bin, "-n", "--show-depends", "-d", str(root_dir), "-S", vm_krel, m],
                capture_output=True,
                text=True,
                check=False,
            )
            if proc.returncode != 0 or not proc.stdout.strip():
                raise RuntimeError(
                    f"modprobe dry-run failed for '{m}' in {root_dir} (rc={proc.returncode}): "
                    f"stdout={proc.stdout.strip()} stderr={proc.stderr.strip()}"
                )
            out[m] = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]
        return out

    pre_pack_dry_run = _run_modprobe_dry_run(ir_dir) if modular_vm_drivers else {}

    # Repack VM-only initramfs (zstd)
    out_raw = tmp / "vm-ir-out.cpio"
    rel_list = subprocess.check_output(["find", ".", "-mindepth", "1"], cwd=str(ir_dir), text=True)
    sorted_list = "\n".join(sorted(ln for ln in rel_list.splitlines() if ln)) + "\n"
    with out_raw.open("wb") as fh_out:
        subprocess.run([_find_bin("cpio"), "-o", "-H", "newc", "--quiet"], input=sorted_list.encode("utf-8"), stdout=fh_out, cwd=str(ir_dir), check=True)
    subprocess.run([_find_bin("zstd"), "-T0", "-3", "-f", str(out_raw), "-o", str(out_cpio_zst)], check=True, capture_output=True)

    # Re-unpack into fresh isolated directory and verify modprobe dry-run post-repack
    verify_dir = tmp / "vm-ir-post-verify"
    verify_dir.mkdir(parents=True, exist_ok=True)
    verify_raw = tmp / "vm-ir-post-verify.cpio"
    subprocess.run([_find_bin("zstd"), "-dc", str(out_cpio_zst), "-o", str(verify_raw)], check=True, capture_output=True)
    with verify_raw.open("rb") as fh:
        subprocess.run([_find_bin("cpio"), "-id", "--no-absolute-filenames"], stdin=fh, cwd=str(verify_dir), check=True, capture_output=True)
    post_repack_dry_run = _run_modprobe_dry_run(verify_dir) if modular_vm_drivers else {}

    return {
        "initramfs_modprobe_impl": modprobe_impl,
        "vm_kernel_release": vm_krel,
        "vm_modular_drivers_added": modular_vm_drivers,
        "vm_staged_ko_count": len(staged_vm_modules),
        "vm_staged_kos": staged_vm_modules,
        "modules_dep_bin_present": (verify_dir / "lib/modules" / vm_krel / "modules.dep.bin").is_file(),
        "pre_pack_modprobe_dry_run": pre_pack_dry_run,
        "post_repack_modprobe_dry_run": post_repack_dry_run,
    }


def _create_simulated_internal_disk(path: Path) -> str:
    """Create a 32 MiB ext4 image simulating internal UFS userdata (never mounted or written by trial boot)."""
    subprocess.run(["truncate", "-s", "32M", str(path)], check=True)
    with tempfile.TemporaryDirectory(prefix="caihong-sim-ufs-") as td:
        d = Path(td)
        (d / "ARCH-SENTINEL.txt").write_text("SIMULATED-INTERNAL-UFS-DO-NOT-TOUCH\n", encoding="utf-8")
        subprocess.run(
            [_find_bin("mke2fs"), "-q", "-t", "ext4", "-b", "4096", "-L", "userdata", "-d", str(d), str(path)],
            check=True,
            capture_output=True,
        )
    return sha256_file(path)


def _qmp_hotplug_usb(sock_path: Path, usb_img_path: Path) -> Tuple[bool, str]:
    """Attach a file-backed virtual USB mass storage device via QEMU QMP after /init starts polling."""
    try:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(10.0)
        s.connect(str(sock_path))
        buf = s.recv(4096)  # greeting
        s.sendall(json.dumps({"execute": "qmp_capabilities"}).encode() + b"\n")
        buf += s.recv(4096)
        s.sendall(json.dumps({
            "execute": "blockdev-add",
            "arguments": {
                "driver": "raw",
                "node-name": "delayed_usb_node",
                "file": {"driver": "file", "filename": str(usb_img_path)},
            },
        }).encode() + b"\n")
        buf += s.recv(4096)
        s.sendall(json.dumps({
            "execute": "device_add",
            "arguments": {
                "driver": "usb-storage",
                "id": "delayed_usb0",
                "drive": "delayed_usb_node",
                "bus": "xhci.0",
            },
        }).encode() + b"\n")
        buf += s.recv(4096)
        s.close()
        if b'"error"' in buf:
            return False, buf.decode("utf-8", errors="replace")[-400:]
        return True, buf.decode("utf-8", errors="replace")[:400]
    except Exception as exc:
        return False, str(exc)


def service_evidence(lines: List[str]) -> dict:
    """Use result messages, never infer startup from unit names or the login prompt."""
    text = re.sub(r"\x1b\[[0-9;]*[a-zA-Z]", "", "\n".join(lines))
    units = {
        "system_bus": ("dbus.service", "dbus-broker.service"),
        "network_manager": ("NetworkManager.service",),
        "wpa_supplicant": ("wpa_supplicant.service",),
    }
    started = {}
    failures = []
    for group, aliases in units.items():
        pattern = "(?:" + "|".join(re.escape(name) for name in aliases) + ")"
        started[group] = bool(re.search(r"\bStarted " + pattern + r"(?=[ .\n]|$)", text))
        for line in text.splitlines():
            if re.search(r"(?:Failed to start |Dependency failed for |Start request repeated too quickly.*)" + pattern
                         + "|" + pattern + r": (?:Failed with result|Main process exited|Start request repeated)",line):
                failures.append(line[:300])
    fatal = [x[:300] for x in text.splitlines() if "stack smashing detected" in x or "Kernel panic" in x]
    return {"started": started, "failures": failures[-15:], "fatal": fatal[-8:],
            "firstboot_requested": "Starting caihong-firstboot.service" in text,
            "zram_kernel_module_missing": "Failed to find module 'zram'" in text or 'modprobe "zram" failed' in text,
            "passed": all(started.values()) and not failures and not fatal}


def _run_vm_case(
    name: str,
    qemu_bin: str,
    kernel_img: Path,
    initrd_img: Path,
    cmdline: str,
    internal_disk: Path,
    usb_disks: List[Path],
    timeout_secs: int,
    stop_patterns: List[str],
    delayed_usb_disk: Optional[Path] = None,
    tmp: Optional[Path] = None,
    attach_usb_kbd: bool = False,
    check_services: bool = False,
) -> Dict[str, object]:
    """Launch isolated qemu-system-aarch64 TCG VM, stream serial log, optionally hotplug USB via QMP, and verify internal disk hash."""
    print(f"[vm] Starting {name}, deadline {timeout_secs}s", flush=True)
    sha_before = sha256_file(internal_disk)
    cmd = [
        qemu_bin,
        "-machine", "virt",
        "-cpu", "cortex-a57",
        "-smp", "2",
        "-m", "1536",
        "-nographic",
        "-no-reboot",
        "-nic", "none",
        "-kernel", str(kernel_img),
        "-initrd", str(initrd_img),
        "-append", cmdline,
        "-device", "qemu-xhci,id=xhci",
        "-drive", f"if=none,id=internal_ufs,file={internal_disk},format=raw",
        "-device", "virtio-blk-pci,drive=internal_ufs",
    ]
    for idx, ud in enumerate(usb_disks):
        cmd.extend([
            "-drive", f"if=none,id=usbstick{idx},file={ud},format=raw",
            "-device", f"usb-storage,drive=usbstick{idx},bus=xhci.0",
        ])
    if attach_usb_kbd:
        cmd.extend(["-device", "usb-kbd,bus=xhci.0"])

    qmp_sock: Optional[Path] = None
    if delayed_usb_disk is not None and tmp is not None:
        qmp_sock = tmp / f"qmp-{name}.sock"
        if qmp_sock.exists():
            qmp_sock.unlink()
        cmd.extend(["-qmp", f"unix:{qmp_sock},server=on,wait=off"])

    t0 = time.monotonic()
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, bufsize=0)
    lines: List[str] = []
    hotplug_attempted = False
    hotplugged = False
    hotplug_note = ""
    stop_hit: Optional[str] = None
    pid1_init_seen = False
    usb_root_selected_line = ""
    switch_root_seen = False
    systemd_pid1_seen = False
    multi_user_reached = False
    login_prompt_seen = False
    sddm_seen = False
    plasma_seen = False
    usb_kbd_enumerated = False
    fail_closed_line = ""

    import select
    assert proc.stdout is not None
    fd = proc.stdout.fileno()
    os.set_blocking(fd, False)
    pending = b""

    def _process_text_line(clean: str) -> None:
        nonlocal pid1_init_seen, usb_root_selected_line, switch_root_seen
        nonlocal systemd_pid1_seen, multi_user_reached, login_prompt_seen
        nonlocal sddm_seen, plasma_seen, usb_kbd_enumerated, fail_closed_line
        nonlocal hotplugged, hotplug_note, stop_hit, hotplug_attempted
        if "[caihong-trial-init] PID=1 starting" in clean:
            pid1_init_seen = True
        if "verified USB root=" in clean:
            usb_root_selected_line = clean
        if "executing switch_root" in clean:
            switch_root_seen = True
        if re.search(r"systemd\[1\]:", clean):
            systemd_pid1_seen = True
        if "Reached target multi-user.target" in clean or "Reached target Multi-User System" in clean:
            multi_user_reached = True
        if "login:" in clean:
            login_prompt_seen = True
        if "sddm" in clean.lower():
            sddm_seen = True
        if "plasmashell" in clean.lower() or "startplasma" in clean.lower():
            plasma_seen = True
        if "QEMU USB Keyboard" in clean and ("Product:" in clean or "input:" in clean):
            usb_kbd_enumerated = True
        if re.search(r"FAIL-CLOSED \[[A-Z_0-9]+\]", clean) and not fail_closed_line:
            fail_closed_line = clean

        if delayed_usb_disk is not None and qmp_sock and pid1_init_seen and not hotplug_attempted:
            hotplug_attempted = True
            time.sleep(2.5)
            hotplugged, hotplug_note = _qmp_hotplug_usb(qmp_sock, delayed_usb_disk)

        if check_services and login_prompt_seen and systemd_pid1_seen and not stop_hit:
            state = service_evidence(lines)
            if state["passed"] or state["failures"] or state["fatal"]:
                stop_hit = "service evidence and login"
        if not stop_hit:
            for pat in stop_patterns:
                if pat == "FAIL-CLOSED [" and not fail_closed_line:
                    continue
                if pat in clean:
                    stop_hit = pat
                    break

    try:
        while True:
            elapsed = time.monotonic() - t0
            if elapsed >= timeout_secs:
                if pending:
                    lines.append(pending.decode("utf-8", errors="replace"))
                break
            rlist, _, _ = select.select([fd], [], [], 0.5)
            if rlist:
                try:
                    chunk = os.read(fd, 4096)
                except BlockingIOError:
                    chunk = b""
                if not chunk:
                    if proc.poll() is not None:
                        break
                    continue
                pending += chunk
                while b"\n" in pending:
                    raw_ln, pending = pending.split(b"\n", 1)
                    clean = raw_ln.decode("utf-8", errors="replace").rstrip("\r")
                    lines.append(clean)
                    _process_text_line(clean)
                # Also inspect partial prompt lines without trailing newline (e.g. 'login: ')
                if pending:
                    partial = pending.decode("utf-8", errors="replace").rstrip("\r")
                    _process_text_line(partial)
                if stop_hit:
                    if pending:
                        lines.append(pending.decode("utf-8", errors="replace").rstrip("\r"))
                        pending = b""
                    break
            elif proc.poll() is not None:
                if pending:
                    clean = pending.decode("utf-8", errors="replace").rstrip("\r")
                    lines.append(clean)
                    _process_text_line(clean)
                    pending = b""
                break
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)

    proc.stdout.close()
    elapsed = round(time.monotonic() - t0, 2)
    print(f"[vm] {name} elapsed={elapsed}s switch_root={switch_root_seen} systemd={systemd_pid1_seen} stop={stop_hit!r} reason={fail_closed_line[:160]!r}", flush=True)
    health = service_evidence(lines) if check_services else None
    if health is not None:
        print("[r9-services]", json.dumps(health), flush=True)
    sha_after = sha256_file(internal_disk)
    # Extract key serial summary lines (initramfs + systemd + errors)
    interesting = [
        ln for ln in lines
        if any(tok in ln for tok in (
            "Linux version", "[caihong-trial-init]", "usb-storage", "sd ", "systemd[1]:",
            "Reached target", "FAIL-CLOSED", "Kernel panic", "login:", "Mounted ", "switch_root"
        ))
    ]
    return {
        "case": name,
        "elapsed_secs": elapsed,
        "cmdline": cmdline,
        "pid1_init_seen": pid1_init_seen,
        "usb_root_selected_line": usb_root_selected_line,
        "switch_root_seen": switch_root_seen,
        "systemd_pid1_seen": systemd_pid1_seen,
        "reached_multi_user_target": multi_user_reached,
        "login_prompt_seen": login_prompt_seen,
        "sddm_log_hint": sddm_seen, "sddm_session": "NOT_TESTED",
        "plasma_log_hint": plasma_seen, "plasma_session": "NOT_TESTED",
        "usb_kbd_attached_same_bus": attach_usb_kbd,
        "usb_kbd_key_events": "NOT_TESTED",
        "usb_kbd_enumerated": usb_kbd_enumerated if attach_usb_kbd else None,
        "fail_closed_line": fail_closed_line,
        "stop_pattern_hit": stop_hit,
        "delayed_usb_hotplugged": hotplugged if delayed_usb_disk else None,
        "delayed_usb_hotplug_note": hotplug_note if delayed_usb_disk else None,
        "simulated_internal_disk": {
            "sha256_before": sha_before,
            "sha256_after": sha_after,
            "final_content_unchanged": (sha_before == sha_after),
            "zero_reads_note": "An equal final SHA256 shows no persistent content change. It cannot exclude transient writes; zero blkid/mount reads on non-USB disks is enforced by sysfs-first filtering in /init and trial_usb_guard.py (not provable from disk hash alone).",
        },
        "service_health": health,
        "serial_total_lines": len(lines),
        "serial_summary_lines": interesting[:60],
        "serial_tail_lines": lines[-300:] if check_services else lines[-25:],
    }


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="R9: Isolated qemu-system-aarch64 PID 1 switch_root verification")
    ap.add_argument("--trial-dir", type=Path, required=True)
    ap.add_argument("--vm-kernel-deb", type=Path, required=True)
    ap.add_argument("--vm-modules-deb", type=Path, default=None)
    ap.add_argument("--report-out", type=Path, required=True)
    args = ap.parse_args(argv)

    qemu_bin = shutil.which("qemu-system-aarch64")
    if not qemu_bin:
        rep = {
            "vm_verification_executed": False,
            "first_failure_point": "qemu-system-aarch64 not installed on host",
            "hardware_test": "NOT_TESTED",
            "trial_boot_hardware_test": "NOT_TESTED",
        }
        args.report_out.parent.mkdir(parents=True, exist_ok=True)
        args.report_out.write_text(json.dumps(rep, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(json.dumps(rep, indent=2, ensure_ascii=False))
        return 1

    manifest = json.loads((args.trial_dir / "trial-initramfs-manifest.json").read_text(encoding="utf-8"))
    trial_uuid = manifest["trial_uuid"]
    orig_cpio_zst = args.trial_dir / "initramfs-trial-usb.cpio.zst"
    orig_rootfs_zst = args.trial_dir / "ubuntu-caihong-trial-usb-arm64.ext4.img.zst"

    with tempfile.TemporaryDirectory(prefix="caihong-qemu-vm-") as td:
        tmp = Path(td)
        # 1. Extract VM generic ARM64 kernel + modules
        k_ex = tmp / "vm-k-ex"
        k_ex.mkdir()
        subprocess.run(["dpkg-deb", "-x", str(args.vm_kernel_deb), str(k_ex)], check=True)
        vmlinuz = next(k_ex.rglob("vmlinuz-*"))
        vm_krel = vmlinuz.name.replace("vmlinuz-", "", 1)
        raw_kernel = tmp / "Image"
        k_extract_mode = extract_raw_arm64_image(vmlinuz, raw_kernel)

        vm_mod_root: Optional[Path] = None
        vm_cfg_path: Optional[Path] = None
        if args.vm_modules_deb and args.vm_modules_deb.is_file():
            m_ex = tmp / "vm-m-ex"
            m_ex.mkdir()
            subprocess.run(["dpkg-deb", "-x", str(args.vm_modules_deb), str(m_ex)], check=True)
            for cand in (m_ex / "lib/modules" / vm_krel, m_ex / "usr/lib/modules" / vm_krel):
                if cand.is_dir():
                    vm_mod_root = cand
                    if not (cand / "modules.dep").is_file():
                        depmod_bin = _find_bin("depmod")
                        base_dir = cand.parent.parent.parent  # m_ex (or m_ex/usr)
                        subprocess.run([depmod_bin, "-b", str(base_dir), vm_krel], check=True, capture_output=True)
                    break
            for cfg in m_ex.rglob("config-*"):
                if cfg.is_file():
                    vm_cfg_path = cfg
                    break

        vm_initrd = tmp / "vm-initramfs.cpio.zst"
        ir_prep = _prepare_vm_initramfs(orig_cpio_zst, vm_mod_root, vm_krel, vm_cfg_path, vm_initrd, tmp)

        # 2. Decompress trial ext4 image into temporary raw copy (and duplicate copy for dup-UUID test)
        usb_raw_base = tmp / "trial-usb-base.ext4"
        subprocess.run([_find_bin("zstd"), "-dc", str(orig_rootfs_zst), "-o", str(usb_raw_base)], check=True, capture_output=True)

        sim_internal = tmp / "sim-internal-ufs.ext4"
        _create_simulated_internal_disk(sim_internal)

        base_cmd_ok = f"console=ttyAMA0 ro caihong.trial_usb=1 caihong.trial_uuid={trial_uuid} systemd.gpt_auto=0 rd.fstab=0 systemd.unit=multi-user.target"
        base_cmd_bad_uuid = "console=ttyAMA0 ro caihong.trial_usb=1 caihong.trial_uuid=11111111-2222-4333-8444-555555555555 systemd.gpt_auto=0 rd.fstab=0"

        # Case 1: Positive PID 1 /init -> USB mount -> switch_root -> systemd -> multi-user.target
        usb_pos = tmp / "usb-pos.ext4"
        shutil.copy2(usb_raw_base, usb_pos)
        res_pos = _run_vm_case(
            "vm_positive_pid1_switch_root",
            qemu_bin, raw_kernel, vm_initrd,
            base_cmd_ok + " systemd.log_color=no systemd.show_status=yes systemd.journald.forward_to_console=1 systemd.journald.max_level_console=info",
            sim_internal,
            usb_disks=[usb_pos],
            timeout_secs=300,
            stop_patterns=["Kernel panic", "FAIL-CLOSED ["],
            attach_usb_kbd=True, check_services=True,
        )

        usb_pos.unlink()

        # Case 2: Negative — No USB drive attached (only simulated internal disk)
        res_no_usb = _run_vm_case(
            "vm_negative_no_usb",
            qemu_bin, raw_kernel, vm_initrd, base_cmd_ok, sim_internal,
            usb_disks=[],
            timeout_secs=100,
            stop_patterns=["FAIL-CLOSED ["],
        )

        # Case 3: Negative — Wrong UUID in cmdline
        usb_wrong = tmp / "usb-wrong.ext4"
        shutil.copy2(usb_raw_base, usb_wrong)
        res_wrong_uuid = _run_vm_case(
            "vm_negative_wrong_uuid",
            qemu_bin, raw_kernel, vm_initrd, base_cmd_bad_uuid, sim_internal,
            usb_disks=[usb_wrong],
            timeout_secs=100,
            stop_patterns=["FAIL-CLOSED ["],
        )

        usb_wrong.unlink()

        # Case 4: Negative — Duplicate UUID on two USB drives
        usb_dup1 = tmp / "usb-dup1.ext4"
        usb_dup2 = tmp / "usb-dup2.ext4"
        shutil.copy2(usb_raw_base, usb_dup1)
        shutil.copy2(usb_raw_base, usb_dup2)
        res_dup_uuid = _run_vm_case(
            "vm_negative_duplicate_uuid_two_usb",
            qemu_bin, raw_kernel, vm_initrd, base_cmd_ok, sim_internal,
            usb_disks=[usb_dup1, usb_dup2],
            timeout_secs=100,
            stop_patterns=["FAIL-CLOSED ["],
        )

        usb_dup1.unlink()
        usb_dup2.unlink()

        # Case 5: Delayed USB hotplug via QMP after /init starts polling
        usb_delayed = tmp / "usb-delayed.ext4"
        shutil.copy2(usb_raw_base, usb_delayed)
        res_delayed = _run_vm_case(
            "vm_delayed_usb_hotplug_switch_root",
            qemu_bin, raw_kernel, vm_initrd, base_cmd_ok, sim_internal,
            usb_disks=[],
            timeout_secs=120,
            stop_patterns=["systemd[1]:"],
            delayed_usb_disk=usb_delayed,
            tmp=tmp,
        )

    pos_ok = bool(
        res_pos["pid1_init_seen"]
        and res_pos["usb_kbd_enumerated"]
        and res_pos["login_prompt_seen"]
        and res_pos["service_health"]["passed"]
        and res_pos["usb_root_selected_line"]
        and res_pos["switch_root_seen"]
        and res_pos["systemd_pid1_seen"]
        and res_pos["simulated_internal_disk"]["final_content_unchanged"]
    )
    no_usb_ok = bool(
        "USB_NOT_FOUND" in res_no_usb["fail_closed_line"]
        and res_no_usb["pid1_init_seen"]
        and not res_no_usb["switch_root_seen"]
        and not res_no_usb["systemd_pid1_seen"]
        and res_no_usb["simulated_internal_disk"]["final_content_unchanged"]
    )
    wrong_uuid_ok = bool(
        "USB_NOT_FOUND" in res_wrong_uuid["fail_closed_line"]
        and res_wrong_uuid["pid1_init_seen"]
        and not res_wrong_uuid["switch_root_seen"]
        and not res_wrong_uuid["systemd_pid1_seen"]
        and res_wrong_uuid["simulated_internal_disk"]["final_content_unchanged"]
    )
    dup_uuid_ok = bool(
        "ISOLATION_REJECTED" in res_dup_uuid["fail_closed_line"]
        and res_dup_uuid["pid1_init_seen"]
        and not res_dup_uuid["switch_root_seen"]
        and not res_dup_uuid["systemd_pid1_seen"]
        and res_dup_uuid["simulated_internal_disk"]["final_content_unchanged"]
    )
    delayed_ok = bool(
        res_delayed["delayed_usb_hotplugged"]
        and res_delayed["pid1_init_seen"]
        and res_delayed["usb_root_selected_line"]
        and res_delayed["switch_root_seen"]
        and res_delayed["systemd_pid1_seen"]
        and res_delayed["simulated_internal_disk"]["final_content_unchanged"]
    )

    all_passed = pos_ok and no_usb_ok and wrong_uuid_ok and dup_uuid_ok and delayed_ok
    first_failure = None
    for lbl, ok, res in (
        ("vm_positive_pid1_switch_root", pos_ok, res_pos),
        ("vm_negative_no_usb", no_usb_ok, res_no_usb),
        ("vm_negative_wrong_uuid", wrong_uuid_ok, res_wrong_uuid),
        ("vm_negative_duplicate_uuid_two_usb", dup_uuid_ok, res_dup_uuid),
        ("vm_delayed_usb_hotplug_switch_root", delayed_ok, res_delayed),
    ):
        if not ok:
            first_failure = {"case": lbl, "tail": res["serial_tail_lines"][-10:]}
            break

    report = {
        "vm_verification_executed": True,
        "vm_service_checks_passed": res_pos["service_health"]["passed"],
        "wifi_association": "NOT_TESTED",
        "display_manager_login": "NOT_TESTED",
        "all_cases_passed": all_passed,
        "first_failure_point": first_failure,
        "hardware_equivalence_disclaimer": (
            "Generic qemu-system-aarch64 -M virt TCG VM proves real PID 1 /init, sysfs USB filtering, "
            "switch_root, and systemd PID 1 handoff ONLY. It does NOT verify SM8650 DWC3/PM8550B/ADSP/PMIC GLINK/"
            "USB-C VBUS/UFS/display hardware behavior."
        ),
        "hardware_test": "NOT_TESTED",
        "trial_boot_hardware_test": "NOT_TESTED",
        "arch_restore": "NOT_VERIFIED",
        "device_write_authorized": False,
        "vm_only_differences": {
            "machine": "qemu-system-aarch64 -M virt -cpu cortex-a57 (TCG)",
            "console_param": "console=ttyAMA0 (replaces console=tty0 for VM serial capture)",
            "systemd_unit_override": "systemd.unit=multi-user.target (no SM8650 GPU/panel in virt VM)",
            "vm_kernel_deb": args.vm_kernel_deb.name,
            "vm_kernel_extract_mode": k_extract_mode,
            "vm_initramfs_prep": ir_prep,
        },
        "case_verdicts": {
            "vm_positive_pid1_switch_root": pos_ok,
            "vm_positive_reached_multi_user_target": res_pos["reached_multi_user_target"],
            "vm_negative_no_usb": no_usb_ok,
            "vm_negative_wrong_uuid": wrong_uuid_ok,
            "vm_negative_duplicate_uuid_two_usb": dup_uuid_ok,
            "vm_delayed_usb_hotplug_switch_root": delayed_ok,
        },
        "cases": {
            "positive": res_pos,
            "negative_no_usb": res_no_usb,
            "negative_wrong_uuid": res_wrong_uuid,
            "negative_duplicate_uuid": res_dup_uuid,
            "delayed_usb_hotplug": res_delayed,
        },
    }

    args.report_out.parent.mkdir(parents=True, exist_ok=True)
    args.report_out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(report["case_verdicts"], indent=2, ensure_ascii=False))
    if not all_passed and first_failure is not None:
        print("FIRST_FAILURE:", json.dumps(first_failure, indent=2, ensure_ascii=False))
    return 0 if all_passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
