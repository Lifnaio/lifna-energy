import inspect
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace

from app import assistant
from app.assistant import AssistantConfig, AssistantUnavailable, WRITE_TOOLS, RateLimited, TOOL_NAMES, TOOLS, answer, run_tool

NOW = datetime(2026, 12, 18, 9, 0, tzinfo=timezone.utc)
CONFIG = AssistantConfig(enabled=True, api_key="test-key", model="claude-sonnet-5-5", effort="medium", requests_per_hour=100)


def text(value):
    return SimpleNamespace(type="text", text=value)


def tool_use(name, arguments=None, id="toolu_1"):
    return SimpleNamespace(type="tool_use", name=name, input=arguments or {}, id=id)


class FakeClient:
    """Stands in for anthropic.Anthropic: returns queued responses and records each request."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.requests = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self.create))

    def create(self, **request):
        self.requests.append({**request, "messages": list(request["messages"])})
        return self.responses.pop(0)


def response(stop_reason, *content):
    return SimpleNamespace(stop_reason=stop_reason, content=list(content))


def loaders(**overrides):
    base = {name: (lambda **_: {"ok": True}) for name in TOOL_NAMES}
    return {**base, **overrides}


class AnswerTests(unittest.TestCase):
    def setUp(self):
        assistant.limiter = assistant._RateLimiter()

    def test_looks_up_data_then_answers(self):
        client = FakeClient(
            response("tool_use", text("Checking."), tool_use("get_costs", {"period": "today"})),
            response("end_turn", text("You've spent £3.21 so far today.")))
        seen = {}
        result = answer([{"role": "user", "content": "How much today?"}],
                        loaders(get_costs=lambda period, date=None: seen.setdefault("period", period) and {"net_gbp": "3.21"}),
                        CONFIG, 1, client=client, now=NOW)
        self.assertEqual(result["reply"], "You've spent £3.21 so far today.")
        self.assertEqual(result["tools_used"], ["get_costs"])
        self.assertEqual(seen["period"], "today")
        second = client.requests[1]["messages"]
        self.assertEqual(second[-1]["content"][0]["tool_use_id"], "toolu_1")
        self.assertFalse(second[-1]["content"][0]["is_error"])

    def test_request_shape(self):
        client = FakeClient(response("end_turn", text("Hi.")))
        answer([{"role": "user", "content": "Hello"}], loaders(), CONFIG, 1, client=client, now=NOW)
        request = client.requests[0]
        self.assertEqual(request["model"], "claude-sonnet-5-5")
        self.assertEqual(request["thinking"], {"type": "adaptive"})
        self.assertEqual(request["output_config"], {"effort": "medium"})
        self.assertEqual(request["fallbacks"], "default")
        self.assertIs(request["tools"], TOOLS)
        # The time goes in the question, so the system prompt stays the same and caches.
        self.assertEqual(request["system"], assistant.SYSTEM_PROMPT)
        self.assertIn("2026-12-18T09:00", request["messages"][-1]["content"])

    def test_failing_tool_is_reported_not_raised(self):
        def broken():
            raise RuntimeError("provider down")
        client = FakeClient(response("tool_use", tool_use("get_heating")), response("end_turn", text("Heating data is unavailable.")))
        answer([{"role": "user", "content": "Is it warm?"}], loaders(get_heating=broken), CONFIG, 1, client=client, now=NOW)
        result = client.requests[1]["messages"][-1]["content"][0]
        self.assertTrue(result["is_error"])
        self.assertNotIn("provider down", result["content"])

    def test_refusal_gets_a_polite_reply(self):
        client = FakeClient(response("refusal"))
        result = answer([{"role": "user", "content": "x"}], loaders(), CONFIG, 1, client=client, now=NOW)
        self.assertIn("home's energy", result["reply"])

    def test_stops_after_too_many_lookups(self):
        client = FakeClient(*[response("tool_use", tool_use("get_plan")) for _ in range(assistant.MAX_TOOL_ROUNDS + 1)])
        result = answer([{"role": "user", "content": "Plan?"}], loaders(), CONFIG, 1, client=client, now=NOW)
        self.assertIn("narrower question", result["reply"])

    def test_asks_for_the_answer_on_the_last_round(self):
        rounds = [response("tool_use", tool_use("get_plan")) for _ in range(assistant.MAX_TOOL_ROUNDS)]
        client = FakeClient(*rounds, response("end_turn", text("Here's what I found.")))
        result = answer([{"role": "user", "content": "Plan?"}], loaders(), CONFIG, 1, client=client, now=NOW)
        self.assertEqual(result["reply"], "Here's what I found.")
        last = client.requests[-1]["messages"][-1]["content"]
        self.assertIn("No more lookups", last[-1]["text"])

    def test_answers_when_out_of_time(self):
        client = FakeClient(response("tool_use", tool_use("get_plan")), response("end_turn", text("Short answer.")))
        ticks = []  # the clock jumps past the budget once the first lookup has been asked for
        original = assistant.time.monotonic
        assistant.time.monotonic = lambda: assistant.ANSWER_BUDGET_S + 1 if client.requests else ticks.append(1) or 0.0
        try:
            result = answer([{"role": "user", "content": "Plan?"}], loaders(), CONFIG, 1, client=client, now=NOW)
        finally:
            assistant.time.monotonic = original
        self.assertEqual(result["reply"], "Short answer.")
        self.assertIn("No more lookups", client.requests[-1]["messages"][-1]["content"][-1]["text"])

    def test_long_earlier_answers_are_trimmed(self):
        client = FakeClient(response("end_turn", text("OK")))
        long_reply = "a" * 5000 + "b" * 5000
        answer([{"role": "user", "content": "Hi"}, {"role": "assistant", "content": long_reply},
                {"role": "user", "content": "I export the battery at night"}], loaders(), CONFIG, 1, client=client, now=NOW)
        sent = client.requests[0]["messages"][1]["content"]
        self.assertLess(len(sent), 6100)
        self.assertTrue(sent.startswith("a") and sent.endswith("b"))

    def test_night_export_tool_is_a_read(self):
        self.assertIn("get_night_export_check", TOOL_NAMES)
        self.assertNotIn("get_night_export_check", WRITE_TOOLS)
        self.assertIn("get_night_export_check", assistant.SYSTEM_PROMPT)

    def test_off_unless_enabled_with_a_key(self):
        for config in (AssistantConfig(False, "k", "m", "medium", 10), AssistantConfig(True, None, "m", "medium", 10)):
            with self.assertRaises(AssistantUnavailable):
                answer([{"role": "user", "content": "Hi"}], loaders(), config, 1, client=FakeClient())

    def test_rate_limited_per_household(self):
        config = AssistantConfig(True, "k", "m", "medium", 2)
        client = FakeClient(*[response("end_turn", text("ok")) for _ in range(3)])
        for _ in range(2):
            answer([{"role": "user", "content": "Hi"}], loaders(), config, 7, client=client, now=NOW)
        with self.assertRaises(RateLimited):
            answer([{"role": "user", "content": "Hi"}], loaders(), config, 7, client=client, now=NOW)
        answer([{"role": "user", "content": "Hi"}], loaders(), config, 8, client=client, now=NOW)

    def test_history_starts_with_the_household(self):
        client = FakeClient(response("end_turn", text("ok")))
        answer([{"role": "assistant", "content": "Earlier"}, {"role": "user", "content": "Now"}], loaders(), CONFIG, 1, client=client, now=NOW)
        self.assertEqual([m["role"] for m in client.requests[0]["messages"]], ["user"])


class ReadOnlyTests(unittest.TestCase):
    """The assistant must never be able to change anything."""

    def test_tools_are_reads_apart_from_notes_and_plan_adjustments(self):
        self.assertEqual({name for name in TOOL_NAMES if not name.startswith("get_")}, set(WRITE_TOOLS))

    def test_unknown_tool_is_refused(self):
        content, is_error = run_tool("set_battery_control", {"enabled": True}, {"set_battery_control": lambda **_: "done"})
        self.assertTrue(is_error)

    def test_loaders_match_tools_and_call_no_writers(self):
        from app import main
        loaders = main.assistant_loaders(SimpleNamespace(id=1))
        self.assertEqual(set(loaders), set(TOOL_NAMES))
        source = inspect.getsource(main.assistant_loaders)
        for writer in ("set_enabled", "set_paused", "request_restore", "save_settings", "queue", "send_command",
                       "plan_adjustments.approve", "plan_adjustments.remove"):
            self.assertNotIn(writer, source)
        # The only writes are the household notes and plan adjustments.
        self.assertIn("plan_adjustments.add", source)
        self.assertIn("household_profile.add_note", source)
        self.assertIn("household_profile.remove_note", source)

    def test_prompt_states_the_limits(self):
        self.assertIn("You cannot change anything", assistant.SYSTEM_PROMPT)
        self.assertIn("legionella", assistant.SYSTEM_PROMPT)
        self.assertIn("Heat Geek", assistant.SYSTEM_PROMPT)
        self.assertIn("24 to 25 degrees", assistant.SYSTEM_PROMPT)  # Radiant cooling: don't chase low air temperatures.


class ConfigTests(unittest.TestCase):
    def test_defaults_to_sonnet_and_accepts_opus(self):
        from app.config import Settings
        self.assertEqual(Settings(_env_file=None).assistant_model, "claude-sonnet-5-5")
        self.assertEqual(Settings(_env_file=None, assistant_model="claude-opus-5-5").assistant_model, "claude-opus-5-5")


class RouteTests(unittest.TestCase):
    def test_chat_needs_sign_in(self):
        from fastapi.testclient import TestClient
        from app.main import app
        client = TestClient(app)
        self.assertEqual(client.post("/api/v1/assistant/chat", json={"messages": [{"role": "user", "content": "Hi"}]}).status_code, 401)
        self.assertEqual(client.get("/api/v1/assistant").status_code, 401)
        self.assertEqual(client.post("/api/v1/plan/adjustments/abc/approve").status_code, 401)
        self.assertEqual(client.get("/api/v1/plan/adjustments").status_code, 401)


class ChatEndpointTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        from unittest.mock import patch
        from sqlalchemy import create_engine
        from sqlalchemy.orm import sessionmaker
        from app.db import Base
        self.temp = tempfile.TemporaryDirectory()
        engine = create_engine(f"sqlite:///{self.temp.name}/chat.db", connect_args={"check_same_thread": False})
        Base.metadata.create_all(engine)
        self.patcher = patch("app.assistant_jobs.SessionLocal", sessionmaker(engine, expire_on_commit=False))
        self.patcher.start()

    def tearDown(self):
        self.patcher.stop()
        self.temp.cleanup()

    def test_slow_answer_comes_back_by_polling(self):
        import threading
        from unittest.mock import patch
        from fastapi.testclient import TestClient
        from app import main
        release = threading.Event()

        def slow_answer(messages, loaders, config, household_id):
            release.wait(5)
            return {"reply": f"Answer to {messages[-1]['content']}", "tools_used": []}

        client = TestClient(main.app)
        with patch("app.main.require_account", return_value=SimpleNamespace(id=4242)), \
                patch("app.main.assistant_loaders", return_value={}), patch("app.assistant.answer", slow_answer), \
                patch("app.main.ASSISTANT_WAIT_S", 0.05):
            first = client.post("/api/v1/assistant/chat", json={"messages": [
                {"role": "assistant", "content": "x" * 20000}, {"role": "user", "content": "night export?"}]})
            self.assertEqual(first.status_code, 202)
            job = first.json()["job"]
            self.assertEqual(client.get(f"/api/v1/assistant/chat/{job}").status_code, 202)
            release.set()
            with patch("app.main.ASSISTANT_WAIT_S", 5):
                done = client.get(f"/api/v1/assistant/chat/{job}")
            self.assertEqual(done.status_code, 200)
            self.assertEqual(done.json()["reply"], "Answer to night export?")
            self.assertEqual(client.get("/api/v1/assistant/chat/unknown").status_code, 404)

    def test_readable_failure_reaches_the_panel(self):
        from unittest.mock import patch
        from fastapi.testclient import TestClient
        from app import main

        def busy(*_args):
            raise AssistantUnavailable("The assistant is busy. Try again in a minute.")

        client = TestClient(main.app)
        with patch("app.main.require_account", return_value=SimpleNamespace(id=4243)), \
                patch("app.main.assistant_loaders", return_value={}), patch("app.assistant.answer", busy):
            failed = client.post("/api/v1/assistant/chat", json={"messages": [{"role": "user", "content": "Hi"}]})
        self.assertEqual(failed.status_code, 503)
        self.assertEqual(failed.json()["detail"], "The assistant is busy. Try again in a minute.")


if __name__ == "__main__":
    unittest.main()
