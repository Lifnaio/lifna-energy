import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app import assistant_insights as ai
from app.assistant import AssistantConfig
from app.db import Account, Base

NOW = datetime(2026, 12, 18, 5, 0, tzinfo=timezone.utc)
CONFIG = AssistantConfig(True, "k", "claude-sonnet-5-5", "medium", 30)


class FakeBatches:
    def __init__(self):
        self.created = []
        self.status = "in_progress"
        self.items = []

    def create(self, requests):
        self.created.append(requests)
        return SimpleNamespace(id="msgbatch_1")

    def retrieve(self, batch_id):
        return SimpleNamespace(id=batch_id, processing_status=self.status)

    def results(self, batch_id):
        return iter(self.items)


def succeeded(household_id, body, stop_reason="end_turn"):
    message = SimpleNamespace(stop_reason=stop_reason, model="claude-sonnet-5-5",
                              content=[SimpleNamespace(type="text", text=json.dumps(body))])
    return SimpleNamespace(custom_id=f"household-{household_id}", result=SimpleNamespace(type="succeeded", message=message))


class InsightsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        engine = create_engine(f"sqlite:///{self.temp.name}/p.db")
        Base.metadata.create_all(engine)
        self.sessions = sessionmaker(engine, expire_on_commit=False)
        with self.sessions() as db:
            db.add_all([Account(id=1, email="a@example.com", password_hash="x"),
                        Account(id=2, email="b@example.com", password_hash="x"),
                        Account(id=3, email="c@example.com", password_hash="x")])
            db.commit()
        self.batches = FakeBatches()
        self.client = SimpleNamespace(messages=SimpleNamespace(batches=self.batches))

    def tearDown(self):
        self.temp.cleanup()

    def gather(self, household_id):
        if household_id == 2:
            return None  # Nothing connected.
        if household_id == 3:
            raise RuntimeError("provider down")
        return {"heating": {"connected": True}}

    def test_request_is_cached_structured_and_has_no_tools(self):
        request = ai.request_for(1, {"a": 1}, "claude-sonnet-5-5", "medium", "2026-12-18")
        params = request["params"]
        self.assertEqual(request["custom_id"], "household-1")
        self.assertEqual(params["system"][0]["cache_control"], {"type": "ephemeral"})
        self.assertEqual(params["output_config"]["format"]["type"], "json_schema")
        self.assertNotIn("tools", params)
        self.assertNotIn("fallbacks", params)  # The Batches API rejects it.
        self.assertIn('{"a":1}', params["messages"][0]["content"])

    def test_due_once_a_day_after_half_four(self):
        self.assertFalse(ai.due(datetime(2026, 12, 18, 4, 0, tzinfo=timezone.utc), self.sessions))
        self.assertTrue(ai.due(NOW, self.sessions))
        ai.submit(self.client, self.gather, CONFIG, NOW, self.sessions)
        self.assertFalse(ai.due(NOW + timedelta(hours=3), self.sessions))
        self.assertTrue(ai.due(NOW + timedelta(days=1), self.sessions))

    def test_submits_one_batch_for_connected_households(self):
        self.assertEqual(ai.submit(self.client, self.gather, CONFIG, NOW, self.sessions), "msgbatch_1")
        self.assertEqual([r["custom_id"] for r in self.batches.created[0]], ["household-1"])

    def test_collects_results_when_ended(self):
        ai.submit(self.client, self.gather, CONFIG, NOW, self.sessions)
        self.assertIsNone(ai.collect(self.client, NOW, self.sessions))  # Still running.
        self.batches.status = "ended"
        self.batches.items = [
            succeeded(1, {"summary": "Mild day.", "suggestions": [{"title": "Lower the curve", "detail": "d", "area": "heating",
                                                                   "estimated_benefit": "about £3 a month"}] * 6}),
            succeeded(9, {"summary": "x", "suggestions": []}, stop_reason="refusal"),
            SimpleNamespace(custom_id="household-5", result=SimpleNamespace(type="errored")),
        ]
        self.assertEqual(ai.collect(self.client, NOW + timedelta(hours=1), self.sessions), 1)
        saved = ai.latest(1, self.sessions)
        self.assertEqual(saved["summary"], "Mild day.")
        self.assertEqual(len(saved["suggestions"]), 4)
        self.assertEqual(saved["date"], "2026-12-18")
        self.assertIsNone(ai.latest(9, self.sessions))
        self.assertIsNone(ai.collect(self.client, NOW + timedelta(hours=2), self.sessions))  # Only once.

    def test_gives_up_on_a_stuck_batch(self):
        ai.submit(self.client, self.gather, CONFIG, NOW, self.sessions)
        ai.collect(self.client, NOW + timedelta(hours=27), self.sessions)
        self.assertIsNone(ai.collect(self.client, NOW + timedelta(hours=28), self.sessions))
        self.assertEqual(self.batches.created and len(self.batches.created), 1)


if __name__ == "__main__":
    unittest.main()
