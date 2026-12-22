"""Runs the real service on a free port with a throwaway database, so tests go over HTTP like a real client."""

import json
import os
import socket
import tempfile
import threading
import time
from pathlib import Path

import httpx
import httpx2
import pytest
from mcp import Client

with socket.socket() as sock:
    sock.bind(("127.0.0.1", 0))
    PORT = sock.getsockname()[1]
BASE = f"http://127.0.0.1:{PORT}"

# Must be set before anything from `app` is imported.
_tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
# TEST_DATABASE_URL runs the same tests on Postgres. Use an empty database, never the live one.
os.environ["DATABASE_URL"] = os.getenv("TEST_DATABASE_URL") or f"sqlite:///{Path(_tmp.name) / 'test.db'}"
os.environ["PUBLIC_URL"] = BASE


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture(scope="session")
def base_url():
    import uvicorn

    from app.main import app

    server = uvicorn.Server(uvicorn.Config(app, port=PORT, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.time() + 30
    while not server.started:
        if not thread.is_alive() or time.time() > deadline:
            raise RuntimeError("The test server did not start")
        time.sleep(0.05)
    yield BASE
    server.should_exit = True
    thread.join(10)


class ToolRefused(Exception):
    def __init__(self, text: str):
        super().__init__(text)
        start = text.find("{")
        self.body = json.loads(text[start:]) if start >= 0 else {}
        self.code = self.body.get("error")


class McpUser:
    """One eval user calling tools over HTTP."""

    def __init__(self, base_url: str, **profile):
        self.base_url = base_url
        response = httpx.post(f"{base_url}/api/eval/token", json=profile)
        response.raise_for_status()
        self.token = response.json()["token"]

    def client(self) -> Client:
        def add_token(request):
            request.headers["Authorization"] = f"Bearer {self.token}"
            return request

        return Client(f"{self.base_url}/mcp", auth=httpx2.FunctionAuth(add_token))

    async def call(self, tool: str, **arguments):
        async with self.client() as client:
            result = await client.call_tool(tool, arguments)
        if result.is_error:
            raise ToolRefused(result.content[0].text)
        return result.structured_content


@pytest.fixture
def make_user(base_url):
    def make(diet="nonveg", allergens=(), city="Bengaluru", budget=None):
        return McpUser(base_url, diet=diet, allergens=list(allergens), city=city, budget=budget)

    return make
