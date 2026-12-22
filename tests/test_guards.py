"""The safety rules, checked against every dish in the dataset."""

import json
from types import SimpleNamespace

import pytest

from app.config import DATA_DIR
from app.guards import check_dish, normalize_allergens, normalize_diet, unverifiable_allergens

DISHES = [SimpleNamespace(**d) for d in json.loads((DATA_DIR / "dishes.json").read_text(encoding="utf-8"))]


def allowed(diet, allergens=()):
    return [d for d in DISHES if not check_dish(d, diet, list(allergens))]


def test_each_diet_allows_exactly_the_right_dishes():
    assert {d.veg_type for d in allowed("veg")} == {"veg"}
    assert {d.veg_type for d in allowed("eggetarian")} == {"veg", "egg"}
    assert all(d.veg_type == "veg" and d.jain_friendly for d in allowed("jain"))
    assert len(allowed("nonveg")) == len(DISHES)


@pytest.mark.parametrize("allergen", ["dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish"])
def test_no_allowed_dish_contains_the_allergen(allergen):
    safe = allowed("nonveg", [allergen])
    assert safe and all(allergen not in d.allergens for d in safe)


@pytest.mark.parametrize(
    "said, stored",
    [
        (["Peanuts"], ["peanut"]),
        (["tree nuts"], ["tree_nut"]),
        (["Tree-Nut"], ["tree_nut"]),
        (["nuts"], ["peanut", "tree_nut"]),
        (["milk", "Wheat"], ["dairy", "gluten"]),
        (["prawns"], ["shellfish"]),
        (["eggs"], ["egg"]),
        (["peanut allergy"], ["peanut"]),
        (["none", ""], []),
    ],
)
def test_everyday_words_map_to_dataset_labels(said, stored):
    assert normalize_allergens(said) == stored


def test_unknown_allergen_is_kept_and_matched_by_name():
    allergens = normalize_allergens(["fish"])
    assert unverifiable_allergens(allergens) == ["fish"]
    fish_fry = next(d for d in DISHES if d.name.startswith("Fish Fry"))
    assert check_dish(fish_fry, "nonveg", allergens)


@pytest.mark.parametrize(
    "said, stored",
    [("Vegetarian", "veg"), ("non-veg", "nonveg"), ("Non Vegetarian", "nonveg"), ("JAIN", "jain"), ("eggetarian", "eggetarian"), ("keto", None)],
)
def test_diet_names(said, stored):
    assert normalize_diet(said) == stored
