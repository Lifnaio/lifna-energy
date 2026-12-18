import asyncio
import unittest
from urllib.parse import urlencode

from app.main import app


def call(method, path, headers=None, params=None):
    """Send one request straight to the ASGI app and return its status code."""
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method,
             "scheme": "http", "path": path, "raw_path": path.encode(), "root_path": "",
             "query_string": urlencode(params or {}).encode(), "server": ("testserver", 80), "client": ("127.0.0.1", 1),
             "headers": [(b"host", b"testserver"), *((k.lower().encode(), v.encode()) for k, v in (headers or {}).items())]}
    sent = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        sent.append(message)

    asyncio.run(app(scope, receive, send))
    return next(m["status"] for m in sent if m["type"] == "http.response.start")


class Client:
    def post(self, path, headers=None):
        return Response(call("POST", path, headers))

    def get(self, path, headers=None, params=None):
        return Response(call("GET", path, headers, params))


class Response:
    def __init__(self, status_code):
        self.status_code = status_code


class CrossSiteWriteTests(unittest.TestCase):
    def setUp(self):
        self.client = Client()

    def test_cross_site_api_writes_are_refused(self):
        for site in ("cross-site", "same-site"):
            response = self.client.post("/api/v1/auth/logout", headers={"Sec-Fetch-Site": site})
            self.assertEqual(response.status_code, 403)

    def test_same_origin_and_non_browser_writes_pass(self):
        self.assertEqual(self.client.post("/api/v1/auth/logout", headers={"Sec-Fetch-Site": "same-origin"}).status_code, 200)
        self.assertEqual(self.client.post("/api/v1/auth/logout").status_code, 200)

    def test_cross_site_reads_are_unaffected(self):
        self.assertEqual(self.client.get("/api/v1/health", headers={"Sec-Fetch-Site": "cross-site"}).status_code, 200)

    def test_location_lookup_requires_sign_in(self):
        self.assertEqual(self.client.get("/api/v1/weather/location", params={"query": "London"}).status_code, 401)

    def test_onboarding_rejects_out_of_range_coordinates(self):
        from app.main import OnboardingSelection
        from pydantic import ValidationError
        with self.assertRaises(ValidationError):
            OnboardingSelection(location={"latitude": 200, "longitude": 0})
        selection = OnboardingSelection(location={"latitude": 51.5, "longitude": -0.1, "timezone": "Europe/London", "name": "London", "extra": "ignored"})
        self.assertEqual(selection.location.timezone, "Europe/London")

    def test_household_questions_require_sign_in_and_validate(self):
        from app.main import HouseholdAnswers
        from pydantic import ValidationError
        self.assertEqual(self.client.get("/api/v1/onboarding/household").status_code, 401)
        self.assertEqual(HouseholdAnswers().model_dump(exclude_none=True), {"thermostats": [], "devices": []})
        for bad in ({"out_from": "25:00"}, {"showers_per_day": 99}, {"thermostats": ["unknown"]}, {"unknown_field": 1}):
            with self.assertRaises(ValidationError):
                HouseholdAnswers(**bad)


if __name__ == "__main__":
    unittest.main()


class StaticCacheTests(unittest.TestCase):
    def test_unhashed_brand_files_revalidate(self):
        import tempfile
        from pathlib import Path
        from app.main import RevalidatedStaticFiles
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, "logo.svg").write_text("<svg/>")
            files = RevalidatedStaticFiles(directory=directory)
            response = files.file_response(Path(directory, "logo.svg"), Path(directory, "logo.svg").stat(), {"type": "http", "method": "GET", "headers": []})
            self.assertEqual(response.headers["cache-control"], "no-cache")
