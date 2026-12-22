"""A stand-in for the AI provider that says exactly what a test tells it to, in Gemini's streaming format."""

import json

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

app = FastAPI()
script: list = []  # what to answer next: text, a list of (tool, arguments), or an HTTP error number
requests: list[dict] = []  # what Genie sent


def reset(*steps) -> None:
    script[:] = steps
    requests.clear()


@app.post("/chat/completions")
async def completions(request: Request):
    requests.append(await request.json())
    step = script.pop(0)
    if isinstance(step, int):
        return JSONResponse({"error": "scripted"}, status_code=step)
    if isinstance(step, str):
        half = len(step) // 2
        deltas = [{"content": step[:half]}, {"content": step[half:]}]
    else:
        # Like Gemini: no "index", and a signature that must come back unchanged.
        deltas = [
            {"tool_calls": [{
                "id": f"call-{len(requests)}-{n}", "type": "function", "extra_content": {"google": {"thought_signature": f"sig-{n}"}},
                "function": {"name": name, "arguments": json.dumps(arguments)},
            }]}
            for n, (name, arguments) in enumerate(step)
        ]

    def stream():
        for delta in deltas:
            yield f"data: {json.dumps({'choices': [{'index': 0, 'delta': delta}]})}\n\n"
        yield f"data: {json.dumps({'choices': [], 'usage': {'prompt_tokens': 10, 'completion_tokens': 5}})}\n\ndata: [DONE]\n\n"

    return StreamingResponse(stream(), media_type="text/event-stream")
