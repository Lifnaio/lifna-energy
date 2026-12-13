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



class CredentialsKeyRotationTests(unittest.TestCase):
    def test_old_values_decrypt_after_adding_a_new_key(self):
        import os
        from unittest import mock
        from cryptography.fernet import Fernet
        from app.config import get_settings
        old, new = Fernet.generate_key().decode(), Fernet.generate_key().decode()
        try:
            with mock.patch.dict(os.environ, {"CREDENTIALS_KEY": old}):
                get_settings.cache_clear()
                sealed = encrypt("supplier-key", Path("unused"))
            with mock.patch.dict(os.environ, {"CREDENTIALS_KEY": f"{new},{old}"}):
                get_settings.cache_clear()
                self.assertEqual(decrypt(sealed, Path("unused")), "supplier-key")
                resealed = encrypt("supplier-key", Path("unused"))
            with mock.patch.dict(os.environ, {"CREDENTIALS_KEY": new}):
                get_settings.cache_clear()
                self.assertEqual(decrypt(resealed, Path("unused")), "supplier-key")
                self.assertIsNone(decrypt(sealed, Path("unused")))
        finally:
            get_settings.cache_clear()
