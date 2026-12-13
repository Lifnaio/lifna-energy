import asyncio
import unittest
from unittest import mock

from app import scheduler
from app.integrations.octopus_platform import service


async def no_wait(awaitable, timeout):
    awaitable.close()


class WorkerResilienceTests(unittest.TestCase):
    def test_worker_survives_a_database_error(self):
        async def scenario():
            stop = asyncio.Event()
            calls = []

            def households():
                calls.append(1)
                if len(calls) == 1:
                    raise RuntimeError("database unavailable")
                stop.set()
                return []

            with mock.patch.object(service, "configured_households", side_effect=households), \
                 mock.patch.object(service.asyncio, "wait_for", side_effect=no_wait):
                with self.assertLogs(service.logger, "ERROR"):
                    await service.worker(stop)
            return len(calls)

        self.assertEqual(asyncio.run(scenario()), 2)

    def test_heartbeat_loop_survives_a_database_error(self):
        async def scenario():
            stop = asyncio.Event()
            calls = []

            def heartbeat():
                calls.append(1)
                if len(calls) == 1:
                    raise RuntimeError("database unavailable")
                stop.set()

            with mock.patch.object(scheduler, "record_heartbeat", side_effect=heartbeat), \
                 mock.patch.object(scheduler.asyncio, "wait_for", side_effect=no_wait):
                with self.assertLogs(scheduler.logger, "ERROR"):
                    await scheduler.observation_loop(stop)
            return len(calls)

        self.assertEqual(asyncio.run(scenario()), 2)


if __name__ == "__main__":
    unittest.main()
