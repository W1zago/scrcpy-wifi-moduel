"""Оновлення програми тунелю через ADB: розбір версії і помилок adb install."""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))

from scrcpy_wifi import remote  # noqa: E402


class PhoneAppUpdateTest(unittest.TestCase):
    def test_installed_version(self):
        out = "Packages:\n  Package [com.scrcpywifi.tunnel]\n    versionCode=10300\n    versionName=1.3.0\n"
        with mock.patch.object(remote, "_adb_quiet", return_value=(0, out)):
            self.assertEqual(remote.installed_app_version("s"), "1.3.0")
        with mock.patch.object(remote, "_adb_quiet", return_value=(0, "Unable to find package")):
            self.assertEqual(remote.installed_app_version("s"), "")

    def test_install_failures(self):
        self.assertEqual(remote.explain_install_failure(
            "Failure [INSTALL_FAILED_UPDATE_INCOMPATIBLE: signatures do not match]")[0], "signature")
        self.assertEqual(remote.explain_install_failure(
            "Failure [INSTALL_FAILED_VERSION_DOWNGRADE]")[0], "downgrade")
        self.assertEqual(remote.explain_install_failure(
            "Failure [INSTALL_FAILED_USER_RESTRICTED: Install canceled by user]")[0], "denied")
        state, msg = remote.explain_install_failure("adb: device offline")
        self.assertEqual((state, msg), ("error", "adb: device offline"))


if __name__ == "__main__":
    unittest.main()
