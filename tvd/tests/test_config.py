import json
import os
import pathlib
import stat
import tempfile
import unittest
from unittest import mock

from tvd import config


class ConfigHome(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = pathlib.Path(self.tmp.name) / "home"
        p = mock.patch.dict(os.environ, {"TVD_HOME": str(self.home)})
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(self.tmp.cleanup)

    def mode(self, p):
        return stat.S_IMODE(os.stat(str(p)).st_mode)

    def test_secret_created_0600_in_0700_home(self):
        s = config.secret()
        self.assertRegex(s, r"^[0-9a-f]{32}$")
        self.assertEqual(self.mode(self.home / "tvd.secret"), 0o600)
        self.assertEqual(self.mode(self.home), 0o700)

    def test_secret_is_stable_when_valid(self):
        self.assertEqual(config.secret(), config.secret())

    def test_invalid_secret_is_rewritten(self):
        self.home.mkdir(mode=0o700)
        (self.home / "tvd.secret").write_text("not-hex\n")
        s = config.secret()
        self.assertRegex(s, r"^[0-9a-f]{32}$")
        self.assertEqual((self.home / "tvd.secret").read_text().strip(), s)
        self.assertEqual(self.mode(self.home / "tvd.secret"), 0o600)

    def test_loose_home_is_tightened(self):
        self.home.mkdir(mode=0o755)
        os.chmod(str(self.home), 0o755)
        config.secret()
        self.assertEqual(self.mode(self.home), 0o700)

    def test_init_tv_rejects_empty_token_file(self):
        tok = pathlib.Path(self.tmp.name) / "tok"
        tok.write_text("  \n")
        with self.assertRaises(ValueError):
            config.init_tv("192.0.2.1", "aa:bb", tok)
        self.assertFalse((self.home / "tv.json").exists())

    def test_init_tv_writes_0600_and_refuses_overwrite(self):
        tok = pathlib.Path(self.tmp.name) / "tok"
        tok.write_text("fake-token\n")
        config.init_tv("192.0.2.1", "aa:bb", tok)
        self.assertEqual(self.mode(self.home / "tv.json"), 0o600)
        with self.assertRaises(FileExistsError):
            config.init_tv("192.0.2.1", "aa:bb", tok)

    def test_load_tv_requires_exact_client_name(self):
        self.home.mkdir(mode=0o700)
        (self.home / "tv.json").write_text(json.dumps(
            {"ip": "192.0.2.1", "mac": "aa", "token": "x", "clientName": "other"}))
        with self.assertRaises(ValueError):
            config.load_tv()

    def test_token_not_in_repr(self):
        tv = config.TVConfig("192.0.2.1", "aa", "fake-token", "Mac remote")
        self.assertNotIn("fake-token", repr(tv))


if __name__ == "__main__":
    unittest.main()
