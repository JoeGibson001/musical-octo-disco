"""Ingredient lines to ingredient tags."""

from __future__ import annotations

import pytest

from app.services.ingredients import clean_line, ingredient_of, ingredient_tags

# Real lines from RecipeTin Eats' Crispy Hasselback Potato Gratin.
GRATIN = [
    "3 kg / 6.5 lb  starchy potatoes",
    "25g (1.5 tbsp)  unsalted butter (, softened)",
    "2 1/2 cups (250g / 8 oz)  mozzarella cheese (, shredded using box grater "
    "(tightly packed cups) - Note 2)",
    "150g / 1 1/2 cups  parmesan (, finely grated using microplane (tightly packed cups) - Note 2)",
    "600 ml / 2 1/2 cups  thickened cream / heavy cream (, or full fat pouring cream, plus a "
    "little more if needed - see Note 3)",
    "1 1/2 tbsp finely chopped fresh thyme leaves (, (sub 1 tbsp dried))",
    "3  large garlic cloves (, minced using garlic press or finely grated)",
    "2 3/4 tsp cooking salt / Morton kosher salt  ((halve for fine table salt, + 50% for flakes, "
    "x2 for Diamond Crystal kosher salt))",
    "1/2 tsp black pepper",
    "2kg / 4.5 lb  starchy potatoes",
]


def test_gratin_ingredients() -> None:
    assert ingredient_tags(GRATIN) == [
        "potato",
        "butter",
        "mozzarella",
        "parmesan",
        "cream",
        "thyme",
        "garlic",
    ]


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("1 red bell pepper, sliced", "capsicum"),
        ("1/2 tsp cayenne pepper", "chilli"),
        ("500g / 1 lb beef mince (ground beef)", "beef"),
        ("2 cups chicken stock / broth, low sodium", "stock"),
        ("4 chicken thighs, skinless boneless", "chicken"),
        ("1 tbsp sesame oil", "sesame oil"),
        ("200g spaghetti", "pasta"),
        ("2 eggs", "egg"),
        ("1 eggplant", "eggplant"),
        ("1 cup sour cream", "sour cream"),
        ("3 tbsp light soy sauce", "soy sauce"),
        ("1 cup cooked jasmine rice", "rice"),
        ("2 tbsp rice vinegar", "vinegar"),
        ("1 can (400g) cannellini beans, drained", "cannellini bean"),
        ("½ cup coriander leaves", "coriander"),
        ("Something unheard of", None),
    ],
)
def test_single_lines(line: str, expected: str | None) -> None:
    assert ingredient_of(line) == expected


def test_staples_are_left_out_and_order_is_kept() -> None:
    lines = ["1 tsp salt", "2 tbsp olive oil", "1 cup plain flour", "1 onion", "1 tbsp sugar"]
    assert ingredient_tags(lines) == ["onion"]
    assert ingredient_tags(["2 onions", "1 brown onion", "4 tomatoes"]) == ["onion", "tomato"]


def test_limit() -> None:
    lines = ["1 onion", "1 carrot", "1 leek", "1 potato"]
    assert ingredient_tags(lines, limit=2) == ["onion", "carrot"]


def test_clean_line() -> None:
    assert clean_line("2 1/2 cups (250g) mozzarella cheese, shredded") == "mozzarella cheese"
