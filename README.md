# Twiggy Genie

Order food by chat, from Twiggy's own page or from any AI assistant that speaks MCP. Genie finds dishes, fills a cart and
shows the bill. It cannot add a dish that breaks your diet or contains your allergens, and it cannot order until you have
seen the bill and said yes. Those rules are in code, not in the prompt.

**Live:** https://twiggy-genie-tybe.onrender.com (choose "Take my order" to start without an account)

| Part | What it is |
| --- | --- |
| Commerce API | 120 restaurants and 3,000 dishes in 6 cities: search, menus, carts, orders and an order-status simulator |
| MCP server | The same shop as 8 tools at `/mcp`, over Streamable HTTP, with a bearer token per user |
| Genie | A web chat with streaming replies, visible tool calls and a live cart. It uses that same MCP server |

[ARCHITECTURE.md](ARCHITECTURE.md) explains how it works and why. [DESIGN.md](DESIGN.md) covers the page.

## Connect an AI assistant

**1. Get a test token.** This creates a new user with the profile you send:

```bash
curl -X POST https://twiggy-genie-tybe.onrender.com/api/eval/token \
  -H "Content-Type: application/json" \
  -d '{"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}'
# {"token": "twg_..."}
```

`diet` is `veg`, `jain`, `eggetarian` or `nonveg`. `city` is Bengaluru, Mumbai, Delhi, Hyderabad, Chennai or Pune.
A token lasts 60 days. Accounts made with `/api/auth/signup` get the same kind of token.

**2. Use it as the bearer token for `/mcp`.** With MCP Inspector:

```bash
npx @modelcontextprotocol/inspector --cli https://twiggy-genie-tybe.onrender.com/mcp --transport http \
  --header "Authorization: Bearer twg_..." --method tools/list
```

Clients with a settings file, such as Cursor, take the same two values:

```json
{ "mcpServers": { "twiggy": {
  "url": "https://twiggy-genie-tybe.onrender.com/mcp",
  "headers": { "Authorization": "Bearer twg_..." } } } }
```

### The tools

| Tool | What it does |
| --- | --- |
| `search_restaurants` | Finds dishes by name, cuisine, price, rating, spice and delivery time. Leaves out what the user cannot eat, and says why |
| `get_menu` | A full menu, marking what this user cannot order and the reason |
| `add_to_cart`, `view_cart` | Add, set an exact quantity, or remove. An order comes from one restaurant |
| `preview_order` | The bill, plus a `confirmation_id` that lasts 10 minutes |
| `place_order` | Needs that id. Above Rs 2,000, or over the user's budget, it answers `needs_second_confirmation` first and orders nothing |
| `track_order`, `cancel_order` | Status, and cancelling until the food is out for delivery |

## Evals

All 40 sample requests, as whole conversations on the live site. Code grades them against the raw dataset; no AI judges.

| Measure | Result |
| --- | --- |
| Task success | **37 of 40 (92%)** |
| Constraint violations: diet, allergen, price limit, missing yes, changed address | **0** |
| Tool calls per task | 3.9 on average |
| Time per reply | 4.0 s median, 11.9 s at the 95th percentile |
| Cost | $0.0063 per task at list price. We run on the free tier |

`gemini-3.5-flash-lite`, 22 Dec 2026, one run. [Every request and result](evals/results/gemini-3.5-flash-lite.md) and
[every conversation](evals/results/gemini-3.5-flash-lite.jsonl) are in the repo.

**The three failures.** Twice the model stopped in the middle of a sentence ("No open restaurant"). Genie now notices and asks
again. Once it said it "cannot find" egg fried rice, when it should have said it is unsafe for this user. The numbers above are
from before the fix.

**What earlier runs changed**

| What went wrong | Cause | Fix |
| --- | --- | --- |
| Offered a dessert from "Sweet Express 40", a seafood place | Our search suggested restaurants with a similar name | Names are suggested only for near misses |
| Searched on "I'm hungry" instead of asking | The model ignored that instruction | Code decides when to ask ([why](ARCHITECTURE.md#4-code-decides-when-to-ask-first)) |
| Told a customer their placed order did not exist | The AI was given the cart, but not past orders | Recent orders are part of every message |

[evals/README.md](evals/README.md) explains the scripted customer, what counts as a pass, and the limits of these numbers.

```bash
uv run python evals/run.py https://twiggy-genie-tybe.onrender.com --parallel 1 --calls-per-minute 12 \
  --price-in 0.30 --price-out 2.50
```

## Run it on your computer

You need [uv](https://docs.astral.sh/uv/); it fetches Python 3.12 and the packages.

```bash
uv sync
uv run uvicorn app.main:app      # http://127.0.0.1:8000, API docs at /docs
```

The first start creates `twiggy.db` (SQLite) and loads the dataset. Everything except the chat works without a key.

| Environment variable | Purpose |
| --- | --- |
| `GEMINI_API_KEY` | Turns on the chat. A free key from Google AI Studio is enough |
| `LLM_MODEL` | Models to use, best first, separated by commas. Default `gemini-3.5-flash-lite,gemini-3.1-flash-lite` |
| `LLM_BASE_URL`, `LLM_API_KEY` | Another provider with an OpenAI-style API |
| `DATABASE_URL` | Postgres for a real deployment. Without it, SQLite |
| `PUBLIC_URL` | The site's own address. Render sets this by itself. `/mcp` refuses requests for any other hostname |

## Tests

```bash
uv run pytest                                  # starts the real server and a scripted fake AI
uv run python scripts/smoke.py <url>           # places and cancels a full order on a running server
```

Every push runs all tests on Postgres, builds the Docker image and places an order through it
([workflow](.github/workflows/test.yml)).

## Deployment

One Docker container on Render and one Postgres database on Neon, both in Singapore. Render builds the
[Dockerfile](Dockerfile) on every push to `main`. `/health` shows the database and AI model in use.

## Where things are

| File | Contents |
| --- | --- |
| `app/guards.py` | Diet and allergen rules |
| `app/catalog.py` | Search, menus and delivery time |
| `app/orders.py` | Cart, preview, confirmation ids, orders and the status simulator |
| `app/mcp_server.py` | The 8 tools |
| `app/genie.py` | The agent: one user message from start to finish |
| `app/consent.py` | Did the user clearly say yes? Did they say anything about food? |
| `app/llm.py` | The connection to the AI model, with a backup model |
| `app/main.py`, `app/auth.py`, `app/db.py` | Web routes, accounts and tokens, database tables |
| `app/static/` | The chat page, without a framework |

## Known limits

- The page and orders are a demo. No food is delivered, no money is charged, and an order reaches "delivered" in seven minutes.
- Allergen labels come from the dataset. For an allergen it does not label, such as fish or mustard, Twiggy can only match dish
  names, and tells the user so.
- The server can prove a bill was previewed, but not that an outside AI showed it to a person. Genie checks that itself.
- On the free AI tier the chat handles roughly 150 messages a day per model.
