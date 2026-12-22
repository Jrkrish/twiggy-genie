"""Safety rules: diet and allergens.

Plain functions with no database and no AI, so they are easy to test and cannot be
talked out of a decision. Every path that touches a cart or an order calls check_dish().
"""

import re
from typing import Protocol

DIETS = ("veg", "eggetarian", "jain", "nonveg")

_DIET_ALIASES = {
    "vegetarian": "veg", "vegetarians": "veg",
    "nonvegetarian": "nonveg", "any": "nonveg", "none": "nonveg",
    "eggitarian": "eggetarian", "egg": "eggetarian",
}

# The only allergen labels the dataset uses.
KNOWN_ALLERGENS = ("dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish")

# What people say -> dataset labels. A vague word maps to everything it could mean.
_ALLERGEN_SYNONYMS = {
    "milk": ["dairy"], "lactose": ["dairy"], "cheese": ["dairy"], "paneer": ["dairy"], "ghee": ["dairy"],
    "wheat": ["gluten"], "maida": ["gluten"], "coeliac": ["gluten"], "celiac": ["gluten"],
    "soya": ["soy"], "soybean": ["soy"], "soya bean": ["soy"],
    "groundnut": ["peanut"],
    "nut": ["peanut", "tree_nut"],
    "treenut": ["tree_nut"], "cashew": ["tree_nut"], "almond": ["tree_nut"], "walnut": ["tree_nut"], "pistachio": ["tree_nut"],
    "prawn": ["shellfish"], "shrimp": ["shellfish"], "crab": ["shellfish"], "lobster": ["shellfish"], "crustacean": ["shellfish"],
    "seafood": ["shellfish", "fish"],
}


class DishLike(Protocol):
    name: str
    veg_type: str
    jain_friendly: bool
    allergens: list[str]


def normalize_diet(raw: str) -> str | None:
    key = re.sub(r"[^a-z]", "", raw.lower())
    key = _DIET_ALIASES.get(key, key)
    return key if key in DIETS else None


def normalize_allergens(raw: list[str]) -> list[str]:
    """Map free-text allergens to dataset labels.

    Words we don't recognise are kept, never dropped: check_dish() then blocks any dish
    whose name contains them (e.g. "fish" blocks Fish Fry, which the dataset leaves unlabelled).
    """
    out: set[str] = set()
    for item in raw:
        word = re.sub(r"[\s\-_]+", " ", item.strip().lower())
        word = re.sub(r" (allergy|free)$", "", word)
        if not word or word in ("none", "no"):
            continue
        singular = word[:-1] if word.endswith("s") and not word.endswith("ss") else word
        label = singular.replace(" ", "_")
        if label in KNOWN_ALLERGENS:
            out.add(label)
        elif singular in _ALLERGEN_SYNONYMS:
            out.update(_ALLERGEN_SYNONYMS[singular])
        else:
            out.add(label)
    return sorted(out)


def unverifiable_allergens(allergens: list[str]) -> list[str]:
    """Allergens the menu data has no label for, so we can only match them by dish name."""
    return [a for a in allergens if a not in KNOWN_ALLERGENS]


def check_dish(dish: DishLike, diet: str, allergens: list[str]) -> list[str]:
    """Return the reasons this dish is unsafe for this person. An empty list means it is fine."""
    reasons = []

    if diet == "veg" and dish.veg_type != "veg":
        reasons.append(f"not vegetarian ({dish.veg_type})")
    elif diet == "eggetarian" and dish.veg_type not in ("veg", "egg"):
        reasons.append("contains meat or fish")
    elif diet == "jain" and not (dish.veg_type == "veg" and dish.jain_friendly):
        reasons.append("not Jain-friendly")

    name = dish.name.lower()
    for allergen in allergens:
        if allergen in dish.allergens:
            reasons.append(f"contains {allergen}")
        elif allergen not in KNOWN_ALLERGENS and allergen.replace("_", " ") in name:
            reasons.append(f"may contain {allergen}")
    return reasons
