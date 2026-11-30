import json
import tempfile
import unittest
from pathlib import Path

from mist.nvidia_setup import install_profile


class NvidiaSetupTests(unittest.TestCase):
    def test_installs_packaged_lightning_profile_without_credentials(self):
        with tempfile.TemporaryDirectory() as directory:
            target = install_profile(Path(directory) / "nim-profile")
            settings = json.loads((target / "settings.json").read_text())
            self.assertEqual(settings["models"][0]["id"], "nvidia-lightning")
            self.assertEqual(settings["models"][0]["model_id"],
                             "nvidia/nemotron-3.5-lightning-30b-a3b")
            self.assertEqual(set(path.name for path in target.iterdir()),
                             {"settings.json", "constitution.json", "personality.json"})
            self.assertFalse((target / ".env").exists())
            self.assertEqual((target.stat().st_mode & 0o777), 0o700)
            self.assertTrue(all((target / name).stat().st_mode & 0o077 == 0
                                for name in ("settings.json", "constitution.json", "personality.json")))

    def test_refuses_existing_personal_configuration(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "nim-profile"
            target.mkdir()
            marker = target / "settings.json"
            marker.write_text("personal config")
            with self.assertRaises(FileExistsError):
                install_profile(target)
            self.assertEqual(marker.read_text(), "personal config")


if __name__ == "__main__":
    unittest.main()
