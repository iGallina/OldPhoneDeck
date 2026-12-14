import pathlib
import plistlib
import unittest

PLIST = pathlib.Path(__file__).resolve().parents[2] / "scripts" / "tvd" / "me.insightlab.tvd.plist"


@unittest.skipUnless(PLIST.exists(), "plist template not in this copy (installed tvd-src)")
class LaunchAgentPlist(unittest.TestCase):
    def setUp(self):
        with open(str(PLIST), "rb") as f:
            self.p = plistlib.load(f)

    def test_label_and_command(self):
        self.assertEqual(self.p["Label"], "me.insightlab.tvd")
        self.assertEqual(self.p["ProgramArguments"],
                         ["/usr/bin/python3", "-m", "tvd", "run", "--port", "8050"])

    def test_survives_reboot_and_crash(self):
        self.assertIs(self.p["RunAtLoad"], True)
        self.assertIs(self.p["KeepAlive"], True)
        self.assertEqual(self.p["ThrottleInterval"], 10)
        self.assertEqual(self.p["ProcessType"], "Background")

    def test_paths_use_the_home_placeholder_and_log_in_one_file(self):
        self.assertEqual(self.p["WorkingDirectory"], "__HOME__/.oldphonedeck/tvd-src")
        log = "__HOME__/.oldphonedeck/logs/tvd.log"
        self.assertEqual(self.p["StandardOutPath"], log)
        self.assertEqual(self.p["StandardErrorPath"], log)

    def test_no_environment_and_no_secrets(self):
        self.assertNotIn("EnvironmentVariables", self.p)
        text = PLIST.read_text().lower()
        for word in ("token", "secret"):
            self.assertNotIn(word, text)


if __name__ == "__main__":
    unittest.main()
