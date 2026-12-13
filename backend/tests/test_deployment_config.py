import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from cryptography.fernet import Fernet

from app.config import Settings, normalize_database_url
from app.local_secrets import decrypt, encrypt


class DatabaseUrlTests(unittest.TestCase):
    def test_plain_postgres_urls_use_psycopg3(self):
        self.assertEqual(normalize_database_url("postgresql://u:p@db.example/app?sslmode=require"),
                         "postgresql+psycopg://u:p@db.example/app?sslmode=require")
        self.assertEqual(normalize_database_url("postgres://u:p@db.example/app"), "postgresql+psycopg://u:p@db.example/app")

    def test_explicit_drivers_and_sqlite_are_unchanged(self):
        for url in ("postgresql+psycopg://u@h/d", "postgresql+psycopg2://u@h/d", "sqlite:///./data/lifna_energy.db"):
            self.assertEqual(normalize_database_url(url), url)


class ConfiguredCredentialsKeyTests(unittest.TestCase):
    def test_env_key_is_used_and_no_key_file_is_written(self):
        key = Fernet.generate_key().decode()
        with tempfile.TemporaryDirectory() as directory, patch("app.local_secrets.get_settings", return_value=Settings(credentials_key=key)):
            key_path = Path(directory) / "credentials.key"
            sealed = encrypt("octopus-private-key", key_path)
            self.assertFalse(key_path.exists())
            self.assertEqual(Fernet(key.encode()).decrypt(sealed.encode()).decode(), "octopus-private-key")
            self.assertEqual(decrypt(sealed, key_path), "octopus-private-key")
