"""Ingredient lines to ingredient tags: "2 1/2 cups mozzarella cheese (, shredded)" -> "mozzarella".

Each line is cleaned (amounts, units, notes in brackets and anything after a comma
go) and then matched against a vocabulary of ingredients and their synonyms. The
longest matching phrase wins, so "red bell pepper" is capsicum, not pepper. Lines
that match nothing are left out rather than guessed at: a short, clean set of
tags is worth more than a long noisy one.

Staples that are in nearly everything (salt, pepper, oil, water, sugar, flour...)
are matched but dropped, because they say nothing about taste.
"""

from __future__ import annotations

import html
import re
from collections.abc import Iterable
from functools import cache

# canonical name -> other names for it (the canonical name always matches too).
VOCABULARY: dict[str, tuple[str, ...]] = {
    # meat and poultry
    "chicken": (
        "chicken breast",
        "chicken thigh",
        "chicken drumstick",
        "chicken wing",
        "chicken tenderloin",
        "whole chicken",
        "chicken mince",
        "ground chicken",
        "rotisserie chicken",
        "chicken leg",
        "chicken maryland",
    ),
    "beef": (
        "beef mince",
        "ground beef",
        "chuck",
        "brisket",
        "beef cheek",
        "short rib",
        "steak",
        "scotch fillet",
        "rib eye",
        "ribeye",
        "sirloin",
        "rump",
        "eye fillet",
        "beef fillet",
        "flank",
        "skirt steak",
        "oxtail",
        "silverside",
        "corned beef",
    ),
    "pork": (
        "pork belly",
        "pork shoulder",
        "pork mince",
        "ground pork",
        "pork chop",
        "pork loin",
        "pork fillet",
        "pork tenderloin",
        "pork rib",
        "pulled pork",
    ),
    "lamb": (
        "lamb shoulder",
        "lamb leg",
        "leg of lamb",
        "lamb shank",
        "lamb mince",
        "ground lamb",
        "lamb cutlet",
        "lamb chop",
        "lamb rack",
        "rack of lamb",
    ),
    "turkey": ("turkey breast", "turkey mince", "ground turkey"),
    "duck": ("duck breast", "duck leg"),
    "veal": (),
    "bacon": ("speck", "streaky bacon", "bacon rasher"),
    "ham": ("prosciutto", "leg ham"),
    "pancetta": (),
    "chorizo": (),
    "sausage": ("italian sausage", "pork sausage", "beef sausage"),
    "salami": ("pepperoni",),
    # seafood
    "prawn": ("shrimp", "king prawn", "tiger prawn"),
    "salmon": ("salmon fillet", "smoked salmon"),
    "tuna": ("canned tuna", "tinned tuna"),
    "white fish": (
        "snapper",
        "barramundi",
        "cod",
        "ling",
        "flathead",
        "basa",
        "hake",
        "haddock",
        "whiting",
        "fish fillet",
        "firm white fish",
    ),
    "mussel": (),
    "clam": ("vongole", "pipi"),
    "squid": ("calamari",),
    "scallop": (),
    "crab": (),
    "anchovy": (),
    "fish sauce": (),
    "oyster sauce": (),
    # vegetables
    "potato": (
        "starchy potato",
        "baby potato",
        "chat potato",
        "russet",
        "desiree",
        "yukon gold",
        "kipfler",
    ),
    "sweet potato": ("kumara",),
    "pumpkin": ("butternut", "butternut squash", "kent pumpkin", "jap pumpkin"),
    "carrot": (),
    "onion": (
        "brown onion",
        "yellow onion",
        "white onion",
        "red onion",
        "spanish onion",
        "eschalot",
        "shallot",
    ),
    "spring onion": ("green onion", "scallion", "shallots (green)"),
    "leek": (),
    "garlic": ("garlic clove", "garlic powder", "minced garlic"),
    "ginger": ("ground ginger", "fresh ginger"),
    "tomato": (
        "cherry tomato",
        "roma tomato",
        "crushed tomato",
        "diced tomato",
        "canned tomato",
        "tinned tomato",
        "tomato passata",
        "passata",
        "tomato paste",
        "tomato puree",
        "sun-dried tomato",
        "sundried tomato",
    ),
    "capsicum": (
        "bell pepper",
        "red capsicum",
        "green capsicum",
        "red bell pepper",
        "green bell pepper",
        "yellow capsicum",
        "roasted red pepper",
    ),
    "chilli": (
        "chili",
        "red chilli",
        "green chilli",
        "bird's eye chilli",
        "jalapeno",
        "jalapeño",
        "chilli flakes",
        "red pepper flakes",
        "chilli powder",
        "chili powder",
        "cayenne",
        "cayenne pepper",
        "chipotle",
    ),
    "eggplant": ("aubergine",),
    "zucchini": ("courgette",),
    "mushroom": (
        "button mushroom",
        "swiss brown mushroom",
        "portobello",
        "shiitake",
        "enoki",
        "oyster mushroom",
        "porcini",
    ),
    "spinach": ("baby spinach", "english spinach"),
    "kale": ("cavolo nero",),
    "silverbeet": ("chard", "swiss chard"),
    "cabbage": ("red cabbage", "napa cabbage", "wombok", "savoy cabbage"),
    "bok choy": ("pak choy", "pak choi", "bok choi", "gai lan", "chinese broccoli", "choy sum"),
    "broccoli": ("broccolini",),
    "cauliflower": (),
    "brussels sprout": ("brussel sprout",),
    "green bean": ("string bean", "french bean"),
    "pea": ("green pea", "frozen pea", "snow pea", "sugar snap pea", "snap pea"),
    "corn": ("sweetcorn", "sweet corn", "corn kernel", "corn cob", "corn on the cob"),
    "asparagus": (),
    "celery": (),
    "cucumber": ("lebanese cucumber", "telegraph cucumber"),
    "lettuce": (
        "cos lettuce",
        "iceberg lettuce",
        "romaine",
        "baby cos",
        "mixed leaves",
        "salad leaves",
        "rocket",
        "arugula",
        "watercress",
    ),
    "avocado": (),
    "beetroot": ("beet",),
    "fennel": (),
    "radish": ("daikon",),
    "artichoke": (),
    "olive": ("kalamata olive", "green olive", "black olive"),
    "caper": (),
    "pickle": ("gherkin", "cornichon"),
    "bean sprout": ("beansprout",),
    "water chestnut": (),
    # pulses and grains
    "chickpea": ("garbanzo",),
    "lentil": ("red lentil", "brown lentil", "puy lentil"),
    "kidney bean": ("red kidney bean",),
    "black bean": (),
    "cannellini bean": ("white bean", "butter bean", "borlotti bean", "navy bean"),
    "rice": (
        "jasmine rice",
        "basmati rice",
        "white rice",
        "brown rice",
        "long grain rice",
        "short grain rice",
        "sushi rice",
        "arborio",
        "arborio rice",
        "risotto rice",
        "cooked rice",
    ),
    "pasta": (
        "spaghetti",
        "penne",
        "fettuccine",
        "linguine",
        "rigatoni",
        "fusilli",
        "macaroni",
        "orzo",
        "lasagne sheet",
        "lasagna sheet",
        "pappardelle",
        "tagliatelle",
        "orecchiette",
        "farfalle",
        "gnocchi",
        "risoni",
        "tortellini",
        "ravioli",
        "conchiglie",
        "bucatini",
        "ziti",
    ),
    "noodle": (
        "egg noodle",
        "rice noodle",
        "rice stick",
        "vermicelli",
        "udon",
        "soba",
        "ramen",
        "hokkien noodle",
        "glass noodle",
        "pad thai noodle",
    ),
    "couscous": ("israeli couscous", "pearl couscous"),
    "quinoa": (),
    "oats": ("rolled oats", "oat"),
    "bread": (
        "sourdough",
        "baguette",
        "bread roll",
        "breadcrumb",
        "panko",
        "panko breadcrumb",
        "brioche",
        "ciabatta",
        "pita",
        "pita bread",
        "flatbread",
        "naan",
        "tortilla",
    ),
    "puff pastry": (),
    "shortcrust pastry": ("pie crust", "pastry"),
    "filo pastry": ("phyllo", "filo"),
    # dairy and eggs
    "egg": ("egg yolk", "egg white", "large egg"),
    "cream": (
        "thickened cream",
        "heavy cream",
        "pouring cream",
        "double cream",
        "whipping cream",
        "single cream",
        "cooking cream",
        "light cream",
    ),
    "sour cream": (),
    "milk": ("full cream milk", "whole milk", "skim milk", "evaporated milk"),
    "condensed milk": ("sweetened condensed milk",),
    "buttermilk": (),
    "yoghurt": ("yogurt", "greek yoghurt", "greek yogurt", "natural yoghurt", "plain yoghurt"),
    "butter": ("unsalted butter", "salted butter"),
    "cheddar": ("cheddar cheese", "tasty cheese", "shredded cheese", "grated cheese", "colby"),
    "mozzarella": ("mozzarella cheese", "buffalo mozzarella", "bocconcini", "burrata"),
    "parmesan": (
        "parmigiano",
        "parmigiano reggiano",
        "grana padano",
        "pecorino",
        "pecorino romano",
        "parmesan cheese",
    ),
    "feta": ("feta cheese",),
    "ricotta": ("ricotta cheese",),
    "cream cheese": ("philadelphia",),
    "mascarpone": (),
    "goat cheese": ("goat's cheese", "chevre"),
    "haloumi": ("halloumi",),
    "gruyere": ("gruyère", "swiss cheese", "emmental", "comte", "comté", "jarlsberg"),
    "blue cheese": ("gorgonzola", "roquefort", "stilton"),
    "brie": ("camembert",),
    "coconut milk": ("coconut cream", "light coconut milk"),
    "coconut": ("desiccated coconut", "shredded coconut", "coconut flakes"),
    "tofu": ("firm tofu", "silken tofu"),
    # herbs and spices
    "basil": ("thai basil", "basil leaves"),
    "coriander": ("cilantro", "coriander leaves", "ground coriander", "coriander seed"),
    "parsley": ("flat leaf parsley", "italian parsley", "curly parsley"),
    "mint": ("mint leaves",),
    "dill": (),
    "thyme": ("thyme leaves",),
    "rosemary": (),
    "oregano": (),
    "sage": (),
    "chives": ("chive",),
    "tarragon": (),
    "bay leaf": ("bay leaves",),
    "lemongrass": ("lemon grass",),
    "kaffir lime leaf": ("makrut lime leaf", "lime leaf"),
    "cumin": ("ground cumin", "cumin seed"),
    "paprika": ("smoked paprika", "sweet paprika", "hot paprika"),
    "turmeric": ("ground turmeric",),
    "cinnamon": ("ground cinnamon", "cinnamon stick"),
    "nutmeg": (),
    "cardamom": ("cardamom pod",),
    "clove": ("ground clove", "whole clove"),
    "star anise": (),
    "five spice": ("chinese five spice",),
    "garam masala": (),
    "curry powder": (),
    "curry paste": (
        "red curry paste",
        "green curry paste",
        "yellow curry paste",
        "massaman curry paste",
        "panang curry paste",
    ),
    "mustard": (
        "dijon mustard",
        "dijon",
        "wholegrain mustard",
        "english mustard",
        "mustard seed",
        "mustard powder",
        "yellow mustard",
    ),
    "saffron": (),
    "fennel seed": (),
    "sesame seed": (),
    "sichuan pepper": ("szechuan pepper", "sichuan peppercorn"),
    # sauces, condiments and pantry
    "soy sauce": ("light soy sauce", "dark soy sauce", "tamari", "all-purpose soy sauce"),
    "hoisin sauce": ("hoisin",),
    "sweet chilli sauce": ("sweet chili sauce",),
    "sriracha": (),
    "gochujang": (),
    "miso": ("white miso", "miso paste"),
    "mirin": (),
    "shaoxing wine": ("chinese cooking wine", "shaoxing"),
    "sesame oil": ("toasted sesame oil",),
    "vinegar": (
        "white vinegar",
        "red wine vinegar",
        "white wine vinegar",
        "apple cider vinegar",
        "rice vinegar",
        "rice wine vinegar",
        "sherry vinegar",
        "malt vinegar",
        "chinkiang vinegar",
        "black vinegar",
    ),
    "balsamic": ("balsamic vinegar",),
    "worcestershire sauce": ("worcestershire",),
    "tomato sauce": ("ketchup",),
    "barbecue sauce": ("bbq sauce",),
    "mayonnaise": ("mayo", "kewpie mayonnaise", "kewpie"),
    "pesto": (),
    "tahini": (),
    "peanut butter": (),
    "honey": (),
    "maple syrup": (),
    "golden syrup": (),
    "stock": (
        "chicken stock",
        "beef stock",
        "vegetable stock",
        "chicken broth",
        "beef broth",
        "vegetable broth",
        "stock cube",
        "bouillon",
        "fish stock",
    ),
    "wine": (
        "white wine",
        "red wine",
        "dry white wine",
        "dry red wine",
        "sherry",
        "marsala",
        "port",
        "brandy",
        "cognac",
        "rum",
        "beer",
        "vodka",
        "whisky",
        "bourbon",
    ),
    "lemon": ("lemon juice", "lemon zest", "lemon rind"),
    "lime": ("lime juice", "lime zest"),
    "orange": ("orange juice", "orange zest"),
    "apple": ("granny smith", "pink lady"),
    "pear": (),
    "banana": (),
    "berries": ("strawberry", "blueberry", "raspberry", "blackberry", "mixed berries"),
    "cherry": (),
    "mango": (),
    "pineapple": (),
    "peach": ("nectarine", "apricot"),
    "passionfruit": (),
    "date": ("medjool date",),
    "raisin": ("sultana", "currant", "dried cranberry", "dried fruit"),
    "almond": ("almond meal", "almond flour", "ground almond", "flaked almond", "slivered almond"),
    "walnut": (),
    "pecan": (),
    "cashew": (),
    "peanut": (),
    "pistachio": (),
    "hazelnut": (),
    "pine nut": (),
    "chocolate": (
        "dark chocolate",
        "milk chocolate",
        "white chocolate",
        "chocolate chip",
        "cooking chocolate",
    ),
    "cocoa": ("cocoa powder", "cacao", "dutch cocoa"),
    "vanilla": (
        "vanilla extract",
        "vanilla essence",
        "vanilla bean",
        "vanilla paste",
        "vanilla bean paste",
    ),
    "gelatine": ("gelatin",),
    "custard": (),
    "jam": ("raspberry jam", "strawberry jam", "apricot jam"),
    "caramel": ("dulce de leche",),
    "biscuit": ("digestive biscuit", "graham cracker", "marie biscuit", "arnott's"),
    # staples: matched so they don't fall through to something else, then dropped
    "salt": (
        "cooking salt",
        "kosher salt",
        "sea salt",
        "table salt",
        "flaky salt",
        "salt flakes",
        "morton kosher salt",
        "fine salt",
    ),
    "pepper": ("black pepper", "white pepper", "ground pepper", "cracked pepper", "peppercorn"),
    "oil": (
        "olive oil",
        "extra virgin olive oil",
        "vegetable oil",
        "canola oil",
        "sunflower oil",
        "peanut oil",
        "rice bran oil",
        "neutral oil",
        "cooking oil",
        "oil spray",
        "cooking spray",
        "grapeseed oil",
    ),
    "water": ("boiling water", "cold water", "warm water", "hot water", "ice water", "ice"),
    "sugar": (
        "white sugar",
        "caster sugar",
        "superfine sugar",
        "brown sugar",
        "icing sugar",
        "powdered sugar",
        "confectioners sugar",
        "raw sugar",
        "granulated sugar",
        "demerara sugar",
        "palm sugar",
    ),
    "flour": (
        "plain flour",
        "all-purpose flour",
        "all purpose flour",
        "self-raising flour",
        "self raising flour",
        "bread flour",
        "cornflour",
        "cornstarch",
        "corn starch",
        "potato starch",
        "tapioca starch",
        "rice flour",
    ),
    "baking powder": (),
    "baking soda": ("bicarbonate of soda", "bicarb soda", "bi-carb soda"),
    "yeast": ("instant yeast", "dry yeast"),
}

RSQUO = chr(0x2019)  # curly apostrophe, as in "baker's"

STAPLES = frozenset(
    {"salt", "pepper", "oil", "water", "sugar", "flour", "baking powder", "baking soda", "yeast"}
)

MAX_TAGS = 15

_UNITS = (
    "g|gram|grams|kg|kilo|kilos|kilogram|kilograms|mg|ml|millilitre|millilitres|milliliter|"
    "milliliters|l|litre|litres|liter|liters|cl|dl|cup|cups|c|tbsp|tbs|tbsps|tablespoon|"
    "tablespoons|tsp|tsps|teaspoon|teaspoons|oz|ounce|ounces|lb|lbs|pound|pounds|pinch|"
    "pinches|dash|dashes|handful|handfuls|bunch|bunches|can|cans|tin|tins|packet|packets|"
    "pkg|pack|packs|jar|jars|sprig|sprigs|stick|sticks|piece|pieces|cm|mm|inch|inches|in|"
    "x|large|medium|small|extra|heaped|level|scant|generous|about|approx|approximately|"
    "plus|more|optional|to|taste|or|and|of|a|an|the|for|serving|garnish|fresh|freshly|"
    "dried|ground|finely|roughly|thinly|coarsely|chopped|diced|minced|sliced|grated|"
    "shredded|crushed|peeled|halved|quartered|trimmed|softened|melted|cold|warm|hot|"
    "room|temperature|whole|boneless|skinless|skin-on|bone-in|raw|cooked|packed|"
    "loosely|tightly|firmly|good|quality|store-bought|homemade|frozen|thawed"
)
_AMOUNT = re.compile(r"[\d½⅓⅔¼¾⅛⅜⅝⅞⅕⅖⅗⅘⅙⅚]+(?:[./-]\d+)?")
_BRACKETS = re.compile(r"\([^()]*\)|\[[^\[\]]*\]")
_FILLER = re.compile(rf"\b(?:{_UNITS})\b\.?", re.IGNORECASE)


def _plural_forms(phrase: str) -> set[str]:
    """phrase plus its plural (pluralising the last word)."""
    forms = {phrase}
    head, _, last = phrase.rpartition(" ")
    prefix = f"{head} " if head else ""
    if last.endswith("y") and not last.endswith(("ey", "ay", "oy")):
        forms.add(f"{prefix}{last[:-1]}ies")
    elif last.endswith(("s", "x", "ch", "sh", "o")):
        forms.add(f"{prefix}{last}es")
    else:
        forms.add(f"{prefix}{last}s")
    if last.endswith("f"):
        forms.add(f"{prefix}{last[:-1]}ves")
    elif last.endswith("ves"):
        forms.add(f"{prefix}{last[:-3]}f")
    return forms


@cache
def _matcher() -> tuple[re.Pattern[str], dict[str, str]]:
    lookup: dict[str, str] = {}
    for canonical, synonyms in VOCABULARY.items():
        for name in (canonical, *synonyms):
            for form in _plural_forms(name.lower()):
                lookup.setdefault(form, canonical)
    # Longest phrases first, so "red bell pepper" wins over "pepper".
    names = sorted(lookup, key=len, reverse=True)
    pattern = re.compile(r"(?<![\w'])(" + "|".join(re.escape(n) for n in names) + r")(?![\w'])")
    return pattern, lookup


def _without_brackets(text: str) -> str:
    previous = None
    while previous != text:  # nested brackets: innermost first
        previous = text
        text = _BRACKETS.sub(" ", text)
    return text


def clean_line(line: str) -> str:
    """Lowercase, no notes in brackets, nothing after the first comma, no amounts or units."""
    text = _without_brackets(html.unescape(line).lower().replace(RSQUO, "'"))
    text = text.split(",", 1)[0]
    text = _AMOUNT.sub(" ", text)
    text = _FILLER.sub(" ", text)
    return " ".join(text.split())


def ingredient_of(line: str) -> str | None:
    """The canonical ingredient in one line (staples included), or None."""
    pattern, lookup = _matcher()
    raw = _without_brackets(html.unescape(line).lower().replace(RSQUO, "'"))
    # "thickened cream / heavy cream": try each alternative, first match wins.
    for option in [clean_line(part) for part in raw.split("/")]:
        best: str | None = None
        for match in pattern.finditer(option):
            name = match.group(1)
            if best is None or len(name) > len(best):
                best = name
        if best is not None:
            return lookup[best]
    return None


def ingredient_tags(lines: Iterable[str], limit: int = MAX_TAGS) -> list[str]:
    """Distinct non-staple ingredients, in recipe order (main ingredients come first)."""
    seen: dict[str, None] = {}
    for line in lines:
        name = ingredient_of(str(line))
        if name and name not in STAPLES:
            seen.setdefault(name, None)
        if len(seen) >= limit:
            break
    return list(seen)
