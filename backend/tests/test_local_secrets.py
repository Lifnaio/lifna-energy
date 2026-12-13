import tempfile
import unittest
from pathlib import Path

from app.local_secrets import decrypt, encrypt


class LocalSecretsTests(unittest.TestCase):
    def test_round_trip_does_not_store_plaintext(self):
        with tempfile.TemporaryDirectory() as directory:
            key_path = Path(directory) / "credentials.key"
            sealed = encrypt("octopus-private-key", key_path)
            self.assertNotIn("octopus-private-key", sealed)
            self.assertEqual(decrypt(sealed, key_path), "octopus-private-key")
            self.assertEqual(key_path.stat().st_mode & 0o777, 0o600)

