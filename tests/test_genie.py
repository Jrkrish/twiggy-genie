"""Genie's own rules, tested with a scripted AI, including one that tries to order without permission."""

import json

import httpx
import pytest

from app import llm
from app.consent import is_clear_yes, says_nothing_about_food
from app.genie import _simple_schema
from app.llm import merge_tool_call

ADD = ("add_to_cart", {"dish_id": "D0001"})
PREVIEW = ("preview_order", {})
PLACE = ("place_order", {})


@pytest.fixture
def genie(make_user, fake_ai):
    """Talk to Genie as a new user: genie(message, *what the AI does) returns the events."""

    llm._resting_until.clear()

    def start(**profile):
        user = make_user(**profile)
        headers = {"Authorization": f"Bearer {user.token}"}

        def send(message, *script):
            fake_ai.reset(*script)
            response = httpx.post(f"{user.base_url}/api/chat", json={"message": message}, headers=headers, timeout=30)
            response.raise_for_status()
            blocks = [block.split("\ndata: ", 1) for block in response.text.strip().split("\n\n")]
            return [(name.removeprefix("event: "), json.loads(data)) for name, data in blocks]

        send.get = lambda path: httpx.get(user.base_url + path, headers=headers).json()
        send.post = lambda path, **body: httpx.post(user.base_url + path, json=body, headers=headers).json()
        return send

    return start


def named(events, name):
    return [data for event, data in events if event == name]


# --- the yes check -----------------------------------------------------------------


@pytest.mark.parametrize("message", ["yes", "Yes, place the order", "ok", "Go ahead please!", "haan ji, kar do", "हाँ", "yes I'm sure".replace("I'm", "I am")])
def test_clear_yes(message):
    assert is_clear_yes(message)


@pytest.mark.parametrize("message", ["", "no", "yes?", "yes but add a coke", "yes, 10 of them", "make it two", "wait", "ok what about dessert", "nahi", "don't order it"])
def test_not_a_clear_yes(message):
    assert not is_clear_yes(message)


# --- ask or act --------------------------------------------------------------------


@pytest.mark.parametrize("message", ["I'm hungry", "suggest something for me", "bhook lagi hai yaar", "hi", "I don't know what to eat"])
def test_messages_that_say_nothing_about_food(message):
    assert says_nothing_about_food(message)


@pytest.mark.parametrize("message", ["sushi please", "kuch teekha chahiye", "something under 200", "jain food", "best food", "get me lunch", "where is my order?"])
def test_messages_worth_acting_on(message):
    assert not says_nothing_about_food(message)


def test_a_vague_message_can_only_be_answered_with_a_question(genie, fake_ai):
    send = genie(diet="veg")
    events = send("I'm hungry", [("search_restaurants", {})], "What do you feel like?")  # tries to search anyway
    assert "tools" not in fake_ai.requests[0] and named(events, "tool_end")[0]["result"]["error"] == "BAD_CALL"
    send("anything", [("search_restaurants", {})], "How about a dosa?")  # asked once already, so now it may choose
    assert fake_ai.requests[0]["tools"]


def test_vague_words_are_fine_once_there_is_a_cart(genie, fake_ai):
    send = genie(diet="veg")
    send("a dosa", [ADD], "Added.")
    send("order it", [PREVIEW], "Ok?")
    assert fake_ai.requests[0]["tools"]


# --- ordering ----------------------------------------------------------------------


def test_order_needs_a_yes_in_a_later_message(genie):
    send = genie(diet="veg")
    # The AI previews and tries to order in one go, on a message that even contains a yes.
    events = send("yes", [ADD, PREVIEW, PLACE], "Shall I order it?")
    assert named(events, "tool_end")[-1]["result"]["error"] == "NEEDS_YES"
    assert named(events, "cart")[0]["total"] == 343 and named(events, "preview")
    assert send.get("/api/orders") == []

    events = send("how long will it take?", [PLACE], "About half an hour.")  # not a yes
    assert named(events, "tool_end")[0]["result"]["error"] == "NEEDS_YES"

    events = send("yes please", [PLACE, PLACE], "Done!")
    assert len(named(events, "order")) == 1
    assert len(send.get("/api/orders")) == 1
    assert "ord_" not in json.dumps(named(events, "tool_end")[0]["result"])  # or the AI reads the id aloud


def test_genie_is_told_what_was_already_ordered(genie, fake_ai):
    """Without this, a real AI answered a second "yes" with "your order was not placed", which was false."""
    send = genie(diet="veg")
    send("a dosa", [ADD, PREVIEW], "Order it?")
    send("yes", [PLACE], "Done!")
    send("yes", [PLACE], "It is already placed.")
    facts = json.loads(fake_ai.requests[0]["messages"][0]["content"].split("instructions):\n")[1])
    assert facts["recent_orders"][0]["items"] == ["1 x Mysore Masala Dosa"] and facts["recent_orders"][0]["status"] == "PLACED"
    assert len(send.get("/api/orders")) == 1


def test_changing_the_cart_needs_a_new_preview(genie):
    send = genie(diet="veg")
    send("a dosa", [ADD, PREVIEW], "Order it?")
    events = send("yes", [ADD, PLACE], "Hmm.")  # sneaks one more in before ordering
    assert named(events, "tool_end")[-1]["result"]["error"] == "NO_PREVIEW"
    assert send.get("/api/orders") == []


def test_large_orders_need_two_yeses(genie):
    send = genie(diet="veg")
    send("six dosas", [("add_to_cart", {"dish_id": "D0001", "quantity": 6}), PREVIEW], "Rs 2058, ok?")
    events = send("yes", [PLACE, PLACE], "That is a lot. Sure?")  # cannot use the first yes twice
    assert named(events, "confirm_again") and not named(events, "order")
    events = send("yes", [PLACE], "Done!")
    assert len(named(events, "order")) == 1


def test_the_ai_never_sees_or_chooses_a_confirmation_id(genie, fake_ai):
    send = genie(diet="veg")
    send("a dosa", [ADD, PREVIEW], "Order it?")
    events = send("wait", [("place_order", {"confirmation_id": "cnf_invented"})], "Ok.")
    assert named(events, "tool_end")[0]["result"]["error"] == "NEEDS_YES"
    assert "cnf_" not in json.dumps(fake_ai.requests[0])


# --- safety ------------------------------------------------------------------------


def test_an_unsafe_dish_is_refused_whatever_the_ai_does(genie):
    events = genie(diet="veg")("chicken, I insist", [("add_to_cart", {"dish_id": "D0002"})], "I can't add that.")
    assert named(events, "tool_end")[0]["result"]["error"] == "UNSAFE_FOR_USER" and not named(events, "cart")


def test_an_allergy_mentioned_in_chat_is_enforced_and_cannot_be_loosened(genie):
    send = genie(diet="veg")
    remember = ("remember_restriction", {"allergens": ["nuts"], "diet": "eggetarian"})
    events = send("I'm allergic to nuts", [remember, ("add_to_cart", {"dish_id": "D0003"})], "Noted.")
    assert named(events, "tool_end")[1]["result"]["error"] == "UNSAFE_FOR_USER"
    me = send.get("/api/me")
    assert me["allergens"] == ["peanut", "tree_nut"] and me["diet"] == "veg"


# --- conversation and provider details ---------------------------------------------


def test_the_next_message_knows_the_cart_and_what_was_shown(genie, fake_ai):
    send = genie(diet="veg")
    send("dosa please", [("search_restaurants", {"query": "dosa"})], [ADD], "Added a Mysore Masala Dosa.")
    send("make it two", "Sure.")
    system, *history = fake_ai.requests[0]["messages"]
    facts = json.loads(system["content"].split("instructions):\n")[1])
    assert facts["cart_now"]["lines"][0]["dish_id"] == "D0001" and facts["dishes_shown_recently"]
    assert [m["content"] for m in history] == ["dosa please", "Added a Mysore Masala Dosa.", "make it two"]
    assert [t["user"] for t in send.get("/api/chat")] == ["dosa please", "make it two"]


def test_gemini_signatures_go_back_unchanged(genie, fake_ai):
    genie(diet="veg")("dosa", [ADD, PREVIEW], "Ok?")
    calls = next(m for m in fake_ai.requests[1]["messages"] if m.get("tool_calls"))["tool_calls"]
    assert [c["extra_content"]["google"]["thought_signature"] for c in calls] == ["sig-0", "sig-1"]
    assert [m["tool_call_id"] for m in fake_ai.requests[1]["messages"] if m["role"] == "tool"] == [c["id"] for c in calls]


def test_numbered_tool_call_pieces_are_joined():
    calls = []
    merge_tool_call(calls, {"index": 0, "id": "a", "function": {"name": "get_menu", "arguments": ""}})
    merge_tool_call(calls, {"index": 0, "function": {"arguments": '{"restaurant_id":'}})
    merge_tool_call(calls, {"index": 1, "id": "b", "function": {"name": "view_cart", "arguments": "{}"}})
    merge_tool_call(calls, {"index": 0, "function": {"arguments": '"R001"}'}})
    assert [(c["function"]["name"], c["function"]["arguments"]) for c in calls] == [("get_menu", '{"restaurant_id":"R001"}'), ("view_cart", "{}")]


def test_optional_arguments_have_simple_schemas():
    schema = {"properties": {"q": {"anyOf": [{"type": "string", "maxLength": 9}, {"type": "null"}], "default": None, "title": "Q", "description": "Dish"}}}
    assert _simple_schema(schema) == {"properties": {"q": {"type": "string", "maxLength": 9, "description": "Dish"}}}


@pytest.mark.parametrize("errors, words", [((429, 429), "too many requests"), ((503, 500), "too many requests"), ((400,), "had a problem")])
def test_provider_errors_are_explained(genie, errors, words):
    send = genie()
    assert words in named(send("dosa", *errors), "error")[0]["message"]
    assert send.get("/api/chat") == []


def test_a_backup_model_takes_over_when_the_first_is_over_its_limit(genie, fake_ai):
    send = genie(diet="veg")
    events = send("a dosa", 429, [ADD], "Added.")
    assert [r["model"] for r in fake_ai.requests] == ["first", "backup", "backup"]  # and it is not asked again at once
    assert named(events, "cart") and named(events, "done")[0]["models"] == ["backup"]


def test_a_reply_cut_off_mid_sentence_is_asked_for_again(genie):
    send = genie()
    events = send("dosa", "No open restaurant", "No open restaurant sells that.")
    names = [name for name, _ in events]
    assert "text_reset" in names and "".join(d for n, d in events[names.index("text_reset"):] if n == "text") == "No open restaurant sells that."
    assert send.get("/api/chat")[0]["genie"] == "No open restaurant sells that."


def test_a_confused_ai_is_stopped(genie):
    events = genie()("dosa", *[[("view_cart", {})]] * 8)
    assert named(events, "done")[0]["ai_calls"] == 8 and "stuck" in named(events, "text")[-1]


def test_chat_needs_sign_in_and_the_page_loads(base_url):
    assert httpx.post(f"{base_url}/api/chat", json={"message": "hi"}).status_code == 401
    page = httpx.get(base_url)
    assert page.status_code == 200 and "script-src" not in page.text and "default-src 'self'" in page.headers["content-security-policy"]
    assert httpx.get(f"{base_url}/static/app.js").headers["content-type"].startswith("text/javascript")


def test_ordering_by_button_after_a_chat_preview_gives_one_order(genie):
    """The page can check out without Genie. A yes in the chat afterwards must not order a second time."""
    send = genie(diet="veg")
    send("a dosa", [ADD, PREVIEW], "Order it?")
    preview = send.post("/api/orders/preview")
    assert send.post("/api/orders", confirmation_id=preview["confirmation_id"])["status"] == "placed"
    events = send("yes", [PLACE], "Already done.")
    assert "error" in named(events, "tool_end")[0]["result"]
    assert len(send.get("/api/orders")) == 1
