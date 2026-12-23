import sys
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import verify_qemu_vm_switch_root as vm


class ServiceEvidence(unittest.TestCase):
    def setUp(self):
        self.good = ["[  OK  ] Started dbus.service - D-Bus System Message Bus.",
                     "systemd[1]: Started wpa_supplicant.service - WPA supplicant.",
                     "[  OK  ] Started NetworkManager.service - Network Manager."]

    def test_login_is_not_readiness(self):
        self.assertFalse(vm.service_evidence(["Ubuntu login:", "Starting dbus.service...", "Failed to start dbus.service"])["passed"])
        self.assertFalse(vm.service_evidence(self.good[:2])["passed"])
        self.assertFalse(vm.service_evidence(self.good[1:])["passed"])

    def test_abort_always_fails(self):
        for line in ["dbus-daemon[251]: *** stack smashing detected ***: terminated",
                     "dbus.service: Main process exited, code=killed, status=6/ABRT",
                     "Failed to start wpa_supplicant.service - WPA supplicant.",
                     "Dependency failed for NetworkManager.service - Network Manager."]:
            with self.subTest(line=line):
                self.assertFalse(vm.service_evidence([line] + self.good)["passed"])

    def test_supported_success_names(self):
        self.assertTrue(vm.service_evidence(self.good)["passed"])
        self.good[0] = "Started \033[1mdbus-broker.service\033[0m - D-Bus System Message Bus."
        self.assertTrue(vm.service_evidence(self.good)["passed"])
