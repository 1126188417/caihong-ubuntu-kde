#!/usr/bin/env python3
"""Production USB trial-root isolation guard for OnePlus Pad Pro (caihong).

R4 upgrades:
- Pure sysfs-first USB bus filtering: internal UFS devices are classified from
  sysfs metadata alone and are NEVER passed to `blkid` or mounted.
- Distinguishes sysfs metadata inspection from block-device content probing,
  recording `usb_devices_probed`, `internal_devices_skipped`, and `dev_major_minor`.
- Uses `ro,noload,nosuid,nodev,noexec` for read-only marker probing (preventing
  ext4 journal replay writes).
- Adds `verify-medium` to re-verify exact medium identity (`major:minor`, sysfs
  USB bus path, and unique UUID) between `ro,noload` audit and `rw` mount.
- Strict allowlist `audit-fstab` rejecting any unauthorized physical block source,
  duplicate/conflicting root, disk swap, or physical automount while allowing
  legitimate virtual filesystems.
- Real KConfig/INI parser for `audit-automount` (KDE Plasma 6) that strips
  comments, checks `[General]`, detects conflicts/user overrides, and respects `[$i]`.
- Full `audit-rootfs` combining fstab + KDE automount + udev/udisks2 UFS ignore
  rule + systemd GPT auto-generator mask and unit scan so desktop config never
  bears isolation alone.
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
from typing import Dict, List, Optional, Tuple

MARKER_FILENAME = ".caihong-ubuntu-trial-root"

ALLOWED_VIRTUAL_FSTYPES = {
    "proc",
    "sysfs",
    "devtmpfs",
    "tmpfs",
    "devpts",
    "cgroup2",
    "efivarfs",
    "hugetlbfs",
    "mqueue",
    "securityfs",
    "debugfs",
    "pstore",
    "bpf",
    "tracefs",
    "ramfs",
}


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


def read_sysfs_major_minor(dev_name: str, sysfs_root: Path) -> str:
    dev_file = sysfs_root / "class" / "block" / dev_name / "dev"
    if dev_file.is_file():
        return dev_file.read_text(encoding="utf-8", errors="replace").strip()
    return ""


def read_sysfs_partname(dev_name: str, sysfs_root: Path) -> str:
    uevent = sysfs_root / "class" / "block" / dev_name / "uevent"
    if uevent.is_file():
        for ln in uevent.read_text(encoding="utf-8", errors="replace").splitlines():
            if ln.startswith("PARTNAME="):
                return ln.split("=", 1)[1].strip()
    return ""


def classify_block_transport(dev_name: str, sysfs_root: Path) -> Dict[str, object]:
    """Inspect sysfs topology for a block device without relying on /dev/sda naming or reading block data."""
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
        "dev_major_minor": read_sysfs_major_minor(dev_name, sysfs_root),
        "sysfs_partname": read_sysfs_partname(dev_name, sysfs_root),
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
    if not expected_uuid or not re.match(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$", expected_uuid):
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
    """Filter /sys/class/block by USB transport FIRST (zero blkid reads on internal UFS), then bind marker probe."""
    if not expected_uuid or not re.match(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$", expected_uuid):
        raise TrialIsolationError("UUID_INVALID", f"Invalid expected trial UUID: {expected_uuid!r}")

    block_dir = sysfs_root / "class" / "block"
    if not block_dir.is_dir():
        raise TrialIsolationError("SYSFS_MISSING", f"Sysfs block directory missing: {block_dir}")

    enumerated = sorted(
        p.name for p in block_dir.iterdir()
        if not re.match(r"^(loop|ram|zram|dm-)\d*$", p.name)
    )
    if not enumerated:
        raise TrialIsolationError("NO_BLOCK_DEVICES", "No physical block devices enumerated in sysfs")

    # Step 1: Pure sysfs classification (zero block-content reads on internal UFS)
    usb_devices: List[str] = []
    internal_devices: List[str] = []
    transport_map: Dict[str, Dict[str, object]] = {}
    for dev_name in enumerated:
        tinfo = classify_block_transport(dev_name, sysfs_root)
        transport_map[dev_name] = tinfo
        if tinfo["is_usb"]:
            usb_devices.append(dev_name)
        else:
            internal_devices.append(dev_name)

    if not usb_devices:
        raise TrialIsolationError(
            "NON_USB_TRANSPORT",
            f"No USB-attached block devices found in sysfs (skipped internal/unknown: {internal_devices}); refusing internal storage.",
        )

    # Step 2: Run blkid ONLY against verified USB device paths (never pass internal UFS paths!)
    usb_dev_paths = [str(dev_root / d) for d in usb_devices]
    cmd = (list(blkid_cmd) if blkid_cmd else ["blkid", "-o", "export"]) + usb_dev_paths
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode not in (0, 2):
        raise TrialIsolationError("BLKID_FAILED", f"blkid failed (rc={proc.returncode}): {proc.stderr.strip()}")
    blkid_map = parse_blkid_export(proc.stdout)

    # Inspect all returned records (if a stub or environment reports a non-USB collision, still reject fail-closed)
    matches: List[Dict[str, str]] = []
    for dev_name, rec in sorted(blkid_map.items()):
        if rec.get("uuid", "").lower() == expected_uuid.lower():
            matches.append(rec)

    if len(matches) == 0:
        raise TrialIsolationError(
            "UUID_NOT_FOUND",
            f"Expected trial UUID '{expected_uuid}' not found on USB devices {usb_devices}; refusing fallback.",
        )
    if len(matches) > 1:
        devs = [m["dev_name"] for m in matches]
        raise TrialIsolationError(
            "UUID_DUPLICATE",
            f"Duplicate UUID '{expected_uuid}' found across devices {devs}; refusing ambiguous boot.",
        )

    chosen = matches[0]
    dev_name = chosen["dev_name"]
    if chosen.get("partlabel", "").lower() == "userdata":
        raise TrialIsolationError(
            "INTERNAL_USERDATA_FORBIDDEN",
            f"Device '{dev_name}' carries forbidden PARTLABEL=userdata; refusing trial boot.",
        )

    transport_info = transport_map.get(dev_name) or classify_block_transport(dev_name, sysfs_root)
    if not transport_info["is_usb"]:
        raise TrialIsolationError(
            "NON_USB_TRANSPORT",
            f"Device '{dev_name}' is not on USB transport ({transport_info['transport']}); refusing internal storage.",
        )
    if str(transport_info.get("sysfs_partname", "")).lower() == "userdata":
        raise TrialIsolationError(
            "INTERNAL_USERDATA_FORBIDDEN",
            f"Sysfs PARTNAME for '{dev_name}' is forbidden 'userdata'; refusing trial boot.",
        )

    # Step 3: Bind marker read directly to the exact resolved USB device via ro,noload mount
    bound_dev = str(dev_root / dev_name)
    m_cmd = mount_cmd or ["mount", "-o", "ro,noload,nosuid,nodev,noexec"]
    u_cmd = umount_cmd or ["umount"]

    with tempfile.TemporaryDirectory(prefix="caihong-trial-probe-") as mnt_dir:
        m_proc = subprocess.run([*m_cmd, bound_dev, mnt_dir], capture_output=True, text=True, check=False)
        if m_proc.returncode != 0:
            raise TrialIsolationError(
                "PROBE_MOUNT_FAILED",
                f"Failed to read-only (noload) mount verified USB device '{bound_dev}': {m_proc.stderr.strip()}",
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
        "dev_major_minor": transport_info["dev_major_minor"],
        "uuid": expected_uuid,
        "transport": transport_info["transport"],
        "resolved_sysfs_path": transport_info["resolved_sysfs_path"],
        "usb_devices_probed": usb_devices,
        "internal_devices_skipped": internal_devices,
        "internal_ufs_blkid_probed": False,
        "internal_ufs_mounted": False,
        "internal_ufs_written": False,
        "marker_bound_to_device": True,
        "ro_noload_probe": True,
        "fallback_allowed": False,
    }


def verify_medium_identity(
    dev_name: str,
    expected_uuid: str,
    expected_sysfs_path: str,
    expected_major_minor: str = "",
    sysfs_root: Path = Path("/sys"),
    dev_root: Path = Path("/dev"),
    blkid_cmd: Optional[List[str]] = None,
) -> Dict[str, object]:
    """Re-verify the exact same USB medium is still bound before transitioning from ro,noload to rw."""
    tinfo = classify_block_transport(dev_name, sysfs_root)
    if not tinfo["is_usb"]:
        raise TrialIsolationError(
            "MEDIUM_CHANGED_NON_USB",
            f"Device '{dev_name}' is no longer on USB transport ({tinfo['transport']}); aborting rw mount.",
        )
    if str(tinfo["resolved_sysfs_path"]).lower() != expected_sysfs_path.lower():
        raise TrialIsolationError(
            "MEDIUM_SYSFS_CHANGED",
            f"Device '{dev_name}' sysfs path changed ({tinfo['resolved_sysfs_path']} != {expected_sysfs_path}); possible hot-swap/name reuse.",
        )
    if expected_major_minor and tinfo["dev_major_minor"] != expected_major_minor:
        raise TrialIsolationError(
            "MEDIUM_DEVNUM_CHANGED",
            f"Device '{dev_name}' major:minor changed ({tinfo['dev_major_minor']} != {expected_major_minor}); possible hot-swap/name reuse.",
        )

    dev_path = str(dev_root / dev_name)
    cmd = (list(blkid_cmd) if blkid_cmd else ["blkid", "-o", "export"]) + [dev_path]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise TrialIsolationError("MEDIUM_UNPLUGGED", f"Device '{dev_path}' no longer readable via blkid (rc={proc.returncode}).")
    blkid_map = parse_blkid_export(proc.stdout)
    rec = blkid_map.get(dev_name)
    if not rec or rec.get("uuid", "").lower() != expected_uuid.lower():
        raise TrialIsolationError(
            "MEDIUM_UUID_CHANGED",
            f"Device '{dev_path}' UUID changed or disappeared ({rec.get('uuid') if rec else None} != {expected_uuid}).",
        )
    return {
        "medium_identity_verified": True,
        "dev_name": dev_name,
        "dev_major_minor": tinfo["dev_major_minor"],
        "resolved_sysfs_path": tinfo["resolved_sysfs_path"],
        "uuid": expected_uuid,
    }


def _is_physical_block_spec(spec: str) -> bool:
    s = spec.strip().lower()
    return (
        s.startswith(("uuid=", "partuuid=", "label=", "partlabel=", "/dev/"))
        or "by-uuid/" in s
        or "by-partuuid/" in s
        or "by-partlabel/" in s
        or "by-id/" in s
        or "by-path/" in s
    )


def audit_trial_fstab(fstab_text: str, expected_uuid: str) -> Dict[str, object]:
    """Strict allowlist audit of trial /etc/fstab: unique expected USB root, zram swap, virtual FS only."""
    violations: List[str] = []
    root_count = 0

    for line_no, raw in enumerate(fstab_text.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        cols = line.split()
        if len(cols) < 4:
            violations.append(f"line {line_no}: malformed fstab entry '{line}'")
            continue
        spec, mountpoint, fstype, opts = cols[0], cols[1], cols[2], cols[3]
        passno = cols[5] if len(cols) >= 6 else "0"
        spec_low = spec.lower()
        fstype_low = fstype.lower()
        opt_tokens = {o.strip().lower() for o in opts.split(",") if o.strip()}

        if "userdata" in spec_low or "ufshc" in spec_low or "by-partlabel/userdata" in spec_low:
            violations.append(f"line {line_no}: forbidden internal UFS / userdata reference '{spec}'")
            continue

        if re.match(r"^/dev/(sd[a-z]+\d*|nvme\d+n\d+(p\d+)?|mmcblk\d+(p\d+)?)$", spec_low):
            violations.append(f"line {line_no}: raw physical block path '{spec}' forbidden in trial fstab")
            continue

        if fstype_low == "swap":
            if re.match(r"^/dev/zram\d+$", spec_low):
                continue
            violations.append(f"line {line_no}: non-zram swap '{spec}' forbidden in isolated trial mode")
            continue

        if mountpoint == "/":
            root_count += 1
            if root_count > 1:
                violations.append(f"line {line_no}: duplicate/conflicting '/' root entry '{spec}'")
            if spec_low != f"uuid={expected_uuid.lower()}":
                violations.append(f"line {line_no}: root spec '{spec}' must equal UUID={expected_uuid}")
            if "x-systemd.automount" in opt_tokens:
                violations.append(f"line {line_no}: root entry must not use x-systemd.automount")
            continue

        # Non-root, non-swap entries: ONLY allowlisted virtual filesystems permitted!
        if fstype_low in ALLOWED_VIRTUAL_FSTYPES and not _is_physical_block_spec(spec):
            if passno not in ("0", ""):
                violations.append(f"line {line_no}: virtual fs '{mountpoint}' must have fsck passno=0 (got {passno})")
            continue

        if "x-systemd.automount" in opt_tokens:
            violations.append(f"line {line_no}: unauthorized automount '{spec}' -> '{mountpoint}' forbidden in trial fstab")
        else:
            violations.append(
                f"line {line_no}: unauthorized non-root storage source '{spec}' ({fstype}) -> '{mountpoint}' "
                f"not in trial allowlist (only UUID={expected_uuid} for '/', /dev/zram* swap, and virtual filesystems allowed)"
            )

    if root_count == 0:
        violations.append("missing '/' root entry in trial fstab")

    if violations:
        raise TrialIsolationError("FSTAB_ISOLATION_VIOLATION", "; ".join(violations))
    return {"fstab_audited": True, "expected_uuid": expected_uuid, "root_entries": root_count, "violations": []}


def _parse_kconfig_file(path: Path) -> Tuple[Dict[str, Dict[str, Tuple[str, bool]]], List[str]]:
    """Parse KDE KConfig/INI file ignoring comments, tracking sections, [$i] immutability, and conflicts."""
    sections: Dict[str, Dict[str, Tuple[str, bool]]] = {}
    conflicts: List[str] = []
    cur_section: Optional[str] = None
    cur_sec_immutable = False

    for line_no, raw in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), start=1):
        stripped = raw.strip()
        if not stripped or stripped.startswith(("#", ";")):
            continue
        if stripped.startswith("[") and stripped.endswith("]"):
            inner = stripped[1:-1].strip()
            sec_immutable = False
            if inner.endswith("][$i"):
                inner = inner[:-4].strip()
                sec_immutable = True
            elif inner.endswith("[$i]"):
                inner = inner[:-4].strip()
                sec_immutable = True
            cur_section = inner
            cur_sec_immutable = sec_immutable
            sections.setdefault(cur_section, {})
            continue
        if "=" not in stripped or cur_section is None:
            continue
        key_raw, val_raw = stripped.split("=", 1)
        key = key_raw.strip()
        key_immutable = cur_sec_immutable
        if key.endswith("[$i]"):
            key = key[:-4].strip()
            key_immutable = True
        # Strip inline comments if preceded by whitespace
        val = re.split(r"\s+[#;]", val_raw.strip(), maxsplit=1)[0].strip()
        sec_map = sections[cur_section]
        if key in sec_map and sec_map[key][0].lower() != val.lower():
            conflicts.append(
                f"{path}:{line_no}: conflicting values for [{cur_section}] {key} "
                f"({sec_map[key][0]!r} vs {val!r})"
            )
        sec_map[key] = (val, key_immutable)

    return sections, conflicts


def audit_automount_policy(rootfs_dir: Path) -> Dict[str, object]:
    """Parse KDE Plasma 6 kded_device_automounterrc (system + user overrides) and verify effective disablement."""
    sys_cfg = rootfs_dir / "etc/xdg/kded_device_automounterrc"
    if not sys_cfg.is_file():
        raise TrialIsolationError(
            "AUTOMOUNT_CONFIG_MISSING",
            f"Missing {sys_cfg} disabling KDE Plasma automatic mounting of internal storage",
        )

    sys_sections, sys_conflicts = _parse_kconfig_file(sys_cfg)
    if sys_conflicts:
        raise TrialIsolationError("AUTOMOUNT_CONFIG_CONFLICT", "; ".join(sys_conflicts))

    general = sys_sections.get("General")
    if not general or "AutomountEnabled" not in general:
        raise TrialIsolationError(
            "AUTOMOUNT_NOT_DISABLED",
            f"{sys_cfg} must define active [General] AutomountEnabled=false (comments alone do not count)",
        )

    eff_enabled, enabled_immutable = general["AutomountEnabled"]
    if eff_enabled.lower() != "false":
        raise TrialIsolationError(
            "AUTOMOUNT_NOT_DISABLED",
            f"{sys_cfg} effective [General] AutomountEnabled={eff_enabled!r} (must be 'false')",
        )

    for aux_key in ("AutomountOnLogin", "AutomountOnPlugin"):
        if aux_key in general and general[aux_key][0].lower() != "false":
            raise TrialIsolationError(
                "AUTOMOUNT_NOT_DISABLED",
                f"{sys_cfg} sets [General] {aux_key}={general[aux_key][0]!r} (must be 'false' if specified)",
            )

    # Check user overrides in /root/.config and /home/*/.config
    user_cfgs: List[Path] = []
    root_cfg = rootfs_dir / "root/.config/kded_device_automounterrc"
    if root_cfg.is_file():
        user_cfgs.append(root_cfg)
    home_dir = rootfs_dir / "home"
    if home_dir.is_dir():
        for user_home in sorted(home_dir.iterdir()):
            ucfg = user_home / ".config/kded_device_automounterrc"
            if ucfg.is_file():
                user_cfgs.append(ucfg)

    for ucfg in user_cfgs:
        u_sec, u_conf = _parse_kconfig_file(ucfg)
        if u_conf:
            raise TrialIsolationError("AUTOMOUNT_CONFIG_CONFLICT", "; ".join(u_conf))
        ug = u_sec.get("General", {})
        if not enabled_immutable and "AutomountEnabled" in ug and ug["AutomountEnabled"][0].lower() != "false":
            raise TrialIsolationError(
                "AUTOMOUNT_USER_OVERRIDE",
                f"User config {ucfg} overrides AutomountEnabled={ug['AutomountEnabled'][0]!r} without system [$i] lock",
            )
        for aux_key in ("AutomountOnLogin", "AutomountOnPlugin"):
            aux_imm = general.get(aux_key, ("false", False))[1]
            if not aux_imm and aux_key in ug and ug[aux_key][0].lower() != "false":
                raise TrialIsolationError(
                    "AUTOMOUNT_USER_OVERRIDE",
                    f"User config {ucfg} enables {aux_key}={ug[aux_key][0]!r}",
                )

    return {
        "automount_disabled": True,
        "config": str(sys_cfg),
        "immutable_lock": enabled_immutable,
        "checked_user_configs": [str(p) for p in user_cfgs],
    }


def audit_udev_udisks_isolation(rootfs_dir: Path) -> Dict[str, object]:
    """Verify non-desktop udev/udisks2 rule hides internal UFS storage from auto-mounting."""
    rule_path = rootfs_dir / "etc/udev/rules.d/99-caihong-trial-hide-ufs.rules"
    if not rule_path.is_file():
        raise TrialIsolationError(
            "UDEV_UFS_RULE_MISSING",
            f"Missing trial udev/udisks2 isolation rule: {rule_path}",
        )
    active_lines = [
        ln.strip() for ln in rule_path.read_text(encoding="utf-8", errors="replace").splitlines()
        if ln.strip() and not ln.strip().startswith("#")
    ]
    joined = "\n".join(active_lines)
    if "ufshc" not in joined.lower() or 'ENV{UDISKS_IGNORE}="1"' not in joined:
        raise TrialIsolationError(
            "UDEV_UFS_RULE_INVALID",
            f"{rule_path} must actively match ufshc and set ENV{{UDISKS_IGNORE}}=\"1\"",
        )
    return {"udev_ufs_hidden": True, "rule_path": str(rule_path)}


def audit_systemd_isolation(rootfs_dir: Path) -> Dict[str, object]:
    """Verify systemd-gpt-auto-generator is masked and no custom mount/automount/swap unit touches UFS."""
    gen_mask = rootfs_dir / "etc/systemd/system-generators/systemd-gpt-auto-generator"
    if not (gen_mask.is_symlink() and os.readlink(gen_mask) == "/dev/null"):
        raise TrialIsolationError(
            "SYSTEMD_GPT_GENERATOR_UNMASKED",
            f"{gen_mask} must be a symlink to /dev/null in trial mode to block GPT auto-mount/swap of internal UFS",
        )

    violations: List[str] = []
    sys_dir = rootfs_dir / "etc/systemd/system"
    if sys_dir.is_dir():
        for unit in sorted(sys_dir.rglob("*")):
            if not unit.is_file() or unit.is_symlink():
                continue
            if unit.suffix in (".mount", ".automount", ".swap"):
                txt = unit.read_text(encoding="utf-8", errors="replace").lower()
                if any(tok in txt for tok in ("userdata", "ufshc", "/dev/sd", "/dev/nvme", "/dev/mmcblk")):
                    violations.append(f"{unit.relative_to(rootfs_dir)}: forbidden internal storage unit reference")
    if violations:
        raise TrialIsolationError("SYSTEMD_UNIT_VIOLATION", "; ".join(violations))
    return {"systemd_gpt_generator_masked": True, "unit_violations": []}


def resolve_in_rootfs(rootfs_dir: Path, rel_path: str, max_hops: int = 16) -> Path:
    """Resolve a path strictly inside rootfs_dir, evaluating absolute & relative symlinks chroot-style."""
    root = rootfs_dir.resolve()
    parts = [p for p in rel_path.lstrip("/").split("/") if p and p != "."]
    cur = root
    hops = 0
    idx = 0
    while idx < len(parts):
        part = parts[idx]
        if part == "..":
            if cur != root:
                cur = cur.parent
            idx += 1
            continue
        nxt = cur / part
        if nxt.is_symlink():
            hops += 1
            if hops > max_hops:
                raise TrialIsolationError("SYMLINK_LOOP", f"Too many symlink hops resolving /{rel_path} inside {root}")
            target = os.readlink(nxt)
            rem = parts[idx + 1:]
            if target.startswith("/"):
                cur = root
                parts = [p for p in target.lstrip("/").split("/") if p and p != "."] + rem
            else:
                parts = [p for p in target.split("/") if p and p != "."] + rem
            idx = 0
            continue
        cur = nxt
        idx += 1
    try:
        cur.relative_to(root)
    except ValueError as exc:
        raise TrialIsolationError("SYMLINK_ESCAPE", f"Path /{rel_path} escapes rootfs {root}") from exc
    return cur


def audit_sbin_init(rootfs_dir: Path) -> Dict[str, object]:
    """Verify /sbin/init exists and resolves inside rootfs_dir to an executable regular file."""
    try:
        resolved = resolve_in_rootfs(rootfs_dir, "sbin/init")
    except TrialIsolationError:
        raise
    if not resolved.is_file():
        raise TrialIsolationError(
            "MISSING_SBIN_INIT",
            f"Trial rootfs /sbin/init does not resolve to a regular file inside {rootfs_dir} (got {resolved})",
        )
    mode = resolved.stat().st_mode
    if (mode & 0o111) == 0:
        raise TrialIsolationError(
            "SBIN_INIT_NOT_EXECUTABLE",
            f"Resolved /sbin/init ({resolved}) is not executable (mode={oct(mode & 0o7777)})",
        )
    rel_resolved = "/" + str(resolved.relative_to(rootfs_dir.resolve())).replace("\\", "/")
    return {"sbin_init_verified": True, "resolved_in_rootfs": rel_resolved, "mode": oct(mode & 0o7777)}


def audit_trial_rootfs_policies(rootfs_dir: Path, expected_uuid: str) -> Dict[str, object]:
    """Run complete multi-layer trial rootfs isolation audit (marker + fstab + KDE + udev/udisks2 + systemd + /sbin/init)."""
    if not expected_uuid or not re.match(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$", expected_uuid):
        raise TrialIsolationError("UUID_INVALID", f"Invalid expected trial UUID: {expected_uuid!r}")
    marker = load_marker_file(rootfs_dir / MARKER_FILENAME)
    _verify_marker_dict(marker, expected_uuid)
    fstab_path = rootfs_dir / "etc/fstab"
    if not fstab_path.is_file():
        raise TrialIsolationError("FSTAB_MISSING", f"Missing {fstab_path}")
    fstab_res = audit_trial_fstab(fstab_path.read_text(encoding="utf-8", errors="replace"), expected_uuid)
    am_res = audit_automount_policy(rootfs_dir)
    udev_res = audit_udev_udisks_isolation(rootfs_dir)
    sd_res = audit_systemd_isolation(rootfs_dir)
    init_res = audit_sbin_init(rootfs_dir)
    return {
        "trial_rootfs_isolated": True,
        "marker": marker,
        "fstab": fstab_res,
        "automount": am_res,
        "udev_udisks": udev_res,
        "systemd": sd_res,
        "sbin_init": init_res,
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Caihong isolated USB trial-root guard")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_sel = sub.add_parser("select", help="Validate & select isolated USB trial root from inventory JSON")
    p_sel.add_argument("--expected-uuid", required=True)
    p_sel.add_argument("--inventory", required=True)
    p_sel.add_argument("--sysfs-root", default="/sys")

    p_enum = sub.add_parser("enumerate-select", help="Sysfs-first USB filter, scoped blkid, and ro,noload marker probe")
    p_enum.add_argument("--expected-uuid", required=True)
    p_enum.add_argument("--sysfs-root", default="/sys")
    p_enum.add_argument("--dev-root", default="/dev")
    p_enum.add_argument("--blkid-cmd", default="")
    p_enum.add_argument("--mount-cmd", default="")
    p_enum.add_argument("--umount-cmd", default="")

    p_med = sub.add_parser("verify-medium", help="Re-verify exact medium identity before rw remount")
    p_med.add_argument("--dev-name", required=True)
    p_med.add_argument("--expected-uuid", required=True)
    p_med.add_argument("--expected-sysfs-path", required=True)
    p_med.add_argument("--expected-major-minor", default="")
    p_med.add_argument("--sysfs-root", default="/sys")
    p_med.add_argument("--dev-root", default="/dev")
    p_med.add_argument("--blkid-cmd", default="")

    p_fs = sub.add_parser("audit-fstab", help="Strict allowlist audit of trial /etc/fstab")
    p_fs.add_argument("--expected-uuid", required=True)
    p_fs.add_argument("--fstab", required=True)

    p_am = sub.add_parser("audit-automount", help="Audit KDE Plasma 6 automount disablement policy")
    p_am.add_argument("--rootfs", required=True)

    p_rfs = sub.add_parser("audit-rootfs", help="Run full multi-layer trial rootfs isolation audit")
    p_rfs.add_argument("--expected-uuid", required=True)
    p_rfs.add_argument("--rootfs", required=True)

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
    if args.cmd == "verify-medium":
        res = verify_medium_identity(
            dev_name=args.dev_name,
            expected_uuid=args.expected_uuid,
            expected_sysfs_path=args.expected_sysfs_path,
            expected_major_minor=args.expected_major_minor,
            sysfs_root=Path(args.sysfs_root),
            dev_root=Path(args.dev_root),
            blkid_cmd=args.blkid_cmd.split() if args.blkid_cmd else None,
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
    if args.cmd == "audit-rootfs":
        res = audit_trial_rootfs_policies(Path(args.rootfs), args.expected_uuid)
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0
    return 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except TrialIsolationError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
