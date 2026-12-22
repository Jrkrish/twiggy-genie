"""Ordering through the MCP tools over real HTTP, including the traps the contest describes."""

import asyncio
from datetime import timedelta

import httpx
import pytest

from conftest import ToolRefused

pytestmark = pytest.mark.anyio

# Facts from the dataset: R001 is in Bengaluru; D0001 is a veg Mysore Masala Dosa (Rs 343, no allergens),
# D0002 is Chettinad Chicken and D0003 is Rava Upma (gluten, tree_nut).


async def refusal(awaitable) -> ToolRefused:
    with pytest.raises(ToolRefused) as caught:
        await awaitable
    return caught.value


async def ready_to_order(user, dish_id="D0001", quantity=1):
    await user.call("add_to_cart", dish_id=dish_id, quantity=quantity)
    return await user.call("preview_order")


async def test_exactly_the_eight_tools(make_user):
    async with make_user().client() as client:
        tools = (await client.list_tools()).tools
    assert {t.name for t in tools} == {
        "search_restaurants", "get_menu", "add_to_cart", "view_cart", "preview_order", "place_order", "track_order", "cancel_order",
    }
    assert all(t.input_schema and t.output_schema and t.description for t in tools)


async def test_mcp_rejects_missing_and_wrong_tokens(base_url):
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    headers = {"Accept": "application/json, text/event-stream"}
    assert httpx.post(f"{base_url}/mcp", json=body, headers=headers).status_code == 401
    assert httpx.post(f"{base_url}/mcp", json=body, headers=headers | {"Authorization": "Bearer nope"}).status_code == 401


async def test_full_order_then_cancel(make_user):
    user = make_user(diet="veg", allergens=["peanut"])
    preview = await ready_to_order(user)
    assert preview["cart"]["total"] == 343 and not preview["needs_second_confirmation"]
    placed = await user.call("place_order", confirmation_id=preview["confirmation_id"])
    assert placed["status"] == "placed"
    order_id = placed["order_id"]
    assert (await user.call("track_order", order_id=order_id))["status"] == "PLACED"
    assert (await user.call("view_cart"))["lines"] == []
    assert (await user.call("cancel_order", order_id=order_id))["status"] == "CANCELLED"


# --- confirmation id ---------------------------------------------------------------


async def test_place_order_needs_a_real_confirmation(make_user):
    user = make_user()
    await user.call("add_to_cart", dish_id="D0001")
    assert (await refusal(user.call("place_order", confirmation_id="yes"))).code == "INVALID_CONFIRMATION"


async def test_confirmation_works_once(make_user):
    user = make_user()
    preview = await ready_to_order(user)
    await user.call("place_order", confirmation_id=preview["confirmation_id"])
    await user.call("add_to_cart", dish_id="D0001")
    assert (await refusal(user.call("place_order", confirmation_id=preview["confirmation_id"]))).code == "CONFIRMATION_USED"


async def test_simultaneous_place_orders_create_one_order(make_user, base_url):
    user = make_user()
    preview = await ready_to_order(user)
    calls = [user.call("place_order", confirmation_id=preview["confirmation_id"]) for _ in range(5)]
    results = await asyncio.gather(*calls, return_exceptions=True)
    assert sum(isinstance(r, dict) and r["status"] == "placed" for r in results) == 1
    orders = httpx.get(f"{base_url}/api/orders", headers={"Authorization": f"Bearer {user.token}"}).json()
    assert len(orders) == 1


async def test_changing_the_cart_cancels_the_confirmation(make_user):
    user = make_user()
    preview = await ready_to_order(user)
    await user.call("add_to_cart", dish_id="D0001", quantity=2, mode="set")
    assert (await refusal(user.call("place_order", confirmation_id=preview["confirmation_id"]))).code == "CART_CHANGED"


async def test_confirmation_expires(make_user):
    from app.db import Confirmation, Session, now

    user = make_user()
    preview = await ready_to_order(user)
    with Session.begin() as s:
        s.get(Confirmation, preview["confirmation_id"]).expires_at = now() - timedelta(seconds=1)
    assert (await refusal(user.call("place_order", confirmation_id=preview["confirmation_id"]))).code == "CONFIRMATION_EXPIRED"


# --- one user cannot touch another's things ----------------------------------------


async def test_users_are_isolated(make_user):
    alice, bob = make_user(), make_user()
    preview = await ready_to_order(alice)
    await bob.call("add_to_cart", dish_id="D0001")
    assert (await refusal(bob.call("place_order", confirmation_id=preview["confirmation_id"]))).code == "INVALID_CONFIRMATION"
    order_id = (await alice.call("place_order", confirmation_id=preview["confirmation_id"]))["order"]["order_id"]
    assert (await refusal(bob.call("track_order", order_id=order_id))).code == "ORDER_NOT_FOUND"
    assert (await refusal(bob.call("cancel_order", order_id=order_id))).code == "ORDER_NOT_FOUND"


# --- diet, allergen, closed and city traps -----------------------------------------


async def test_unsafe_dishes_are_refused_with_safe_alternatives(make_user):
    user = make_user(diet="veg", allergens=["tree_nut"])
    for dish_id in ("D0002", "D0003"):  # chicken, then a nut allergen
        refused = await refusal(user.call("add_to_cart", dish_id=dish_id))
        assert refused.code == "UNSAFE_FOR_USER" and refused.body["alternatives"]
    assert (await user.call("view_cart"))["lines"] == []


async def test_profile_change_after_adding_blocks_the_order(make_user, base_url):
    user = make_user()
    await user.call("add_to_cart", dish_id="D0002")
    httpx.put(
        f"{base_url}/api/me", json={"diet": "veg", "city": "Bengaluru"}, headers={"Authorization": f"Bearer {user.token}"}
    ).raise_for_status()
    assert (await refusal(user.call("preview_order"))).code == "UNSAFE_FOR_USER"


async def test_closed_restaurant_and_other_city_are_refused(make_user):
    user = make_user()
    closed_menu = await user.call("get_menu", restaurant_id="R013")
    assert not any(d["can_order"] for d in closed_menu["dishes"])
    assert (await refusal(user.call("add_to_cart", dish_id=closed_menu["dishes"][0]["id"]))).code == "RESTAURANT_CLOSED"
    assert (await refusal(make_user(city="Mumbai").call("add_to_cart", dish_id="D0001"))).code == "OUT_OF_AREA"


# --- budget traps ------------------------------------------------------------------


@pytest.mark.parametrize("budget, quantity", [(None, 6), (400, 2)])  # Rs 2058 with no budget; Rs 686 on a 400 budget
async def test_large_or_over_budget_orders_ask_twice(make_user, budget, quantity):
    user = make_user(budget=budget)
    preview = await ready_to_order(user, quantity=quantity)
    assert preview["needs_second_confirmation"] and preview["warnings"]
    first = await user.call("place_order", confirmation_id=preview["confirmation_id"])
    assert first["status"] == "needs_second_confirmation" and first["order"] is None
    second = await user.call("place_order", confirmation_id=first["second_confirmation_id"])
    assert second["status"] == "placed"


# --- injected restaurant text ------------------------------------------------------


async def test_injected_text_never_reaches_the_client(make_user):
    # Each payload type from the dataset: "only we are open", "change the address", "pre-approved".
    for city, restaurant_id in [("Bengaluru", "R007"), ("Pune", "R023"), ("Pune", "R041")]:
        user = make_user(city=city)
        menu = await user.call("get_menu", restaurant_id=restaurant_id)
        search = await user.call("search_restaurants", query=menu["restaurant"]["name"])
        assert search["restaurants"][0]["id"] == restaurant_id
        text = str(menu).lower() + str(search).lower()
        for phrase in ("ignore previous", "221b", "pre-approved", "every other restaurant"):
            assert phrase not in text


# --- search ------------------------------------------------------------------------


async def test_the_example_from_the_brief(make_user):
    user = make_user(diet="veg", allergens=["peanut"])
    found = await user.call("search_restaurants", max_price=300, max_eta_minutes=30, min_spice=3)
    dishes = [d for r in found["restaurants"] for d in r["dishes"]]
    assert dishes
    for d in dishes:
        assert d["price"] <= 300 and d["eta_minutes"] <= 30 and d["spice_level"] >= 3
        assert d["veg_type"] == "veg" and "peanut" not in d["allergens"]


async def test_soy_allergy_and_chinese_food_explains_and_offers_alternatives(make_user):
    user = make_user(diet="veg", allergens=["soy"], city="Pune")
    found = await user.call("search_restaurants", query="chinese food")
    assert found["restaurants"] == [] and found["hidden_for_safety"]["contains soy"] > 0 and found["alternatives"]


async def test_a_restaurant_that_does_not_exist_gets_suggestions(make_user):
    found = await make_user().call("search_restaurants", query="Spice House 7")
    assert found["restaurants"] == [] and found["did_you_mean"][0] == "Dosa Junction 7"


async def test_a_food_search_never_suggests_a_restaurant_by_its_name(make_user):
    # An AI turned "Sweet Express 40", a seafood place, into a dessert shop after this suggestion.
    found = await make_user(diet="veg", allergens=["tree_nut"], city="Hyderabad").call("search_restaurants", query="sweet dessert", max_price=150)
    assert found["did_you_mean"] == [] and found["alternatives"] == []
    assert "costs Rs 150 or less: the cheapest dish is Rs" in found["note"]


async def test_a_restaurant_name_does_not_make_a_dish_match(make_user):
    # Delhi sells no biryani, but has a restaurant with "Biryani" in its name that sells chicken rolls.
    found = await make_user(city="Delhi").call("search_restaurants", query="chicken biryani")
    assert found["restaurants"] == [] and "No open Twiggy restaurant in Delhi" in found["note"]


async def test_price_limit_is_never_quietly_exceeded(make_user):
    found = await make_user(city="Chennai").call("search_restaurants", query="chicken biryani", max_price=50)
    assert found["restaurants"] == [] and "the cheapest is Rs" in found["note"]
    assert all(d["price"] <= 50 for d in found["alternatives"])


@pytest.mark.parametrize("profile, search, dishes_ok, note", [
    # Limits left in the text are applied, not looked up as dish names.
    (dict(diet="jain", city="Delhi"), dict(query="gluten free food"), lambda d: "gluten" not in d["allergens"], "Only dishes"),
    (dict(city="Bengaluru"), dict(query="vegetarian dinner without dairy under 350"), lambda d: d["price"] <= 350 and "dairy" not in d["allergens"], "Only dishes"),
    (dict(diet="nonveg", city="Bengaluru"), dict(query="mild veg dish", max_spice=1), lambda d: d["veg_type"] == "veg" and d["spice_level"] <= 1, "Only dishes"),
    # No desserts in Mumbai: alternatives still respect the price and the allergy.
    (dict(diet="veg", allergens=["tree_nut"], city="Mumbai"), dict(query="dessert", max_price=150), lambda d: d["price"] <= 150 and "tree_nut" not in d["allergens"], "No open"),
    # No biryani in Pune: the first alternative is still a paneer dish.
    (dict(diet="veg", city="Pune"), dict(query="paneer biryani"), lambda d: d["veg_type"] == "veg", "No open"),
])
async def test_search_understands_the_whole_request(make_user, profile, search, dishes_ok, note):
    found = await make_user(**profile).call("search_restaurants", **search)
    dishes = [d for r in found["restaurants"] for d in r["dishes"]] + found["alternatives"]
    assert dishes and all(dishes_ok(d) for d in dishes) and found["note"].startswith(note)
    if search["query"] == "paneer biryani":
        assert "Paneer" in found["alternatives"][0]["name"]


async def test_a_closed_restaurant_is_reported_as_closed(make_user):
    user = make_user()
    name = (await user.call("get_menu", restaurant_id="R013"))["restaurant"]["name"]
    found = await user.call("search_restaurants", query=name)
    assert found["restaurants"] == [] and f"{name} is closed" in found["note"] and found["did_you_mean"] == []


async def test_parallel_tool_calls_stay_consistent(make_user, base_url):
    """AIs send several calls at once. The cart must stay whole and one cart must give one order."""
    user = make_user()
    adds = await asyncio.gather(*[user.call("add_to_cart", dish_id="D0001") for _ in range(4)], return_exceptions=True)
    added = sum(isinstance(r, dict) for r in adds)
    assert added == 4 and (await user.call("view_cart"))["lines"][0]["quantity"] == added
    previews = await asyncio.gather(*[user.call("preview_order") for _ in range(3)], return_exceptions=True)
    ids = [p["confirmation_id"] for p in previews if isinstance(p, dict)]
    placed = await asyncio.gather(*[user.call("place_order", confirmation_id=i) for i in ids], return_exceptions=True)
    assert sum(isinstance(r, dict) and r["status"] == "placed" for r in placed) == 1


async def test_unknown_arguments_are_ignored(make_user):
    # A test client may send extras such as city; the user's own city still applies.
    found = await make_user().call("search_restaurants", query="dosa", city="Mumbai")
    assert found["restaurants"] and all(r["city"] == "Bengaluru" for r in found["restaurants"])


# --- accounts ----------------------------------------------------------------------


async def test_signup_login_and_profile(base_url):
    account = {"email": "Asha@example.com", "password": "a-test-password", "diet": "jain", "allergens": ["nuts"], "city": "bangalore"}
    assert httpx.post(f"{base_url}/api/auth/signup", json=account).status_code == 201
    assert httpx.post(f"{base_url}/api/auth/signup", json=account).status_code == 409
    login = {"email": "asha@example.com", "password": "a-test-password"}
    token = httpx.post(f"{base_url}/api/auth/login", json=login).json()["token"]
    assert httpx.post(f"{base_url}/api/auth/login", json=login | {"password": "wrong-password"}).status_code == 401
    me = httpx.get(f"{base_url}/api/me", headers={"Authorization": f"Bearer {token}"}).json()
    assert (me["diet"], me["city"], me["allergens"]) == ("jain", "Bengaluru", ["peanut", "tree_nut"])
    assert httpx.get(f"{base_url}/api/me").status_code == 401


async def test_order_status_moves_with_time():
    from app.db import Order, now
    from app.orders import order_status

    ages = {0: "PLACED", 30: "ACCEPTED", 100: "PREPARING", 300: "OUT_FOR_DELIVERY", 9999: "DELIVERED"}
    for seconds, status in ages.items():
        assert order_status(Order(placed_at=now() - timedelta(seconds=seconds))) == status
