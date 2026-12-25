#!/usr/bin/env python3
"""R9 read-only inventory for caihong. No sudo, network, raw devices or firmware export."""
import json
import os
from pathlib import Path
import stat

# Generated from the 15 required paths in firmware-manifest.json. No calibration data.
FILES = {
    "touch-novatek": "novatek/DT-novatek-nt36532.bin",
    "adsp-mbn": "qcom/sm8650/Oneplus/caihong/adsp.mbn",
    "adsp-dtb": "qcom/sm8650/Oneplus/caihong/adsp_dtb.mbn",
    "cdsp-mbn": "qcom/sm8650/Oneplus/caihong/cdsp.mbn",
    "cdsp-dtb": "qcom/sm8650/Oneplus/caihong/cdsp_dtb.mbn",
    "iris-vpu": "qcom/sm8650/Oneplus/caihong/vpu33_4v.mbn",
    "gpu-zap": "qcom/sm8650/Oneplus/caihong/gen70900_zap.mbn",
    "gpu-sqe": "qcom/gen70900_sqe.fw",
    "gpu-gmu": "qcom/gmu_gen70900.bin",
    "audio-aw88261-acf": "awinic/caihong-aw88261-acf.bin",
    "audio-tplg": "qcom/sm8650/SM8650-MTP-tplg.bin",
    "wifi-wcn7850-amss": "ath12k/WCN7850/hw2.0/caihong/amss.bin",
    "wifi-wcn7850-m3": "ath12k/WCN7850/hw2.0/caihong/m3.bin",
    "wifi-wcn7850-board2": "ath12k/WCN7850/hw2.0/board-2.bin",
    "bt-wcn7850": "qca/hmtbtfw20.tlv"
}
SUFFIXES = ("", ".zst", ".xz", ".gz")


def inspect_dir(root):
    """Report file presence only. Avoid inferring trusted origin from a local copy."""
    states = {}
    root = root.resolve()
    for key, name in FILES.items():
        state = "missing"
        for ext in SUFFIXES:
            path = root / (name + ext)
            try:
                target = path.resolve(strict=True)
                if not target.is_relative_to(root):
                    state = "external_link"
                    continue
                info = target.stat()
                if not stat.S_ISREG(info.st_mode) or info.st_size == 0:
                    state = "invalid"
                    continue
                state = ext[1:] or "plain"
                break
            except FileNotFoundError:
                continue
            except (OSError, RuntimeError):
                state = "unreadable"
        states[key] = state
    return states


def read(path):
    try:
        return Path(path).read_bytes()[:1024].strip()
    except OSError:
        return b""


def main():
    if os.geteuid() == 0:
        raise SystemExit("请用普通用户运行，不要 sudo。")
    if b"oneplus,caihong" not in read("/sys/firmware/devicetree/base/compatible").split(b"\0"):
        raise SystemExit("未识别为 caihong，停止。")
    slot = read("/run/caihong/boot-slot").lstrip(b"_")
    root = Path("/usr/lib/firmware")
    if not root.is_dir():
        root = Path("/lib/firmware")
    states = inspect_dir(root)
    ok = {"plain", "zst", "xz", "gz"}
    roles = []
    for path in sorted(Path("/sys/class/typec").glob("port[0-9]*")):
        if not path.name[4:].isdigit():
            continue
        role = {}
        for field, labels in (("data_role", ("host", "device")), ("power_role", ("source", "sink"))):
            v = read(path / field)
            role[field] = next((s for s in labels if v == s.encode() or ("["+s+"]").encode() in v), "unknown")
        roles.append(role)
    result = {
        "slot": slot.decode() if slot in (b"a", b"b") else "unknown",
        "root_matches_sda14": os.stat("/").st_dev == os.makedev(8, 14),
        "found": sum(v in ok for v in states.values()),
        "required": len(states), "files": states,
        "pas_module_visible": Path("/sys/module/qcom_q6v5_pas").is_dir(),
        "typec_now": roles,
        "origin_verified": False, "early_boot_verified": False,
        "restore_verified": False, "device_write_authorized": False,
    }
    print("R9 ARCH", json.dumps(result, separators=(",",":")))


if __name__ == "__main__":
    main()
