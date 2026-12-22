"""The web service: REST API plus the MCP server, in one process.

Run it with: uv run uvicorn app.main:app
"""

import asyncio
import json
import logging
import traceback
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session as DbSession

from . import auth, catalog, llm, orders
from .catalog import Refused
from .config import LLM_MODELS, PUBLIC_URL
from .db import Chat, Session, User, engine, init_db
from .genie import Turn
from .guards import unverifiable_allergens
from .mcp_server import build_mcp_app, mcp
from .schemas import CartOut, MenuResult, OrderOut, PlaceOrderResult, PreviewOut, SearchResult

logging.getLogger("httpx2").setLevel(logging.WARNING)  # otherwise every step Genie takes logs a line
logging.getLogger("httpx").setLevel(logging.WARNING)

mcp_app = build_mcp_app()


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    # A mounted app's own startup never runs, so the MCP session manager is started here.
    async with mcp.session_manager.run():
        yield


app = FastAPI(title="Twiggy Commerce API", lifespan=lifespan)


@app.exception_handler(Refused)
def refused(request: Request, exc: Refused):
    status = 404 if exc.code.endswith("NOT_FOUND") else 409
    return JSONResponse(
        {"error": exc.code, "message": exc.message, "alternatives": [a.model_dump() for a in exc.alternatives]}, status_code=status
    )


@app.exception_handler(auth.ProfileError)
def bad_profile(request: Request, exc: auth.ProfileError):
    return JSONResponse({"error": "BAD_PROFILE", "message": str(exc)}, status_code=422)


# --- who is calling ----------------------------------------------------------------


# scope="function" commits before the response is sent, so a client can never see success for an
# order that then fails to save, and its next request always sees this one's changes.
def db_session():
    with Session.begin() as s:
        yield s


Db = Annotated[DbSession, Depends(db_session, scope="function")]
Bearer = Annotated[HTTPAuthorizationCredentials | None, Depends(HTTPBearer(auto_error=False))]


def current_user(s: Db, credentials: Bearer) -> User:
    user = auth.user_for_token(s, credentials.credentials) if credentials else None
    if user is None:
        raise HTTPException(401, "Sign in first", headers={"WWW-Authenticate": "Bearer"})
    return user


Me = Annotated[User, Depends(current_user)]


# --- accounts ----------------------------------------------------------------------


class ProfileIn(BaseModel):
    diet: str
    allergens: list[str] = []
    city: str
    budget: int | None = Field(default=None, ge=1)
    address: str | None = Field(default=None, max_length=300)
    lat: float | None = Field(default=None, ge=-90, le=90)
    lng: float | None = Field(default=None, ge=-180, le=180)


class SignupIn(ProfileIn):
    email: str = Field(max_length=200, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    password: str = Field(min_length=8, max_length=200)
    name: str = Field(default="Guest", max_length=100)


class LoginIn(BaseModel):
    email: str = Field(max_length=200)
    password: str = Field(max_length=200)


class ProfileOut(BaseModel):
    name: str
    email: str | None
    diet: str
    allergens: list[str]
    allergens_we_cannot_verify: list[str]
    city: str
    address: str
    budget: int | None


class TokenOut(BaseModel):
    token: str


def profile_out(user: User) -> ProfileOut:
    return ProfileOut(
        name=user.name, email=user.email, diet=user.diet, allergens=user.allergens,
        allergens_we_cannot_verify=unverifiable_allergens(user.allergens), city=user.city, address=user.address, budget=user.budget,
    )


@app.post("/api/auth/signup", status_code=201)
def signup(body: SignupIn, s: Db) -> TokenOut:
    user = User(email=body.email.strip().lower(), name=body.name, password_hash=auth.hash_password(body.password))
    auth.set_profile(user, **body.model_dump(exclude={"email", "password", "name"}))
    s.add(user)
    try:
        s.flush()
    except IntegrityError:
        raise HTTPException(409, "That email already has an account")
    return TokenOut(token=auth.issue_token(s, user))


@app.post("/api/auth/login")
def login(body: LoginIn, s: Db) -> TokenOut:
    user = auth.find_by_email(s, body.email)
    if user is None or not user.password_hash or not auth.verify_password(body.password, user.password_hash):
        raise HTTPException(401, "Wrong email or password")
    return TokenOut(token=auth.issue_token(s, user))


@app.get("/api/me")
def read_profile(user: Me) -> ProfileOut:
    return profile_out(user)


@app.put("/api/me")
def update_profile(body: ProfileIn, user: Me) -> ProfileOut:
    return profile_out(auth.set_profile(user, **body.model_dump()))


class EvalProfileIn(BaseModel):
    """The contest's test profile. Extra fields are ignored."""

    diet: str = "nonveg"
    allergens: list[str] | None = None
    city: str = "Bengaluru"
    budget: float | None = None


@app.post("/api/eval/token")
def eval_token(body: EvalProfileIn, s: Db) -> TokenOut:
    """Contest contract: create a fresh user with this profile and return a token for /mcp."""
    budget = int(body.budget) if body.budget and body.budget >= 1 else None  # 0 means "no budget"
    user = auth.set_profile(User(name="Eval user"), diet=body.diet, allergens=body.allergens or [], city=body.city, budget=budget)
    s.add(user)
    s.flush()
    return TokenOut(token=auth.issue_token(s, user))


# --- commerce ----------------------------------------------------------------------


class SearchParams(BaseModel):
    query: str | None = Field(default=None, max_length=200)
    cuisine: str | None = None
    veg_only: bool = False
    max_price: int | None = Field(default=None, ge=1)
    min_rating: float | None = Field(default=None, ge=0, le=5)
    max_eta_minutes: int | None = Field(default=None, ge=1)
    min_spice: int | None = Field(default=None, ge=0, le=5)
    max_spice: int | None = Field(default=None, ge=0, le=5)
    include_closed: bool = False
    sort_by: Literal["rating", "price", "eta"] = "rating"
    limit: int = Field(default=10, ge=1, le=20)


class CartItemIn(BaseModel):
    dish_id: str
    quantity: int = Field(default=1, ge=0)
    mode: Literal["add", "set"] = "add"
    start_new_cart: bool = False


class PlaceIn(BaseModel):
    confirmation_id: str


@app.get("/api/restaurants")
def api_search(params: Annotated[SearchParams, Query()], user: Me, s: Db) -> SearchResult:
    return catalog.search_restaurants(s, user, **params.model_dump())


@app.get("/api/restaurants/{restaurant_id}/menu")
def api_menu(restaurant_id: str, user: Me, s: Db) -> MenuResult:
    return catalog.get_menu(s, user, restaurant_id)


@app.get("/api/cart")
def api_cart(user: Me, s: Db) -> CartOut:
    return orders.view_cart(s, user)


@app.post("/api/cart/items")
def api_add(body: CartItemIn, user: Me, s: Db) -> CartOut:
    return orders.add_to_cart(s, user, **body.model_dump())


@app.post("/api/orders/preview")
def api_preview(user: Me, s: Db) -> PreviewOut:
    return orders.preview_order(s, user)


@app.post("/api/orders")
def api_place(body: PlaceIn, user: Me, s: Db) -> PlaceOrderResult:
    return orders.place_order(s, user, body.confirmation_id)


@app.get("/api/orders")
def api_orders(user: Me, s: Db) -> list[OrderOut]:
    return orders.list_orders(s, user)


@app.get("/api/orders/{order_id}")
def api_track(order_id: str, user: Me, s: Db) -> OrderOut:
    return orders.track_order(s, user, order_id)


@app.post("/api/orders/{order_id}/cancel")
def api_cancel(order_id: str, user: Me, s: Db) -> OrderOut:
    return orders.cancel_order(s, user, order_id)


# --- Genie chat --------------------------------------------------------------------


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=1000)


class ChatTurnOut(BaseModel):
    user: str
    genie: str


_answering: set[str] = set()  # users with a turn in progress. Enough because we run one process.
_running: set[asyncio.Task] = set()  # asyncio forgets tasks nobody holds on to


@app.post("/api/chat")
async def api_chat(body: ChatIn, user: Me, credentials: Bearer) -> StreamingResponse:
    """Send one message to Genie. The answer is a stream of events: text, tool_start, tool_end, cart, preview, order..."""
    if not body.message.strip():
        raise HTTPException(422, "Type a message first")
    if user.id in _answering:
        raise HTTPException(409, "Genie is still answering your last message")
    _answering.add(user.id)
    events: asyncio.Queue[tuple[str, Any] | None] = asyncio.Queue()

    async def emit(name: str, data: Any) -> None:
        events.put_nowait((name, data))

    async def work() -> None:
        turn = Turn(user.id, credentials.credentials, body.message.strip(), emit)
        try:
            await turn.run()
        except Exception:
            traceback.print_exc()
            await emit("error", {"message": "Something went wrong. Please try again."})
        finally:
            _answering.discard(user.id)
            await emit("done", turn.usage)
            events.put_nowait(None)

    # A separate task, so closing the browser mid-answer cannot leave a turn half finished.
    task = asyncio.create_task(work())
    _running.add(task)
    task.add_done_callback(_running.discard)

    async def stream():
        while (event := await events.get()) is not None:
            yield f"event: {event[0]}\ndata: {json.dumps(event[1], ensure_ascii=False)}\n\n"

    return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.get("/api/chat")
def api_chat_history(user: Me, s: Db) -> list[ChatTurnOut]:
    chat = s.get(Chat, user.id)
    return [ChatTurnOut(user=t["user"], genie=t["genie"]) for t in chat.turns] if chat else []


@app.delete("/api/chat", status_code=204)
def api_chat_reset(user: Me, s: Db) -> None:
    if user.id in _answering:
        raise HTTPException(409, "Genie is still answering your last message")
    if chat := s.get(Chat, user.id):
        s.delete(chat)


# --- pages -------------------------------------------------------------------------

STATIC = Path(__file__).parent / "static"
app.mount("/static", StaticFiles(directory=STATIC))


@app.get("/", include_in_schema=False)
def page() -> FileResponse:
    # Only our own scripts may run, so text from an AI or a menu can never become code.
    return FileResponse(STATIC / "index.html", headers={"Content-Security-Policy": "default-src 'self'; base-uri 'none'; frame-ancestors 'none'"})


@app.get("/health")
def health() -> dict[str, str | bool]:
    # Shows a wrong deploy at a glance: "sqlite" on a live server means DATABASE_URL is missing and data will be lost.
    return {"status": "ok", "database": engine.dialect.name, "public_url": PUBLIC_URL, "ai_connected": llm.is_connected(), "ai_model": LLM_MODELS[0]}


# Must stay last: a mount at "/" catches every path not matched above. It serves /mcp.
app.mount("/", mcp_app)
