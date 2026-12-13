import unittest
from unittest import mock

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import auth
from app.db import Base


class AuthTests(unittest.TestCase):
    def setUp(self):
        engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        Base.metadata.create_all(engine)
        self.patches = [mock.patch.object(auth, "SessionLocal", sessionmaker(engine, expire_on_commit=False))]
        self.settings = mock.Mock(allow_registration=None)
        self.patches.append(mock.patch.object(auth, "get_settings", return_value=self.settings))
        for patch in self.patches:
            patch.start()
        auth._failed_logins.clear()

    def tearDown(self):
        for patch in self.patches:
            patch.stop()

    def test_only_first_account_registers_by_default(self):
        auth.create_account("owner@example.com", "a-long-password")
        with self.assertRaises(auth.RegistrationClosed):
            auth.create_account("stranger@example.com", "a-long-password")

    def test_registration_can_be_opened_or_closed(self):
        self.settings.allow_registration = False
        with self.assertRaises(auth.RegistrationClosed):
            auth.create_account("owner@example.com", "a-long-password")
        self.settings.allow_registration = True
        auth.create_account("owner@example.com", "a-long-password")
        auth.create_account("second@example.com", "a-long-password")

    def test_repeated_failures_are_throttled(self):
        auth.create_account("owner@example.com", "a-long-password")
        for _ in range(auth.MAX_FAILED_LOGINS):
            with self.assertRaises(ValueError):
                auth.login("owner@example.com", "wrong-password")
        with self.assertRaises(auth.TooManyAttempts):
            auth.login("Owner@Example.com", "a-long-password")

    def test_success_clears_failures(self):
        auth.create_account("owner@example.com", "a-long-password")
        for _ in range(auth.MAX_FAILED_LOGINS - 1):
            with self.assertRaises(ValueError):
                auth.login("owner@example.com", "wrong-password")
        account_id, token = auth.login("owner@example.com", "a-long-password")
        self.assertEqual(auth.account_for_session(token).id, account_id)
        self.assertNotIn("owner@example.com", auth._failed_logins)

    def test_unknown_email_is_rejected_like_a_wrong_password(self):
        with self.assertRaisesRegex(ValueError, "incorrect"):
            auth.login("nobody@example.com", "a-long-password")


if __name__ == "__main__":
    unittest.main()
