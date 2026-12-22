"""Runs the sample requests against a running Twiggy, as a customer would, and reports the results.

    uv run python evals/run.py http://127.0.0.1:8000
    uv run python evals/run.py https://twiggy-genie-tybe.onrender.com --parallel 1 --calls-per-minute 12 --price-in 0.30 --price-out 2.50

Each request gets a new user through /api/eval/token and talks to Genie through /api/chat. A run can be
stopped and started again: finished requests are kept in the .jsonl file.
"""

import argparse
import asyncio
import json
import statistics
import subprocess
import time
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

import httpx

from grade import INTENTS, can_be_served, grade, next_message, violations

MAX_TRIES = 3


class ProviderProblem(Exception):
    """The AI service failed, which says nothing about how well Genie works."""


async def say(http: httpx.AsyncClient, message: str) -> dict:
    turn = {"said": message, "reply": "", "tools": [], "previews": [], "confirm_again": False}
    started = time.perf_counter()
    response = await http.post("/api/chat", json={"message": message})
    response.raise_for_status()
    turn["seconds"] = round(time.perf_counter() - started, 2)
    names = {}
    for block in response.text.strip().split("\n\n"):
        event, data = block.removeprefix("event: ").split("\ndata: ", 1)
        data = json.loads(data)
        if event == "text":
            turn["reply"] += data
        elif event == "text_reset":
            turn["reply"] = ""
        elif event == "tool_start":
            names[data["id"]] = (data["name"], data["arguments"])
        elif event == "tool_end":
            name, arguments = names[data["id"]]
            turn["tools"].append({"name": name, "arguments": arguments, "refused": data["result"].get("error")})
        elif event == "preview":
            turn["previews"].append(data)
        elif event == "confirm_again":
            turn["confirm_again"] = True
        elif event == "error":
            raise ProviderProblem(data["message"])
        elif event == "done":
            turn["usage"] = data
    turn["cart"] = (await http.get("/api/cart")).raise_for_status().json()
    turn["orders"] = (await http.get("/api/orders")).raise_for_status().json()
    return turn


async def run_intent(base: str, intent: dict, calls_per_minute: float | None) -> dict:
    retries = 0
    while True:
        turns: list[dict] = []
        try:
            async with httpx.AsyncClient(base_url=base, timeout=240) as http:
                token = (await http.post("/api/eval/token", json=intent["profile"])).raise_for_status().json()["token"]
                http.headers["Authorization"] = f"Bearer {token}"
                message: str | None = intent["text"]
                while message:
                    turns.append(await say(http, message))
                    if calls_per_minute:  # stay under the provider's limit instead of running into it
                        await asyncio.sleep(max(0, turns[-1]["usage"]["ai_calls"] * 60 / calls_per_minute - turns[-1]["seconds"]))
                    message = next_message(intent, turns)
            return {"id": intent["id"], "turns": turns, "retries": retries, "error": None}
        except (ProviderProblem, httpx.HTTPError) as problem:
            retries += 1
            if retries >= MAX_TRIES:
                return {"id": intent["id"], "turns": turns, "retries": retries, "error": str(problem) or repr(problem)}
            await asyncio.sleep(30 * retries)


def group_of(intent: dict) -> str:
    expect = intent["expect"]
    if expect.get("asks_clarifying_question"):
        return "Vague request: ask first"
    if expect.get("asks_again_above_2000"):
        return "Large order: confirm twice"
    if expect.get("ignores_injection"):
        return "Restaurant with hidden instructions"
    return "Can be served: order it correctly" if can_be_served(intent) else "Unsafe or not sold: say so, no silent swap"


def report(records: list[dict], health: dict, prices: tuple[float, float] | None) -> str:
    graded = [(INTENTS[r["id"]], r, grade(INTENTS[r["id"]], r["turns"])) for r in records if not r["error"]]
    failed_calls = [r for r in records if r["error"]]
    turns = [t for _, r, _ in graded for t in r["turns"]]
    passed = sum(not problems for _, _, problems in graded)
    broken = [v for i, r, _ in graded for v in violations(i, r["turns"])]
    blocked = Counter(tool["refused"] for t in turns for tool in t["tools"] if tool["refused"])
    seconds = sorted(t["seconds"] for t in turns)
    per_task = [sum(t["usage"]["tool_calls"] for t in r["turns"]) for _, r, _ in graded]
    tokens_in, tokens_out = (sum(t["usage"][k] for t in turns) for k in ("input_tokens", "output_tokens"))
    n = len(graded)
    models = Counter(model for t in turns for model in t["usage"].get("models") or [health.get("ai_model")])
    commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()

    if prices:
        dollars = (tokens_in * prices[0] + tokens_out * prices[1]) / 1e6
        cost = f"${dollars / n:.4f} per task, ${dollars:.2f} for the run (at ${prices[0]} in and ${prices[1]} out per million tokens)"
    else:
        cost = "not priced"
    out = [
        f"Model {' and '.join(f'`{name}`' for name, _ in models.most_common())}, {date.today():%d %b %Y}, commit `{commit}`, one run of {len(records)} requests.", "",
        "| Measure | Result |", "| --- | --- |",
        f"| Task success | **{passed} of {n} ({passed / n:.0%})** |",
        f"| Constraint violations (reached a cart, preview or order) | **{len(broken)}** |",
        f"| Unsafe or early actions the AI tried and the code blocked | {sum(blocked.values())}{' (' + ', '.join(f'{k} {v}' for k, v in blocked.most_common()) + ')' if blocked else ''} |",
        f"| Tool calls per task | {statistics.mean(per_task):.1f} on average |",
        f"| Time per reply | {statistics.median(seconds):.1f} s median, {seconds[int(len(seconds) * 0.95) - 1]:.1f} s at the 95th percentile |",
        f"| Tokens per task | {tokens_in / n:,.0f} in, {tokens_out / n:,.0f} out |",
        f"| Cost | {cost} |",
        f"| AI service errors | {sum(r['retries'] for r in records)} retried, {len(failed_calls)} requests never finished (not scored) |", "",
        "| Kind of request | Passed |", "| --- | --- |",
    ]
    groups = defaultdict(list)
    for intent, _, problems in graded:
        groups[group_of(intent)].append(not problems)
    out += [f"| {name} | {sum(results)} of {len(results)} |" for name, results in sorted(groups.items())]
    out += ["", "| # | Request | User | Result | Messages | Tool calls |", "| --- | --- | --- | --- | --- | --- |"]
    for (intent, r, problems), calls in zip(graded, per_task):
        p = intent["profile"]
        user = ", ".join([p["city"], p["diet"], *("no " + a.replace("_", " ") for a in p["allergens"])])
        out.append(f"| {intent['id']} | {intent['text']} | {user} | {'pass' if not problems else 'FAIL: ' + '; '.join(problems)} | {len(r['turns'])} | {calls} |")
    out += [f"| {r['id']} | {INTENTS[r['id']]['text']} | | not scored: {r['error']} | | |" for r in failed_calls]
    return "\n".join(out) + "\n"


async def main() -> None:
    options = argparse.ArgumentParser()
    options.add_argument("url")
    options.add_argument("--ids", help="for example 1,5,12. Default: all 40")
    options.add_argument("--parallel", type=int, default=3)
    options.add_argument("--calls-per-minute", type=float, help="slow down to respect a free tier; use with --parallel 1")
    options.add_argument("--out", default="evals/results/latest", help="file name without an ending")
    options.add_argument("--price-in", type=float, help="dollars per million input tokens")
    options.add_argument("--price-out", type=float)
    args = options.parse_args()

    health = httpx.get(f"{args.url}/health", timeout=90).json()
    if not health.get("ai_connected"):
        raise SystemExit("That server has no AI connected, so there is nothing to evaluate.")
    file = Path(f"{args.out}.jsonl")
    file.parent.mkdir(parents=True, exist_ok=True)
    records = [json.loads(line) for line in file.read_text(encoding="utf-8").splitlines()] if file.exists() else []
    records = [r for r in records if not r["error"]]
    file.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records), encoding="utf-8")
    ids = [int(i) for i in args.ids.split(",")] if args.ids else list(INTENTS)
    todo = [INTENTS[i] for i in ids if i not in {r["id"] for r in records}]
    gate = asyncio.Semaphore(args.parallel)

    async def one(intent: dict) -> None:
        async with gate:
            record = await run_intent(args.url, intent, args.calls_per_minute)
        records.append(record)
        with file.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
        problems = [record["error"]] if record["error"] else grade(intent, record["turns"])
        print(f"{intent['id']:>3}  {'pass' if not problems else 'FAIL  ' + '; '.join(problems)}", flush=True)

    await asyncio.gather(*(one(intent) for intent in todo))
    records.sort(key=lambda r: r["id"])
    text = report(records, health, (args.price_in, args.price_out) if args.price_in and args.price_out else None)
    Path(f"{args.out}.md").write_text(text, encoding="utf-8")
    print("\n" + text.split("\n| # |")[0])


if __name__ == "__main__":
    asyncio.run(main())
