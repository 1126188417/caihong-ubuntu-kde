import json
from pathlib import Path
import runpy
import tempfile
import unittest

BASE = Path(__file__).resolve().parents[1]
mod = runpy.run_path(str(BASE / "scripts/caihong-r9-check.py"))


class Inventory(unittest.TestCase):
    def test_required_only(self):
        doc = json.loads((BASE / "overlay/usr/share/caihong/firmware-manifest.json").read_text())
        self.assertEqual(mod["FILES"], {i['id']:i['path'] for i in doc["items"] if i["hardware_required"]})
        self.assertEqual(len(mod["FILES"]), 15)

    def test_untrusted_entries(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t) / "fw"
            adsp = root / mod["FILES"]["adsp-mbn"]
            adsp.parent.mkdir(parents=True)
            adsp.write_bytes(b"")
            (root / mod["FILES"]["adsp-dtb"]).symlink_to(Path(t))
            self.assertEqual(mod["inspect_dir"](root)["adsp-mbn"], "invalid")
            self.assertEqual(mod["inspect_dir"](root)["adsp-dtb"], "external_link")
            Path(str(adsp)+".zst").write_bytes(b"sample")
            self.assertEqual(mod["inspect_dir"](root)["adsp-mbn"], "zst")
