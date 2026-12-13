import unittest
from fastapi import HTTPException
from app.main import client_route

class ClientRouteTests(unittest.TestCase):
    def test_nested_routes_use_shell(self):
        for path in ('home', 'costs', 'heating', 'settings/integrations/octopus', 'unknown'):
            self.assertEqual(str(client_route(path).path).split('/')[-1], 'index.html')

    def test_missing_api_and_assets_are_not_html(self):
        for path in ('api/v1/missing', 'assets/missing.js', 'ui/missing', 'missing.png'):
            with self.assertRaises(HTTPException) as error:
                client_route(path)
            self.assertEqual(error.exception.status_code, 404)
