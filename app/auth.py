"""Accounts, passwords and bearer tokens. One token works for both the REST API and /mcp."""

import base64
import hashlib
import hmac
import secrets
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession

from .config import CITY_CENTRES, TOKEN_TTL_DAYS, normalize_city
from .db import Token, User, as_utc, now
from .guards import normalize_allergens, normalize_diet


class ProfileError(ValueError):
    """A profile field we cannot accept; the message is safe to show."""


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)
    return base64.b64encode(salt).decode() + "$" + base64.b64encode(digest).decode()


def verify_password(password: str, stored: str) -> bool:
    salt, digest = (base64.b64decode(part) for part in stored.split("$"))
    attempt = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)
    return hmac.compare_digest(attempt, digest)


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def issue_token(s: DbSession, user: User) -> str:
    token = "twg_" + secrets.token_urlsafe(32)
    s.add(Token(token_hash=_hash_token(token), user_id=user.id, expires_at=now() + timedelta(days=TOKEN_TTL_DAYS)))
    return token


def user_for_token(s: DbSession, token: str) -> User | None:
    row = s.get(Token, _hash_token(token))
    if row is None or as_utc(row.expires_at) < now():
        return None
    return s.get(User, row.user_id)


def set_profile(
    user: User,
    *,
    diet: str,
    allergens: list[str],
    city: str,
    budget: int | None = None,
    address: str | None = None,
    lat: float | None = None,
    lng: float | None = None,
) -> User:
    """Validate and store a profile. Without coordinates we deliver to the city centre."""
    clean_diet = normalize_diet(diet)
    if clean_diet is None:
        raise ProfileError("diet must be one of: veg, eggetarian, jain, nonveg")
    clean_city = normalize_city(city)
    if clean_city is None:
        raise ProfileError("Twiggy delivers in: " + ", ".join(CITY_CENTRES))
    centre = CITY_CENTRES[clean_city]
    user.diet = clean_diet
    user.allergens = normalize_allergens(allergens)
    user.city = clean_city
    user.budget = budget
    user.address = address or f"City centre, {clean_city}"
    user.lat, user.lng = (lat, lng) if lat is not None and lng is not None else centre
    return user


def find_by_email(s: DbSession, email: str) -> User | None:
    return s.scalar(select(User).where(User.email == email.strip().lower()))
