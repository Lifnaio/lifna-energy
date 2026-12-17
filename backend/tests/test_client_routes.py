import unittest
from fastapi import HTTPException
from starlette.requests import Request
from app.main import client_route


def request(headers=None):
    raw = [(key.lower().encode(), value.encode()) for key, value in (headers or {}).items()]
    return Request({"type": "http", "method": "GET", "path": "/", "headers": raw, "query_string": b""})


class ClientRouteTests(unittest.TestCase):
    def setUp(self):
        # CI runs these tests before the frontend is built, so serve a stand-in page.
        import tempfile
        from pathlib import Path
        from unittest import mock
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        Path(folder.name, "index.html").write_text('<!doctype html><html><head><title>t</title></head><body><div id="root"></div></body></html>')
        patcher = mock.patch("app.main.static_dir", Path(folder.name))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_nested_routes_use_shell(self):
        for path in ('home', 'costs', 'heating', 'settings/integrations/octopus', 'unknown'):
            body = client_route(path, request()).body.decode()
            self.assertIn('<div id="root">', body)
            self.assertIn('<head><base href="/" />', body)
            self.assertNotIn('__LIFNA_BASE__', body)

    def test_home_assistant_ingress_prefix_is_written_into_the_page(self):
        body = client_route('costs', request({"X-Ingress-Path": "/api/hassio_ingress/AbC_12-x"})).body.decode()
        self.assertIn('<base href="/api/hassio_ingress/AbC_12-x/" />', body)
        self.assertIn('window.__LIFNA_BASE__="/api/hassio_ingress/AbC_12-x"', body)

    def test_unexpected_ingress_header_is_ignored(self):
        for value in ('/api/hassio_ingress/x"><script>alert(1)</script>', '/elsewhere', 'https://evil.example/'):
            body = client_route('home', request({"X-Ingress-Path": value})).body.decode()
            self.assertIn('<head><base href="/" />', body)
            self.assertNotIn('evil', body)
            self.assertNotIn('alert', body)

    def test_missing_api_and_assets_are_not_html(self):
        for path in ('api/v1/missing', 'assets/missing.js', 'ui/missing', 'missing.png'):
            with self.assertRaises(HTTPException) as error:
                client_route(path, request())
            self.assertEqual(error.exception.status_code, 404)
