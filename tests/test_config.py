import unittest
from unittest.mock import patch
import os
from vidgen.config import settings, PLANNING

class TestConfig(unittest.TestCase):
    def test_config_preserves_runtime_environment(self):
        # A deployment may override each local default.
        self.assertEqual(settings.GOOGLE_CLOUD_PROJECT, os.environ.get("GOOGLE_CLOUD_PROJECT", ""))
        self.assertEqual(settings.GOOGLE_CLOUD_LOCATION, os.environ.get("GOOGLE_CLOUD_LOCATION", "us-central1"))
        self.assertEqual(settings.VEO_MODEL, os.environ.get("VEO_MODEL", PLANNING["reference_video"]))

if __name__ == "__main__":
    unittest.main()
