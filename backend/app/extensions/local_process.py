"""Local-only subprocess boundary for custom integrations.

The future home agent owns execution. This helper establishes the wire rule now:
JSON input/output over stdio, a restricted environment, explicit timeouts, and no
in-process imports. It is deliberately not used by a hosted backend.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path


async def invoke_local_extension(entrypoint: Path, request: dict, config: dict, timeout: float = 10.0) -> dict:
    if not entrypoint.is_file():
        raise ValueError("Local extension entrypoint is missing")
    process = await asyncio.create_subprocess_exec(
        str(entrypoint), "--stdio", cwd=str(entrypoint.parent),
        env={"PATH": "/usr/bin:/bin", "LIFNA_EXTENSION_CONFIG": json.dumps(config)},
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, _stderr = await asyncio.wait_for(process.communicate((json.dumps(request) + "\n").encode()), timeout)
    except asyncio.TimeoutError:
        process.kill()
        await process.wait()
        raise ValueError("Local extension timed out")
    if process.returncode != 0:
        raise ValueError("Local extension exited unsuccessfully")
    response = json.loads(stdout.decode())
    if not isinstance(response, dict):
        raise ValueError("Local extension returned an invalid response")
    return response
