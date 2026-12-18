import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app import assistant_jobs as jobs
from app.db import Base

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc)


class Readable(Exception):
    pass


class JobTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        engine = create_engine(f"sqlite:///{self.temp.name}/j.db", connect_args={"check_same_thread": False})
        Base.metadata.create_all(engine)
        self.sessions = sessionmaker(engine, expire_on_commit=False)

    def tearDown(self):
        self.temp.cleanup()

    def run_job(self, work, **kwargs):
        job = jobs.start(1, work, sessions=self.sessions, **kwargs)
        jobs.wait(job, 5)
        return job

    def test_returns_the_answer(self):
        job = self.run_job(lambda: {"reply": "Hello"})
        self.assertEqual(jobs.result(1, job, sessions=self.sessions), {"reply": "Hello"})
        self.assertIsNone(jobs.result(1, "other", sessions=self.sessions))
        self.assertIsNone(jobs.result(2, job, sessions=self.sessions))

    def test_running_until_done(self):
        release = threading.Event()
        job = jobs.start(1, lambda: release.wait(5) and {"reply": "Done"}, sessions=self.sessions)
        self.assertEqual(jobs.result(1, job, sessions=self.sessions), {"status": "running"})
        release.set()
        jobs.wait(job, 5)
        self.assertEqual(jobs.result(1, job, sessions=self.sessions), {"reply": "Done"})

    def test_readable_errors_keep_their_message_and_status(self):
        def fail():
            raise Readable("You've asked a lot of questions this hour.")
        job = self.run_job(fail, errors={Readable: 429})
        with self.assertRaises(jobs.Failed) as caught:
            jobs.result(1, job, sessions=self.sessions)
        self.assertEqual(caught.exception.status, 429)
        self.assertIn("a lot of questions", str(caught.exception))

    def test_unexpected_errors_are_logged_not_shown(self):
        def crash():
            raise KeyError("secret internals")
        with self.assertLogs("app.assistant_jobs", "ERROR"):
            job = self.run_job(crash)
        with self.assertRaises(jobs.Failed) as caught:
            jobs.result(1, job, sessions=self.sessions)
        self.assertEqual(caught.exception.status, 500)
        self.assertNotIn("secret", str(caught.exception))

    def test_a_job_left_running_by_a_restart_fails(self):
        release = threading.Event()
        job = jobs.start(1, lambda: release.wait(5) and {}, now=NOW, sessions=self.sessions)
        with self.assertRaises(jobs.Failed):
            jobs.result(1, job, now=NOW + jobs.STALE_AFTER + timedelta(seconds=1), sessions=self.sessions)
        release.set()
        jobs.wait(job, 5)


if __name__ == "__main__":
    unittest.main()
