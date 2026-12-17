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


class HomeAssistantLoginTests(unittest.TestCase):
    def setUp(self):
        engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        Base.metadata.create_all(engine)
        self.patches = [
            mock.patch.object(auth, "SessionLocal", sessionmaker(engine, expire_on_commit=False)),
            mock.patch.object(auth, "get_settings", return_value=mock.Mock(allow_registration=None)),
        ]
        for patch in self.patches:
            patch.start()

    def tearDown(self):
        for patch in self.patches:
            patch.stop()

    def test_admin_with_no_accounts_gets_a_new_owner_account(self):
        account_id, token = auth.home_assistant_login("abc123", "Chris", True)
        account = auth.account_for_session(token)
        self.assertEqual(account.id, account_id)
        self.assertEqual(account.email, "chris@homeassistant.local")
        # The same Home Assistant user comes back to the same account.
        self.assertEqual(auth.home_assistant_login("abc123", "Chris", True)[0], account_id)

    def test_admin_is_linked_to_the_existing_owner(self):
        owner_id, _ = auth.create_account("owner@example.com", "a-long-password")
        self.assertEqual(auth.home_assistant_login("abc123", "chris", True)[0], owner_id)

    def test_non_admin_is_not_signed_in_until_linked(self):
        auth.create_account("owner@example.com", "a-long-password")
        self.assertIsNone(auth.home_assistant_login("guest1", "guest", False))

    def test_malformed_user_id_is_refused(self):
        self.assertIsNone(auth.home_assistant_login("../../x", "chris", True))
        self.assertIsNone(auth.home_assistant_login("", "chris", True))


class ResetPasswordTests(HomeAssistantLoginTests):
    def test_reset_changes_password_and_signs_out(self):
        _, old_session = auth.create_account("owner@example.com", "a-long-password")
        self.assertTrue(auth.reset_password(" Owner@Example.com ", "a-new-long-password"))
        self.assertIsNone(auth.account_for_session(old_session))
        with self.assertRaises(ValueError):
            auth.login("owner@example.com", "a-long-password")
        auth.login("owner@example.com", "a-new-long-password")

    def test_unknown_email(self):
        self.assertFalse(auth.reset_password("nobody@example.com", "a-new-long-password"))


if __name__ == "__main__":
    unittest.main()
