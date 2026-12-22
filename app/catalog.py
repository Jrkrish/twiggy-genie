"""Finding restaurants and dishes, and estimating delivery time."""

import difflib
import math
import re
from collections import Counter

from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession, selectinload

from .config import AVG_SPEED_KMPH, ROAD_FACTOR
from .db import Dish, Restaurant, User
from .guards import check_dish, unverifiable_allergens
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
    "of", "me", "i", "want", "order", "get", "restaurant", "cuisine", "place", "lunch", "dinner", "breakfast", "snack",
    "vegetarian", "nonveg", "jain", "spicy", "mild", "light", "cheap", "good", "nice", "best",
}
_WORD_ALIASES = {"sweet": "dessert", "biriyani": "biryani", "prawns": "prawn"}


def _words(text: str) -> list[str]:
    words = []
    for w in re.findall(r"[a-z0-9]+", text.lower()):
        w = w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w
        words.append(_WORD_ALIASES.get(w, w))
    return words


def _query_words(query: str) -> list[str]:
    return [w for w in _words(query) if w not in _FILLER]


def _similar_names(query: str, names: list[str]) -> list[str]:
    """Restaurant names end in a unique number, so a matching number is the best clue to a misremembered name."""
    number = re.search(r"\d+", query)
    same_number = [n for n in names if number and n.split()[-1] == number.group()]
    similar = difflib.get_close_matches(query, names, n=3, cutoff=0.5)
    return (same_number + [n for n in similar if n not in same_number])[:3]


# --- search ------------------------------------------------------------------------


def _city_restaurants(s: DbSession, city: str) -> list[Restaurant]:
    return list(s.scalars(select(Restaurant).where(Restaurant.city == city).options(selectinload(Restaurant.dishes))))


def suggest_dishes(s: DbSession, user: User, cuisine: str | None = None, limit: int = 3) -> list[DishSuggestion]:
    """Highest-rated dishes this user can actually order, different dish names only."""
    found, seen = [], set()
    dishes = [d for r in _city_restaurants(s, user.city) if r.is_open for d in r.dishes]
    # Same cuisine first, then best rated.
    dishes.sort(key=lambda d: (d.restaurant.cuisine != cuisine, -d.rating, d.price, d.id))
    for d in dishes:
        base_name = d.name.split(" (")[0]
        if base_name in seen or check_dish(d, user.diet, user.allergens):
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
    wanted = _query_words(query or "")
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
    cheapest_outside_filters: int | None = None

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
            unsafe = check_dish(d, user.diet, user.allergens)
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
                    cheapest_outside_filters = min(d.price, cheapest_outside_filters or d.price)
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
    if matches:
        note = "Only dishes that fit this user's diet and allergies are listed."
    elif hidden:
        note = (
            f"Everything matching '{what}' is unsafe for this user. Tell them why, and offer the alternatives. "
            "Do not order the original request."
        )
    elif cheapest_outside_filters is not None:
        note = (
            f"'{what}' is sold in {user.city} and safe for this user, but not within these filters. The cheapest is "
            f"Rs {cheapest_outside_filters}. Ask which limit to relax. Do not go over a limit without asking."
        )
    else:
        note = f"No open Twiggy restaurant in {user.city} sells '{what}'. Say so and offer the alternatives. Do not substitute silently."
    unknown = unverifiable_allergens(user.allergens)
    if unknown:
        note += f" Menus carry no label for: {', '.join(unknown)}. Tell the user this cannot be fully checked."
    result.note = note

    if not matches:
        if query and not query_is_food:
            result.did_you_mean = _similar_names(query, [r.name for r in restaurants])
        likely_cuisine = matched_cuisines.most_common(1)[0][0] if matched_cuisines else None
        result.alternatives = suggest_dishes(s, user, likely_cuisine)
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
