"""Run the background loops without the web server.

Use this as a dedicated background process (for example on Laravel Cloud)
together with BACKGROUND_WORKERS=false on the web process:

    python -m app.worker

Provider jobs are claimed with database leases, so running this alongside a
web process that still has BACKGROUND_WORKERS enabled is safe, just redundant.
"""
import asyncio
import signal

from .integrations.octopus_platform import service as octopus_service
from .plugins.runtime import plugin_registry
from .plugins.scheduler import plugin_worker
from .scheduler import observation_loop


async def main() -> None:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    await asyncio.gather(observation_loop(stop), octopus_service.worker(stop), plugin_worker(stop, plugin_registry()))


if __name__ == "__main__":
    asyncio.run(main())
