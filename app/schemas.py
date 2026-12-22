"""Shapes returned by both the REST API and the MCP tools."""

from typing import Literal

from pydantic import BaseModel, Field

OrderStatus = Literal["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED", "CANCELLED"]


class DishOut(BaseModel):
    id: str
    name: str
    price: int = Field(description="Rupees")
    veg_type: Literal["veg", "egg", "nonveg"]
    jain_friendly: bool
    spice_level: int = Field(description="0 (none) to 5 (very hot)")
    allergens: list[str]
    rating: float
    eta_minutes: int = Field(description="Prep time plus travel to this user")
    can_order: bool = Field(description="False if it breaks this user's diet or allergies, or the restaurant is closed")
    blocked_reasons: list[str] = []


class RestaurantOut(BaseModel):
    id: str
    name: str
    city: str
    cuisine: str
    rating: float
    price_band: int = Field(description="1 (cheap) to 4 (expensive)")
    is_open: bool
    open_hours: str
    distance_km: float


class RestaurantMatch(RestaurantOut):
    dishes: list[DishOut] = Field(description="Best matching dishes that are safe for this user")


class DishSuggestion(DishOut):
    restaurant_id: str
    restaurant_name: str


class SearchResult(BaseModel):
    restaurants: list[RestaurantMatch]
    total_restaurants: int = Field(description="How many matched before the limit was applied")
    hidden_for_safety: dict[str, int] = Field(description="Dishes that matched but were removed, counted by reason")
    did_you_mean: list[str] = Field(default=[], description="Similar restaurant names, when nothing matched by name")
    alternatives: list[DishSuggestion] = Field(default=[], description="Safe dishes to offer when nothing matched")
    note: str


class MenuResult(BaseModel):
    restaurant: RestaurantOut
    dishes: list[DishOut]
    note: str


class CartLine(BaseModel):
    dish_id: str
    name: str
    quantity: int
    unit_price: int
    line_total: int
    spice_level: int
    allergens: list[str]


class CartOut(BaseModel):
    restaurant_id: str | None = None
    restaurant_name: str | None = None
    lines: list[CartLine] = []
    total: int = Field(description="Rupees. Final price: Twiggy adds no fees")
    eta_minutes: int | None = None
    budget: int | None = Field(default=None, description="The user's default budget per order, if set")
    over_budget: bool = False
    note: str


class PreviewOut(BaseModel):
    confirmation_id: str = Field(description="Pass to place_order after the user says yes")
    expires_in_seconds: int
    cart: CartOut
    delivery_address: str
    needs_second_confirmation: bool
    warnings: list[str]
    next_step: str


class OrderOut(BaseModel):
    order_id: str
    status: OrderStatus
    restaurant_name: str
    lines: list[CartLine]
    total: int
    delivery_address: str
    minutes_since_placed: int
    eta_minutes: int
    can_cancel: bool


class PlaceOrderResult(BaseModel):
    status: Literal["placed", "needs_second_confirmation"]
    order_id: str | None = Field(default=None, description="Use with track_order and cancel_order")
    order: OrderOut | None = Field(default=None, description="Set only when status is placed")
    second_confirmation_id: str | None = Field(
        default=None, description="Set only when status is needs_second_confirmation. No order exists yet"
    )
    message: str
