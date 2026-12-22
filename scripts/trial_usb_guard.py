#!/usr/bin/env python3
"""Production USB trial-root isolation guard for OnePlus Pad Pro (caihong).

R3 upgrades:
- Adds `enumerate-select` mode that walks <sysfs-root>/class/block directly,
  queries blkid metadata across ALL attached block devices, enforces unique UUID
  and USB physical bus topology, and BINDS marker verification directly to the
  resolved /dev/<dev_name> via a read-only temporary mount (no caller-supplied
  unverified mount_probe_dir).
- Fail-closed on every error path: NEVER falls back to PARTLABEL=userdata or
  internal UFS storage.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Dict, List, Optional

MARKER_FILENAME = ".caihong-ubuntu-trial-root"


class TrialIsolationError(RuntimeError):
    def __init__(self, code: str, message: str):
        super().__init__(f"[{code}] {message}")
        self.code = code
        self.message = message


def _base_block_name(dev_name: str) -> str:
    m = re.match(r"^(sd[a-z]+)\d+$", dev_name)
    if m:
        return m.group(1)
    m = re.match(r"^(nvme\d+n\d+|mmcblk\d+)p\d+$", dev_name)
    if m:
        return m.group(1)
    return dev_name


def classify_block_transport(dev_name: str, sysfs_root: Path) -> Dict[str, object]:
    """Inspect sysfs topology for a block device without relying on /dev/sda naming."""
    block_dir = sysfs_root / "class" / "block"
    entry = block_dir / dev_name
    if not entry.exists():
        raise TrialIsolationError("SYSFS_MISSING", f"Block device '{dev_name}' not found under {block_dir}")

    dev_link = entry / "device"
    if not dev_link.exists():
        parent_name = _base_block_name(dev_name)
        parent_entry = block_dir / parent_name
        if (parent_entry / "device").exists():
            dev_link = parent_entry / "device"

    resolved_path = str(dev_link.resolve() if dev_link.exists() else entry.resolve()).lower()
    uevent_text = ""
    for candidate in (dev_link / "uevent", entry / "uevent"):
        if candidate.is_file():
            uevent_text += "\n" + candidate.read_text(encoding="utf-8", errors="replace").lower()

    is_usb = ("/usb" in resolved_path) or ("id_bus=usb" in uevent_text) or ("subsystem=usb" in uevent_text)
    has_internal_ufs = any(tok in resolved_path for tok in ("ufshc", "/ufs/", "1d84000.ufshc")) or ("ufshc" in uevent_text)
    has_internal_other = any(tok in resolved_path for tok in ("mmc_host", "nvme"))

    if has_internal_ufs or (has_internal_other and not is_usb):
        transport = "internal_ufs" if has_internal_ufs else "internal_storage"
    elif is_usb:
        transport = "usb"
    else:
        transport = "unknown"

    return {
        "dev_name": dev_name,
        "resolved_sysfs_path": resolved_path,
        "transport": transport,
        "is_usb": is_usb and not has_internal_ufs,
    }


def load_marker_file(marker_path: Path) -> Dict[str, str]:
    if not marker_path.is_file():
        raise TrialIsolationError("MARKER_MISSING", f"Trial root marker missing: {marker_path}")
    data: Dict[str, str] = {}
    for line in marker_path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        data[k.strip()] = v.strip()
    return data


def _verify_marker_dict(marker: Dict[str, str], expected_uuid: str) -> None:
    if marker.get("TRIAL_UUID", "").lower() != expected_uuid.lower():
        raise TrialIsolationError(
            "MARKER_UUID_MISMATCH",
            f"Marker TRIAL_UUID ({marker.get('TRIAL_UUID')!r}) != expected ({expected_uuid!r})",
        )
    if marker.get("ISOLATED_FROM_INTERNAL_UFS") != "1":
        raise TrialIsolationError(
            "MARKER_ISOLATION_FLAG_MISSING",
            f"Marker {MARKER_FILENAME} does not assert ISOLATED_FROM_INTERNAL_UFS=1",
        )


def select_isolated_usb_root(
    expected_uuid: str,
    candidates: List[Dict[str, str]],
    sysfs_root: Path,
) -> Dict[str, object]:
    """Select the unique, USB-attached, marker-verified trial root partition from an inventory."""
    if not expected_uuid or not re.match(r"^[0-9a-fA-F-]{8,64}$", expected_uuid):
        raise TrialIsolationError("UUID_INVALID", f"Invalid expected trial UUID: {expected_uuid!r}")

    matches = [c for c in candidates if c.get("uuid", "").lower() == expected_uuid.lower()]
    if len(matches) == 0:
        raise TrialIsolationError(
            "UUID_NOT_FOUND",
            f"Expected trial UUID '{expected_uuid}' not found on any attached block device; refusing fallback.",
        )
    if len(matches) > 1:
        devs = [m.get("dev_name", "?") for m in matches]
        raise TrialIsolationError(
            "UUID_DUPLICATE",
            f"Duplicate UUID '{expected_uuid}' detected across multiple devices {devs}; refusing ambiguous boot.",
        )

    chosen = matches[0]
    dev_name = chosen.get("dev_name", "")
    partlabel = chosen.get("partlabel", "").lower()
    if partlabel == "userdata":
        raise TrialIsolationError(
            "INTERNAL_USERDATA_FORBIDDEN",
            f"Device '{dev_name}' carries forbidden PARTLABEL=userdata; refusing to boot as trial root.",
        )

    transport_info = classify_block_transport(dev_name, sysfs_root)
    if not transport_info["is_usb"]:
        raise TrialIsolationError(
            "NON_USB_TRANSPORT",
            f"Device '{dev_name}' is not on USB transport (detected: {transport_info['transport']}, "
            f"sysfs: {transport_info['resolved_sysfs_path']}); refusing internal/unknown storage.",
        )

    probe_dir = Path(chosen.get("mount_probe_dir", ""))
    marker = load_marker_file(probe_dir / MARKER_FILENAME)
    _verify_marker_dict(marker, expected_uuid)

    return {
        "selected_device": f"/dev/{dev_name}",
        "uuid": expected_uuid,
        "transport": transport_info["transport"],
        "resolved_sysfs_path": transport_info["resolved_sysfs_path"],
        "marker_verified": True,
        "internal_ufs_touched": False,
    }


def parse_blkid_export(text: str) -> Dict[str, Dict[str, str]]:
    """Parse `blkid -o export` output into {dev_name: {uuid, partlabel, type}}."""
    records: Dict[str, Dict[str, str]] = {}
    cur: Dict[str, str] = {}
    for raw in text.splitlines() + [""]:
        line = raw.strip()
        if not line:
            if "DEVNAME" in cur:
                dev_name = Path(cur["DEVNAME"]).name
                records[dev_name] = {
                    "dev_name": dev_name,
                    "dev_path": cur["DEVNAME"],
                    "uuid": cur.get("UUID", ""),
                    "partlabel": cur.get("PARTLABEL", ""),
                    "fstype": cur.get("TYPE", ""),
                }
            cur = {}
            continue
        if "=" in line:
            k, v = line.split("=", 1)
            cur[k.strip()] = v.strip()
    return records


def enumerate_and_select_usb_root(
    expected_uuid: str,
    sysfs_root: Path = Path("/sys"),
    dev_root: Path = Path("/dev"),
    blkid_cmd: Optional[List[str]] = None,
    mount_cmd: Optional[List[str]] = None,
    umount_cmd: Optional[List[str]] = None,
) -> Dict[str, object]:
    """Enumerate live/simulated /sys/class/block devices, verify bus, and bind marker probe to exact /dev node."""
    if not expected_uuid or not re.match(r"^[0-9a-fA-F-]{8,64}$", expected_uuid):
        raise TrialIsolationError("UUID_INVALID", f"Invalid expected trial UUID: {expected_uuid!r}")

    block_dir = sysfs_root / "class" / "block"
    if not block_dir.is_dir():
        raise TrialIsolationError("SYSFS_MISSING", f"Sysfs block directory missing: {block_dir}")

    # Enumerate candidate block entries (exclude virtual loop/ram/zram)
    enumerated = sorted(
        p.name for p in block_dir.iterdir()
        if not re.match(r"^(loop|ram|zram|dm-)\d*$", p.name)
    )
    if not enumerated:
        raise TrialIsolationError("NO_BLOCK_DEVICES", "No physical block devices enumerated in sysfs")

    # Query blkid across all devices
    cmd = blkid_cmd or ["blkid", "-o", "export"]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode not in (0, 2):
        raise TrialIsolationError("BLKID_FAILED", f"blkid failed (rc={proc.returncode}): {proc.stderr.strip()}")
    blkid_map = parse_blkid_export(proc.stdout)

    # Filter enumerated sysfs devices that match expected_uuid
    matches: List[Dict[str, str]] = []
    for dev_name in enumerated:
        rec = blkid_map.get(dev_name)
        if rec and rec.get("uuid", "").lower() == expected_uuid.lower():
            matches.append(rec)

    if len(matches) == 0:
        raise TrialIsolationError(
            "UUID_NOT_FOUND",
            f"Expected trial UUID '{expected_uuid}' not found among enumerated sysfs block devices {enumerated}; refusing fallback.",
        )
    if len(matches) > 1:
        devs = [m["dev_name"] for m in matches]
        raise TrialIsolationError(
            "UUID_DUPLICATE",
            f"Duplicate UUID '{expected_uuid}' found across enumerated devices {devs}; refusing ambiguous boot.",
        )

    chosen = matches[0]
    dev_name = chosen["dev_name"]
    if chosen.get("partlabel", "").lower() == "userdata":
        raise TrialIsolationError(
            "INTERNAL_USERDATA_FORBIDDEN",
            f"Enumerated device '{dev_name}' carries forbidden PARTLABEL=userdata; refusing trial boot.",
        )

    transport_info = classify_block_transport(dev_name, sysfs_root)
    if not transport_info["is_usb"]:
        raise TrialIsolationError(
            "NON_USB_TRANSPORT",
            f"Enumerated device '{dev_name}' is not on USB transport ({transport_info['transport']}); refusing internal storage.",
        )

    # Bind marker read directly to the exact resolved device node via read-only mount
    bound_dev = str(dev_root / dev_name)
    m_cmd = mount_cmd or ["mount", "-o", "ro,nosuid,nodev,noexec"]
    u_cmd = umount_cmd or ["umount"]

    with tempfile.TemporaryDirectory(prefix="caihong-trial-probe-") as mnt_dir:
        m_proc = subprocess.run([*m_cmd, bound_dev, mnt_dir], capture_output=True, text=True, check=False)
        if m_proc.returncode != 0:
            raise TrialIsolationError(
                "PROBE_MOUNT_FAILED",
                f"Failed to read-only mount verified USB device '{bound_dev}': {m_proc.stderr.strip()}",
            )
        try:
            marker = load_marker_file(Path(mnt_dir) / MARKER_FILENAME)
            _verify_marker_dict(marker, expected_uuid)
        finally:
            subprocess.run([*u_cmd, mnt_dir], capture_output=True, text=True, check=False)

    return {
        "mode": "enumerate_and_bind",
        "selected_device": bound_dev,
        "dev_name": dev_name,
        "uuid": expected_uuid,
        "transport": transport_info["transport"],
        "resolved_sysfs_path": transport_info["resolved_sysfs_path"],
        "marker_bound_to_device": True,
        "internal_ufs_touched": False,
        "fallback_allowed": False,
    }


def audit_trial_fstab(fstab_text: str, expected_uuid: str) -> Dict[str, object]:
    """Verify trial /etc/fstab cannot mount, fsck, or swap onto internal UFS / Arch userdata."""
    violations: List[str] = []
    root_seen = False

    for line_no, raw in enumerate(fstab_text.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        cols = line.split()
        if len(cols) < 4:
            violations.append(f"line {line_no}: malformed fstab entry '{line}'")
            continue
        spec, mountpoint, fstype = cols[0], cols[1], cols[2]
        passno = cols[5] if len(cols) >= 6 else "0"
        spec_low = spec.lower()

        if "userdata" in spec_low or "ufshc" in spec_low or "by-partlabel/userdata" in spec_low:
            violations.append(f"line {line_no}: forbidden internal UFS / userdata reference '{spec}'")
        if re.match(r"^/dev/sd[a-z]+\d*$", spec_low):
            violations.append(f"line {line_no}: raw /dev/sdX path '{spec}' forbidden in trial fstab (use UUID=)")
        if fstype.lower() == "swap" and "zram" not in spec_low:
            violations.append(f"line {line_no}: non-zram disk swap '{spec}' forbidden in isolated trial mode")
        if mountpoint == "/":
            root_seen = True
            if spec_low != f"uuid={expected_uuid.lower()}":
                violations.append(f"line {line_no}: root spec '{spec}' must equal UUID={expected_uuid}")
        else:
            if passno not in ("0", ""):
                violations.append(f"line {line_no}: non-root entry '{mountpoint}' must have fsck passno=0 (got {passno})")

    if not root_seen:
        violations.append("missing '/' root entry in trial fstab")

    if violations:
        raise TrialIsolationError("FSTAB_ISOLATION_VIOLATION", "; ".join(violations))
    return {"fstab_audited": True, "expected_uuid": expected_uuid, "violations": []}


def audit_automount_policy(rootfs_dir: Path) -> Dict[str, object]:
    """Verify desktop automount is disabled so internal UFS / Arch userdata is never auto-mounted."""
    cfg = rootfs_dir / "etc/xdg/kded_device_automounterrc"
    if not cfg.is_file():
        raise TrialIsolationError(
            "AUTOMOUNT_CONFIG_MISSING",
            f"Missing {cfg} disabling KDE automatic mounting of internal storage",
        )
    text = cfg.read_text(encoding="utf-8", errors="replace")
    if "AutomountEnabled=false" not in text:
        raise TrialIsolationError(
            "AUTOMOUNT_NOT_DISABLED",
            f"{cfg} must contain AutomountEnabled=false for isolated trial mode",
        )
    return {"automount_disabled": True, "config": str(cfg)}


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Caihong isolated USB trial-root guard")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_sel = sub.add_parser("select", help="Validate & select isolated USB trial root from inventory JSON")
    p_sel.add_argument("--expected-uuid", required=True)
    p_sel.add_argument("--inventory", required=True)
    p_sel.add_argument("--sysfs-root", default="/sys")

    p_enum = sub.add_parser("enumerate-select", help="Enumerate sysfs/blkid and bind marker probe directly to /dev node")
    p_enum.add_argument("--expected-uuid", required=True)
    p_enum.add_argument("--sysfs-root", default="/sys")
    p_enum.add_argument("--dev-root", default="/dev")
    p_enum.add_argument("--blkid-cmd", default="", help="Optional override blkid command (whitespace-split, for offline tests)")
    p_enum.add_argument("--mount-cmd", default="", help="Optional override ro mount command (for offline tests)")
    p_enum.add_argument("--umount-cmd", default="", help="Optional override umount command (for offline tests)")

    p_fs = sub.add_parser("audit-fstab", help="Audit trial /etc/fstab for internal UFS isolation")
    p_fs.add_argument("--expected-uuid", required=True)
    p_fs.add_argument("--fstab", required=True)

    p_am = sub.add_parser("audit-automount", help="Audit desktop automount disablement policy")
    p_am.add_argument("--rootfs", required=True)

    args = parser.parse_args(argv)
    if args.cmd == "select":
        candidates = json.loads(Path(args.inventory).read_text(encoding="utf-8"))
        res = select_isolated_usb_root(args.expected_uuid, candidates, Path(args.sysfs_root))
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0
    if args.cmd == "enumerate-select":
        res = enumerate_and_select_usb_root(
            expected_uuid=args.expected_uuid,
            sysfs_root=Path(args.sysfs_root),
            dev_root=Path(args.dev_root),
            blkid_cmd=args.blkid_cmd.split() if args.blkid_cmd else None,
            mount_cmd=args.mount_cmd.split() if args.mount_cmd else None,
            umount_cmd=args.umount_cmd.split() if args.umount_cmd else None,
        )
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0
    if args.cmd == "audit-fstab":
        res = audit_trial_fstab(Path(args.fstab).read_text(encoding="utf-8"), args.expected_uuid)
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0
    if args.cmd == "audit-automount":
        res = audit_automount_policy(Path(args.rootfs))
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0
    return 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except TrialIsolationError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
