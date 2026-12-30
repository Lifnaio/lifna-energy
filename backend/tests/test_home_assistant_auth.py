import unittest
from unittest import mock

from starlette.requests import Request
from starlette.responses import Response

from app import main


def request(client_host, headers):
    return Request({"type": "http", "method": "GET", "path": "/api/v1/auth/me", "headers":
                    [(k.lower().encode(), v.encode()) for k, v in headers.items()], "client": (client_host, 1)})


ADMIN = {"X-Remote-User-Id": "abc123", "X-Remote-User-Name": "chris", "X-Remote-User-Groups": "system-admin,system-users"}


class HomeAssistantSessionTests(unittest.TestCase):
    def setUp(self):
        self.login = mock.patch.object(main, "home_assistant_login", return_value=(1, "token")).start()
        mock.patch.object(main, "account_for_session", return_value=mock.Mock(email="chris@homeassistant.local")).start()
        self.settings = mock.patch.object(main, "settings", mock.Mock(home_assistant_auth=True, secure_cookies=False)).start()

    def tearDown(self):
        mock.patch.stopall()

    def test_ingress_proxy_admin_is_signed_in_with_a_cookie(self):
        response = Response()
        result = main.home_assistant_session(request("172.30.32.2", ADMIN), response)
        self.assertEqual(result["id"], 1)
        self.login.assert_called_once_with("abc123", "chris", True)
        self.assertIn("lifna_session=token", response.headers["set-cookie"])

    def test_non_admin_flag_is_passed_through(self):
        main.home_assistant_session(request("172.30.32.2", {**ADMIN, "X-Remote-User-Groups": "system-users"}), Response())
        self.login.assert_called_once_with("abc123", "chris", False)

    def test_headers_from_anyone_else_are_ignored(self):
        for host in ("172.30.33.5", "127.0.0.1", "192.168.1.20"):
            self.assertIsNone(main.home_assistant_session(request(host, ADMIN), Response()))
        self.login.assert_not_called()

    def test_off_unless_enabled(self):
        self.settings.home_assistant_auth = False
        self.assertIsNone(main.home_assistant_session(request("172.30.32.2", ADMIN), Response()))
        self.login.assert_not_called()

    def test_no_user_header_means_no_sign_in(self):
        self.assertIsNone(main.home_assistant_session(request("172.30.32.2", {}), Response()))

    def test_existing_session_says_whether_home_assistant_signs_it_in(self):
        with mock.patch.object(main, "home_assistant_account_id", return_value=7):
            self.assertTrue(main.signed_in_by_home_assistant(request("172.30.32.2", ADMIN), 7))
            self.assertFalse(main.signed_in_by_home_assistant(request("172.30.32.2", ADMIN), 8))
            self.assertFalse(main.signed_in_by_home_assistant(request("192.168.1.20", ADMIN), 7))
            self.assertFalse(main.signed_in_by_home_assistant(request("172.30.32.2", {}), 7))
            self.settings.home_assistant_auth = False
            self.assertFalse(main.signed_in_by_home_assistant(request("172.30.32.2", ADMIN), 7))


if __name__ == "__main__":
    unittest.main()
