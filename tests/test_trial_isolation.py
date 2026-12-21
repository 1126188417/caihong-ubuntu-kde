import unittest


def select_usb_trial_root(devices: list[dict], expected_uuid: str, marker_file: str = ".caihong-ubuntu-trial") -> tuple[bool, str]:
    matches = []
    for d in devices:
        if d.get("bus") != "usb":
            continue
        if d.get("partlabel") == "userdata" or str(d.get("dev", "")).startswith("/dev/sda"):
            continue
        if d.get("uuid") == expected_uuid and marker_file in d.get("markers", set()):
            matches.append(d)

    if len(matches) == 0:
        return False, "NO_VALID_EXTERNAL_USB_TARGET_HALT"
    if len(matches) > 1:
        return False, "DUPLICATE_UUID_AMBIGUOUS_HALT"
    return True, matches[0]["dev"]


class TestTrialIsolation(unittest.TestCase):
    def test_rejects_missing_usb_device(self):
        devs = [{"dev": "/dev/sda14", "bus": "ufs", "partlabel": "userdata", "uuid": "1111", "markers": {".caihong-ubuntu-trial"}}]
        ok, msg = select_usb_trial_root(devs, "1111")
        self.assertFalse(ok)
        self.assertEqual(msg, "NO_VALID_EXTERNAL_USB_TARGET_HALT")

    def test_rejects_duplicate_uuid(self):
        devs = [
            {"dev": "/dev/sdb1", "bus": "usb", "partlabel": "trial1", "uuid": "2222", "markers": {".caihong-ubuntu-trial"}},
            {"dev": "/dev/sdc1", "bus": "usb", "partlabel": "trial2", "uuid": "2222", "markers": {".caihong-ubuntu-trial"}},
        ]
        ok, msg = select_usb_trial_root(devs, "2222")
        self.assertFalse(ok)
        self.assertEqual(msg, "DUPLICATE_UUID_AMBIGUOUS_HALT")

    def test_accepts_unique_usb_with_marker(self):
        devs = [
            {"dev": "/dev/sda14", "bus": "ufs", "partlabel": "userdata", "uuid": "aaaa", "markers": set()},
            {"dev": "/dev/sdb1", "bus": "usb", "partlabel": "ubuntu-trial", "uuid": "3333", "markers": {".caihong-ubuntu-trial"}},
        ]
        ok, dev = select_usb_trial_root(devs, "3333")
        self.assertTrue(ok)
        self.assertEqual(dev, "/dev/sdb1")


if __name__ == "__main__":
    unittest.main()
