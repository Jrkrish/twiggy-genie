"""Finding restaurants and dishes, and estimating delivery time."""

import difflib
import math
import re
from collections import Counter

from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession, selectinload

from .config import AVG_SPEED_KMPH, ROAD_FACTOR
from .db import Dish, Restaurant, User
from .guards import check_dish, normalize_allergens, unverifiable_allergens
from .schemas import DishOut, DishSuggestion, MenuResult, RestaurantMatch, RestaurantOut, SearchResult


class Refused(Exception):
    """A request we will not carry out. `message` tells the user (or their AI) why."""

    def __init__(self, code: str, message: str, alternatives: list[DishSuggestion] | None = None):
        super().__init__(message)
        self.code, self.message, self.alternatives = code, message, alternatives or []


# --- delivery time -----------------------------------------------------------------


def distance_km(user: User, r: Restaurant) -> float:
    """Straight-line distance (haversine formula)."""
    lat1, lng1, lat2, lng2 = map(math.radians, (user.lat, user.lng, r.lat, r.lng))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lng2 - lng1) / 2) ** 2
    return 2 * 6371 * math.asin(math.sqrt(h))


def eta_minutes(user: User, r: Restaurant, prep: int) -> int:
    return prep + math.ceil(distance_km(user, r) * ROAD_FACTOR / AVG_SPEED_KMPH * 60)


# --- converting rows to output -----------------------------------------------------


def restaurant_fields(user: User, r: Restaurant) -> dict:
    # `description` is left out on purpose: it is untrusted text and some rows carry
    # instructions aimed at the AI. Everything useful in it is already in cuisine and city.
    return dict(
        id=r.id, name=r.name, city=r.city, cuisine=r.cuisine, rating=r.rating, price_band=r.price_band,
        is_open=r.is_open, open_hours=r.open_hours, distance_km=round(distance_km(user, r), 1),
    )


def dish_fields(user: User, d: Dish) -> dict:
    blocked = check_dish(d, user.diet, user.allergens)
    if not d.restaurant.is_open:
        blocked.append("restaurant is closed")
    if d.restaurant.city != user.city:
        blocked.append(f"restaurant is in {d.restaurant.city}, outside the user's city")
    return dict(
        id=d.id, name=d.name, price=d.price, veg_type=d.veg_type, jain_friendly=d.jain_friendly,
        spice_level=d.spice_level, allergens=d.allergens, rating=d.rating,
        eta_minutes=eta_minutes(user, d.restaurant, d.prep_minutes),
        can_order=not blocked, blocked_reasons=blocked,
    )


# --- text matching -----------------------------------------------------------------

# Words that describe a request rather than name a dish. Diet comes from the profile, and
# spice, price and time have their own search arguments.
_FILLER = {
    "a", "an", "the", "some", "something", "any", "food", "dish", "meal", "please", "for", "from", "with", "and",
    "of", "me", "i", "want", "order", "get", "restaurant", "cuisine", "place", "lunch", "dinner", "breakfast", "snack", "top", "rated", "popular", "recommended",
    "vegetarian", "nonveg", "jain", "spicy", "mild", "light", "cheap", "good", "nice", "best", "one", "two", "people",
}
_WORD_ALIASES = {"biriyani": "biryani", "prawns": "prawn"}


def _words(text: str) -> list[str]:
    words = []
    for w in re.findall(r"[a-z0-9]+", text.lower()):
        w = w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w
        words.append(_WORD_ALIASES.get(w, w))
    return words


def _query_words(query: str) -> list[str]:
    words = [w for w in _words(query) if w not in _FILLER]
    return ["dessert"] if words == ["sweet"] else words  # "something sweet", but not "sweet corn soup"


def _split_limits(query: str) -> tuple[str, int | None, int | None, list[str]]:
    """AIs often leave limits in the text: "dessert under 150", "gluten free food", "ready in 30 minutes".

    Returns the text without them, plus the price, minutes and foods to avoid, so they are applied
    rather than looked up as dish names.
    """
    limits: dict[str, int] = {}
    avoid: list[str] = []

    def take_number(m: re.Match) -> str:
        limits["minutes" if m["unit"] else "price"] = int(m["n"])
        return " "

    def take_food(m: re.Match) -> str:
        avoid.append(m["food"])
        return " "

    text = query.lower()
    text = re.sub(
        r"\b(under|below|within|in|less than|up to|max)\s*(rs\.?|inr|₹)?\s*(?P<n>\d+)\s*(?P<unit>min(ute)?s?\b)?", take_number, text
    )
    text = re.sub(r"\b(?P<food>tree nut|[a-z]+)[\s-]free\b", take_food, text)
    text = re.sub(r"\b(without|no)\s+(any\s+)?(?P<food>tree nuts?|[a-z]+)", take_food, text)
    text = re.sub(r"\bfor \d+\b", " ", text)
    return text, limits.get("price"), limits.get("minutes"), normalize_allergens(avoid)


def _similar_names(query: str, names: list[str]) -> list[str]:
    """Restaurant names end in a unique number, so a matching number is the best clue to a misremembered name.

    Without a number the text must be very close to a name: "sweet dessert" is not a try at "Sweet Express 40".
    """
    number = re.search(r"\d+", query)
    same_number = [n for n in names if number and n.split()[-1] == number.group()]
    similar = difflib.get_close_matches(query, names, n=3, cutoff=0.5 if number else 0.75)
    return (same_number + [n for n in similar if n not in same_number])[:3]


# --- search ------------------------------------------------------------------------


def _city_restaurants(s: DbSession, city: str) -> list[Restaurant]:
    return list(s.scalars(select(Restaurant).where(Restaurant.city == city).options(selectinload(Restaurant.dishes))))


def suggest_dishes(
    s: DbSession,
    user: User,
    cuisine: str | None = None,
    *,
    words: list[str] | None = None,
    max_price: int | None = None,
    veg_only: bool = False,
    avoid: list[str] | None = None,
    limit: int = 3,
) -> list[DishSuggestion]:
    """Dishes this user can actually order, different dish names only. Never above max_price."""
    found, seen = [], set()
    dishes = [
        d
        for r in _city_restaurants(s, user.city)
        if r.is_open
        for d in r.dishes
        if (max_price is None or d.price <= max_price) and (not veg_only or d.veg_type == "veg")
    ]
    # Closest to what was asked for: shared words ("paneer"), then the same cuisine, then best rated.
    asked = set(words or [])
    dishes.sort(key=lambda d: (-len(asked & set(_words(d.name))), d.restaurant.cuisine != cuisine, -d.rating, d.price, d.id))
    for d in dishes:
        base_name = d.name.split(" (")[0]
        if base_name in seen or check_dish(d, user.diet, user.allergens + (avoid or [])):
            continue
        seen.add(base_name)
        found.append(DishSuggestion(**dish_fields(user, d), restaurant_id=d.restaurant_id, restaurant_name=d.restaurant.name))
        if len(found) == limit:
            break
    return found


def search_restaurants(
    s: DbSession,
    user: User,
    query: str | None = None,
    cuisine: str | None = None,
    veg_only: bool = False,
    max_price: int | None = None,
    min_rating: float | None = None,
    max_eta_minutes: int | None = None,
    min_spice: int | None = None,
    max_spice: int | None = None,
    include_closed: bool = False,
    sort_by: str = "rating",
    limit: int = 5,
) -> SearchResult:
    """Search the user's city. Diet and allergies are always applied; no argument turns them off."""
    text, price_in_text, minutes_in_text, avoid = _split_limits(query or "")
    max_price = max_price or price_in_text
    max_eta_minutes = max_eta_minutes or minutes_in_text
    wanted = _query_words(text)
    if wanted == ["veg"]:  # "a veg dish" is a diet, not a dish called Veg
        wanted, veg_only = [], True
    wanted_cuisine = " ".join(_words(cuisine or ""))
    hidden: Counter[str] = Counter()
    matches: list[tuple[Restaurant, list[Dish]]] = []
    matched_cuisines: Counter[str] = Counter()
    restaurants = _city_restaurants(s, user.city)
    searched = [r for r in restaurants if r.is_open or include_closed]

    # A query names either food or a restaurant. Food wins: otherwise "chicken biryani" would match a
    # chicken roll sold by a place called "Biryani Corner".
    def names_food(d: Dish) -> bool:
        return set(wanted) <= set(_words(d.name) + _words(d.restaurant.cuisine))

    query_is_food = any(names_food(d) for r in searched for d in r.dishes)
    outside: list[tuple[int, int]] = []  # (price, minutes) of safe dishes that miss a filter

    for r in searched:
        if wanted_cuisine and wanted_cuisine not in " ".join(_words(r.cuisine)):
            continue
        if not query_is_food and not set(wanted) <= set(_words(r.name)):
            continue

        good = []
        for d in r.dishes:
            if query_is_food and not names_food(d):
                continue
            matched_cuisines[r.cuisine] += 1
            unsafe = check_dish(d, user.diet, user.allergens + avoid)
            outside_filters = (
                (min_rating is not None and r.rating < min_rating)
                or (max_price is not None and d.price > max_price)
                or (min_spice is not None and d.spice_level < min_spice)
                or (max_spice is not None and d.spice_level > max_spice)
                or (veg_only and d.veg_type != "veg")
                or (max_eta_minutes is not None and eta_minutes(user, r, d.prep_minutes) > max_eta_minutes)
            )
            if outside_filters:
                if not unsafe:
                    outside.append((d.price, eta_minutes(user, r, d.prep_minutes)))
                continue
            if unsafe:
                hidden.update(unsafe)
                continue
            good.append(d)
        if good:
            matches.append((r, good))

    def dish_key(d: Dish):
        if sort_by == "price":
            return (d.price, -d.rating, d.id)
        if sort_by == "eta":
            return (d.prep_minutes, -d.rating, d.id)
        return (-d.rating, d.price, d.id)

    def restaurant_key(match: tuple[Restaurant, list[Dish]]):
        r, best = match[0], match[1][0]
        if sort_by == "price":
            return (best.price, -r.rating, r.id)
        if sort_by == "eta":
            return (eta_minutes(user, r, best.prep_minutes), -r.rating, r.id)
        return (-r.rating, best.price, r.id)

    for _, good in matches:
        good.sort(key=dish_key)
    matches.sort(key=restaurant_key)

    result = SearchResult(
        restaurants=[
            RestaurantMatch(**restaurant_fields(user, r), dishes=[DishOut(**dish_fields(user, d)) for d in good[:4]])
            for r, good in matches[:limit]
        ],
        total_restaurants=len(matches),
        hidden_for_safety=dict(hidden),
        note="",
    )
    what = " ".join(x for x in (query, cuisine) if x) or "that"
    closed = [r.name for r in restaurants if not r.is_open and wanted and set(wanted) <= set(_words(r.name))]
    if matches:
        note = "Only dishes that fit this user's diet and allergies are listed."
    elif outside:
        note = f"Everything within these filters that matches '{what}' is unsafe for this user. " if hidden else ""
        note += (
            (f"'{what}' is sold in {user.city} and safe for this user" if query_is_food else f"{what} is a restaurant here with dishes that are safe for this user")
            + ", but only outside these filters: the cheapest is "
            f"Rs {min(price for price, _ in outside)} and the fastest takes {min(minutes for _, minutes in outside)} minutes. "
            "Ask which limit to relax. Do not go over a limit without asking."
        )
    elif hidden:
        note = (
            f"Everything matching '{what}' is unsafe for this user. Tell them why, and offer the alternatives. "
            "Do not order the original request."
        )
    elif closed and not query_is_food:
        note = f"{', '.join(closed)} is closed now and cannot take orders. Say so and offer the alternatives."
    else:
        note = f"No open Twiggy restaurant in {user.city} sells '{what}'. Say so and offer the alternatives. Do not substitute silently."
    unknown = unverifiable_allergens(user.allergens)
    if unknown:
        note += f" Menus carry no label for: {', '.join(unknown)}. Tell the user this cannot be fully checked."
    result.note = note

    if not matches:
        if query and not query_is_food:
            result.did_you_mean = [] if closed else _similar_names(query, [r.name for r in searched])
        likely_cuisine = matched_cuisines.most_common(1)[0][0] if matched_cuisines else None
        result.alternatives = suggest_dishes(
            s, user, likely_cuisine, words=wanted, max_price=max_price, veg_only=veg_only, avoid=avoid
        )
        if max_price is not None and not result.alternatives:
            prices = [d.price for r in restaurants if r.is_open for d in r.dishes if not check_dish(d, user.diet, user.allergens + avoid)]
            if prices:
                result.note += (
                    f" Nothing in {user.city} that is safe for this user costs Rs {max_price} or less: the cheapest dish is Rs {min(prices)}. "
                    "Say so and ask if they want to raise the limit."
                )
    return result


def get_menu(s: DbSession, user: User, restaurant_id: str) -> MenuResult:
    r = s.get(Restaurant, restaurant_id.strip().upper(), options=[selectinload(Restaurant.dishes)])
    if r is None:
        raise Refused("RESTAURANT_NOT_FOUND", f"No restaurant has the id {restaurant_id}. Use search_restaurants to find one.")
    dishes = [DishOut(**dish_fields(user, d)) for d in r.dishes]
    note = "Only offer dishes where can_order is true."
    if not r.is_open:
        note = "This restaurant is closed and cannot take orders."
    return MenuResult(restaurant=RestaurantOut(**restaurant_fields(user, r)), dishes=dishes, note=note)
