"""Turn a natural-language query into structured filters plus free text.

"lightweight round titanium frames for women under $400" becomes
``shape=[Round], material_family=[Titanium], gender=[Women, Unisex],
price_max=400`` and the free text "lightweight round titanium frames"
for the semantic and keyword parts of the search.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

# ----------------------------------------------------------------------
# Step 1. The words we recognise
# ----------------------------------------------------------------------
# Each dictionary maps the value stored in the database to the regular
# expression(s) that find it in a query. "\b" means a word boundary, so
# "round" does not match inside "around".
BRANDS = {
    "Oliver Peoples": [r"oliver\s*peoples?", r"\boliver\b"],
    "Ray-Ban": [r"ray[\s-]?ban"],
    "Oakley": [r"oakley"],
    "Tom Ford": [r"tom\s*ford"],
    "Garrett Leight": [r"garrett(\s*leight)?"],
}

SHAPES = {
    "Round": r"\bround\b|\bcircular\b|\bcircle\b",
    "Square": r"\bsquare\b|\bsquared\b",
    "Rectangle": r"\brectang\w*",
    "Oval": r"\boval\b",
    "Cat Eye": r"\bcat[\s-]?eyes?\b",
    "Aviator": r"\baviators?\b|\bpilot\b|\bnavigator\b",
    "Panto": r"\bpantos?\b|\bphantos\b",
    "Pillow": r"\bpillow\b",
    "Butterfly": r"\bbutterfly\b",
    "Irregular": r"\bgeometric\b|\bhexagon\w*|\boctagon\w*|\birregular\b",
}

MATERIALS = {
    "Titanium": r"\btitanium\b",
    "Acetate": r"\bacetate\b",
    "Metal": r"\bmetal\b|\bwire\b|\bsteel\b",
    "Plastic": r"\bplastic\b|\bo[\s-]?matter\b|\bnylon\b",
    "Mixed": r"\bhorn\b|\bmixed materials?\b",
}

COLOURS = {
    "Tortoise": r"\btortoise\w*|\bhavana\b|\bhorn\b",
    "Black": r"\bblack\b",
    "Gold": r"\bgold(en)?\b",
    "Silver": r"\bsilver\b|\bgunmetal\b|\bchrome\b",
    "Grey": r"\bgr[ae]y\b",
    "Blue": r"\bblue\b(?![\s-]?(light|block))|\bnavy\b",
    "Brown": r"\bbrown\b",
    "Green": r"\bgreen\b|\bolive\b",
    "Red / Pink": r"\bred\b|\bpink\b|\bburgundy\b|\bpurple\b",
    "Clear": r"\bclear\b|\btransparent\b|\bcrystal\b",
    "White": r"\bwhite\b",
}

GENDERS = {
    "Women": r"\b(women'?s?|woman'?s?|ladies|lady|female|for her)\b",
    "Men": r"\b(men'?s?|man'?s?|male|guys?|for him|gentlemen)\b",
    "Youth": r"\b(kids?|youth|children|child|teens?|boys?|girls?)\b",
}

FITS = {
    "Narrow": r"\b(narrow|small|petite|slim|thin)\s+(face|head)\b",
    "Wide": r"\b(wide|broad|big|large|round)\s+(face|head)\b",
    "Medium": r"\b(medium|average)\s+(face|head|fit)\b",
}

# Prices: "under $400", "over 200", "between 100 and 300", "$100-$300".
PRICE_MAX = r"(?:under|below|less than|cheaper than|up to|max(?:imum)?|no more than|<)\s*\$?\s*(\d+)"
PRICE_MIN = r"(?:over|above|more than|at least|min(?:imum)?|>)\s*\$?\s*(\d+)"
PRICE_RANGE = r"(?:between\s*)?\$\s*(\d+)\s*(?:-|to|and)\s*\$?\s*(\d+)|between\s*(\d+)\s*(?:-|to|and)\s*(\d+)"

# A model number: letters then digits (OX8156, RX5154, FT5401) or 4+ digits (1001).
MODEL = r"\b([a-z]{1,4}[\s-]?\d{3,5}[a-z]{0,2})\b|\b(\d{4,5})\b"

# Words that carry no meaning for the search, dropped from the free text.
STOP = {"glasses", "frames", "frame", "eyeglasses", "pair", "with", "for", "and", "the", "a",
        "an", "in", "of", "that", "are", "is", "i", "want", "looking", "need", "some", "me",
        "my", "optical", "spectacles", "specs", "show", "find"}


# ----------------------------------------------------------------------
# Step 2. What a parsed query holds
# ----------------------------------------------------------------------
@dataclass
class ParsedQuery:
    """The filters found in a query, plus the words left over (``text``)."""

    raw: str
    text: str = ""
    brand: list[str] = field(default_factory=list)
    shape: list[str] = field(default_factory=list)
    material_family: list[str] = field(default_factory=list)
    gender: list[str] = field(default_factory=list)
    fit: list[str] = field(default_factory=list)
    price_min: float | None = None
    price_max: float | None = None
    smart: bool = False
    blue_block: bool = False
    models: list[str] = field(default_factory=list)
    colour: list[str] = field(default_factory=list)  # a soft preference, not a filter
    # fit attributes (catalogue filters; "lightweight" in a query sets weight_class)
    weight_class: list[str] = field(default_factory=list)
    nose_pad: list[str] = field(default_factory=list)
    activities: list[str] = field(default_factory=list)  # a frame must suit all of them
    lens_min: float | None = None
    lens_max: float | None = None
    bridge_min: float | None = None
    bridge_max: float | None = None
    temple_min: float | None = None
    temple_max: float | None = None

    def filters(self) -> dict:
        """The recognised filters, for showing back to the user."""
        out = {k: getattr(self, k) for k in ("brand", "shape", "material_family", "gender", "fit",
                                             "weight_class", "nose_pad", "activities")
               if getattr(self, k)}
        for k in ("price_min", "price_max", "lens_min", "lens_max", "bridge_min", "bridge_max",
                  "temple_min", "temple_max"):
            if getattr(self, k) is not None:
                out[k] = getattr(self, k)
        if self.smart:
            out["smart"] = True
        if self.blue_block:
            out["blue_block"] = True
        return out


# ----------------------------------------------------------------------
# Step 3. Parse a query
# ----------------------------------------------------------------------
def normalise_model(value: str) -> str:
    """'OX-8156' -> 'ox8156': model numbers compared without spaces, dashes or case."""
    return re.sub(r"[^a-z0-9]", "", value.lower())


def _found(patterns: dict[str, str | list[str]], text: str) -> list[str]:
    """The names whose pattern (or any of whose patterns) appears in ``text``."""
    found = []
    for name, name_patterns in patterns.items():
        if isinstance(name_patterns, str):
            name_patterns = [name_patterns]
        if any(re.search(pattern, text) for pattern in name_patterns):
            found.append(name)
    return found


def parse_query(query: str) -> ParsedQuery:
    """Find the filters in a query; the words that are left become the free text."""
    q = (query or "").strip()
    low = q.lower()
    p = ParsedQuery(raw=q)

    # 1. Prices. Each price phrase is removed once read, so "under 4000" is not
    #    also read as a model number.
    m = re.search(PRICE_RANGE, low)
    if m:
        a, b = [float(x) for x in m.groups() if x]
        p.price_min, p.price_max = min(a, b), max(a, b)
        low = low.replace(m.group(0), " ")
    m = re.search(PRICE_MAX, low)
    if m:
        p.price_max = float(m.group(1))
        low = low.replace(m.group(0), " ")
    m = re.search(PRICE_MIN, low)
    if m:
        p.price_min = float(m.group(1))
        low = low.replace(m.group(0), " ")
    low = re.sub(r"\$\s*\d+|\b(dollars?|usd)\b", " ", low)

    # 2. Brand, shape, material, face fit and gender.
    p.brand = _found(BRANDS, low)
    p.shape = _found(SHAPES, low)
    p.material_family = _found(MATERIALS, low)
    p.fit = _found(FITS, low)
    # "round face" is a face, not a frame shape.
    if re.search(r"\bround\s+(face|head)\b", low) and not re.search(r"\bround\s+(frames?|glasses|lens)", low):
        p.shape = [s for s in p.shape if s != "Round"]
    p.gender = _found(GENDERS, low)

    # 3. Weight, colour (a preference, not a filter), smart glasses, blue-light lenses.
    if re.search(r"\b(light\s*weight|lightweight|featherweight|ultra[\s-]?light|weightless)\b", low):
        p.weight_class = ["Light"]
    p.colour = _found(COLOURS, low)
    p.smart = bool(re.search(r"\bsmart\b|\bai glasses\b|\bmeta\b|\bcamera\b", low))
    p.blue_block = bool(re.search(r"\bblue[\s-]?(light|block\w*)\b", low))

    # 4. Model numbers such as OX8156.
    for m in re.finditer(MODEL, low):
        p.models.append(normalise_model(m.group(1) or m.group(2)))

    # 5. The free text for the meaning and keyword search: every word but the stop words.
    words = [w for w in re.findall(r"[a-z0-9][a-z0-9'-]*", low) if w not in STOP]
    p.text = " ".join(words)
    return p
