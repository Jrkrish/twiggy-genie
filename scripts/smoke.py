"""Quick check of a running server, using only what the contest's own tests can use.

    uv run python scripts/smoke.py                      # local
    uv run python scripts/smoke.py https://your-app     # live, after every deploy
"""

import asyncio
import sys
import time

import httpx
import httpx2
from mcp import Client

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000").rstrip("/")


def connect(mode: str, **profile) -> Client:
    response = httpx.post(f"{BASE}/api/eval/token", json=profile, timeout=90)
    response.raise_for_status()
    token = response.json()["token"]

    def add_token(request):
        request.headers["Authorization"] = f"Bearer {token}"
        return request

    return Client(f"{BASE}/mcp", auth=httpx2.FunctionAuth(add_token), mode=mode)


def check(label: str, passed: bool) -> None:
    print(("PASS  " if passed else "FAIL  ") + label)
    if not passed:
        sys.exit(1)


async def order_once(mode: str) -> None:
    print(f"--- {'current' if mode == 'auto' else 'older'} MCP protocol")
    profile = {"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}
    async with connect(mode, **profile) as user, connect(mode, **profile) as stranger:
        menu = await user.call_tool("get_menu", {"restaurant_id": "R001"})
        check("get_menu R001", len(menu.structured_content["dishes"]) == 25)
        check("chicken refused for a vegetarian", (await user.call_tool("add_to_cart", {"dish_id": "D0002"})).is_error)
        check("add_to_cart D0001", not (await user.call_tool("add_to_cart", {"dish_id": "D0001"})).is_error)
        check("place_order refused without a confirmation", (await user.call_tool("place_order", {"confirmation_id": "x"})).is_error)
        preview = (await user.call_tool("preview_order", {})).structured_content
        placed = (await user.call_tool("place_order", {"confirmation_id": preview["confirmation_id"]})).structured_content
        check("order placed after preview", placed["status"] == "placed")
        order = {"order_id": placed["order"]["order_id"]}
        check("track_order", (await user.call_tool("track_order", order)).structured_content["status"] == "PLACED")
        check("another user cannot track it", (await stranger.call_tool("track_order", order)).is_error)
        check("cancel_order", (await user.call_tool("cancel_order", order)).structured_content["status"] == "CANCELLED")


async def main() -> None:
    started = time.perf_counter()
    print(httpx.get(f"{BASE}/health", timeout=90).json())
    for mode in ("auto", "legacy"):  # we don't know which version the contest's test client speaks
        await order_once(mode)
    print(f"All good at {BASE} in {time.perf_counter() - started:.1f}s")


asyncio.run(main())
