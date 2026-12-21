#!/usr/bin/env python3
"""Audit firmware-name entries from a compiled DTB against firmware-manifest.json."""
import argparse
import json
import re
import subprocess
import sys
from pathlib import Path


def _split_dtc_strings(expr: str):
    """Extract strings from a DTS/DTB property expression, splitting dtc's \0 string-list escapes."""
    out = []
    for raw in re.findall(r'"([^"]+)"', expr):
        for part in raw.replace("\x00", "\\0").split("\\0"):
            if part:
                out.append(part)
    return out


def parse_enabled_dtb_firmware(dts_text: str):
    """Extract firmware-name string lists from enabled DTS/DTB nodes (handles single & multi-line)."""
    stack = []
    nodes = {}
    status_re = re.compile(r'^\s*status\s*=\s*"([^"]+)"\s*;\s*$')
    # Matches decompiled DTB nodes (`node@addr {`, `/ {`) and raw DTS nodes (`&node {`, `label: node@addr {`)
    open_re = re.compile(r'^\s*(?:[A-Za-z0-9_]+\s*:\s*)?(&?[A-Za-z0-9_,@./-]+)\s*\{\s*$')
    close_re = re.compile(r'^\s*\};\s*$')

    collecting_fw = False
    fw_buf = ""

    for raw_line in dts_text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("//"):
            continue

        if collecting_fw:
            fw_buf += " " + line
            if ";" in line:
                if stack:
                    strings = _split_dtc_strings(fw_buf.split(";", 1)[0])
                    nodes[stack[-1]]["firmware_names"].extend(strings)
                collecting_fw = False
                fw_buf = ""
            continue

        m_open = open_re.match(line)
        if m_open:
            name = m_open.group(1)
            path = "/" if name == "/" else (
                name if name.startswith("&") else (
                    ("/" + name) if not stack or stack[-1] == "/" else f"{stack[-1]}/{name}"
                )
            )
            stack.append(path)
            nodes.setdefault(path, {"status": "okay", "firmware_names": []})
            continue
        if close_re.match(line) and stack:
            stack.pop()
            continue
        if not stack:
            continue
        cur = nodes[stack[-1]]
        m_st = status_re.match(line)
        if m_st:
            cur["status"] = m_st.group(1)
            continue
        if re.match(r'^firmware-name\s*=', line):
            if ";" in line:
                strings = _split_dtc_strings(line.split("=", 1)[1].split(";", 1)[0])
                cur["firmware_names"].extend(strings)
            else:
                collecting_fw = True
                fw_buf = line.split("=", 1)[1]

    enabled_entries = []
    for path, info in sorted(nodes.items()):
        if info["status"] == "disabled":
            continue
        for fw in info["firmware_names"]:
            enabled_entries.append({"node": path, "firmware_name": fw})
    return enabled_entries


def audit_dts_text(dts_text: str, manifest_path: Path, dtb_name: str = "inline.dts"):
    dtb_entries = parse_enabled_dtb_firmware(dts_text)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    manifest_fw_names = set()
    for item in manifest.get("items", []):
        if item.get("dts_firmware_name"):
            manifest_fw_names.add(item["dts_firmware_name"])
        if item.get("path"):
            manifest_fw_names.add(item["path"])

    dtb_unique = sorted({e["firmware_name"] for e in dtb_entries})
    unaccounted_in_manifest = sorted(fw for fw in dtb_unique if fw not in manifest_fw_names)
    manifest_dts_only = sorted(
        {
            item["dts_firmware_name"]
            for item in manifest.get("items", [])
            if item.get("dts_firmware_name") and item["dts_firmware_name"] not in dtb_unique
        }
    )

    return {
        "dtb_file": dtb_name,
        "enabled_dtb_firmware_entries": dtb_entries,
        "unique_dtb_firmware_names": dtb_unique,
        "unaccounted_in_manifest": unaccounted_in_manifest,
        "manifest_dts_entries_missing_in_dtb": manifest_dts_only,
        "passed": len(unaccounted_in_manifest) == 0 and len(manifest_dts_only) == 0,
    }


def audit_dtb(dtb_path: Path, manifest_path: Path):
    proc = subprocess.run(
        ["dtc", "-I", "dtb", "-O", "dts", str(dtb_path)],
        capture_output=True,
        text=True,
        check=True,
    )
    return audit_dts_text(proc.stdout, manifest_path, dtb_name=dtb_path.name)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dtb", required=True, type=Path)
    ap.add_argument("--manifest", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    args = ap.parse_args()

    result = audit_dtb(args.dtb, args.manifest)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2, ensure_ascii=False))
    if not result["passed"]:
        print("ERROR: DTB firmware-name mismatch against firmware-manifest.json!", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
