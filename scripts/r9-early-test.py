"""Offline synthetic rehearsal on a disposable copy. Never boot or upload images."""
from pathlib import Path
import json
import shutil
import subprocess as sp
import tempfile
import firmware_tool as ft

bundle = Path("in/bundle").resolve()
candidate = Path("in/kernel").resolve()
with tempfile.TemporaryDirectory() as name:
    root = Path(name)
    trial = root / "trial"
    trial.mkdir()
    for fn in ("boot-trial-usb-v2.img", "initramfs-trial-usb.cpio.zst", "trial-initramfs-manifest.json"):
        shutil.copy2(bundle / "trial-usb" / fn, trial / fn)
    krel = json.loads((trial / "trial-initramfs-manifest.json").read_text())["kernel_release"]
    assert krel == (candidate / "KERNEL_RELEASE").read_text().strip()
    stage = root / "kernel"
    stage.mkdir()
    sp.run(["tar", "--zstd", "-xf", candidate / "modules.tar.zst", "-C", stage], check=True)
    # Cross-check against the release's USB filesystem via read-only debugfs.
    img = root / "trial.ext4"
    sp.run(["zstd", "-d", bundle / "trial-usb/ubuntu-caihong-trial-usb-arm64.ext4.img.zst", "-o", img], check=True)
    usb = root / "usb"
    (usb / "lib/modules").mkdir(parents=True)
    sp.run(["debugfs", "-R", "rdump /usr/lib/modules/" + krel + " " + str(usb / "lib/modules"), img], check=True)
    relbase = Path("lib/modules") / krel
    for mod in ["zram", "qcom_q6v5_pas"]:
        out = sp.check_output(["modprobe", "--show-depends", "-d", usb, "-S", krel, mod], text=True)
        modules = [Path(line.split()[1]) for line in out.splitlines() if line.startswith("insmod ")]
        print("R9_USB_ROOT_PLAN", mod, [k.name for k in modules], flush=True)
        assert modules and any(k.name.split(".ko")[0] == mod for k in modules)
        for module in modules:
            assert ft.sha256_file(module) == ft.sha256_file(stage / module.relative_to(usb))
    print("R9_USB_MODULE_BYTES=PASS", flush=True)
    hashes = {}
    source = root / "fake"
    for item in ft.EARLY_ADSP_FW_RELS:
        dest = source / item
        dest.parent.mkdir(exist_ok=True, parents=True)
        dest.write_bytes(("SYNTHETIC-TEST-ONLY-" + item).encode() * 64)
        hashes[item] = ft.sha256_file(dest)
    result = ft._stage_early_adsp_firmware_in_trial_boot(trial, source, hashes,
        bundle / "tools/mkbootimg", root / "temp", rootfs_stage=usb, krel=krel)
    mods = result["adsp_module_closure"]
    print(json.dumps(mods), flush=True)
    assert mods["extracted"] and mods["depmod_regenerated"]
    ir = root / "ir"
    ir.mkdir()
    cpio = sp.check_output(["zstd", "-dc", trial / "initramfs-trial-usb.cpio.zst"])
    sp.run(["cpio", "-id", "--no-absolute-filenames"], cwd=ir, input=cpio, check=True)
    for item, digest in hashes.items():
        assert ft.sha256_file(ir / "lib/firmware" / item) == digest
    assert "qcom_q6v5_pas" in (ir / "etc/trial-initramfs-modules.list").read_text().splitlines()
    for f in mods["closure"]:
        rel = Path("lib/modules") / krel / f
        assert ft.sha256_file(ir / rel) == ft.sha256_file(stage / rel)
    print("R9_SYNTHETIC_REREAD=PASS", flush=True)
    print("initramfs modprobe:", (ir / "sbin/modprobe").lstat(), flush=True)
    # Resolve the module list without loading anything, with the actual bundled ARM64 utility.
    cmd = ["sudo", "chroot", str(ir), "/sbin/modprobe", "--show-depends", "-S", krel, "qcom_q6v5_pas"]
    out = sp.check_output(cmd, text=True)
    print(out)
    assert all(Path(m).name in out for m in mods["closure"])
    print("R9_EARLY_RESOLUTION=PASS; hardware_test=NOT_TESTED")
