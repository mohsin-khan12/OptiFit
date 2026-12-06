"""Step 4 of data preparation: clean and normalise ``products`` into ``frames``.

``products`` keeps the raw CSV text. ``frames`` is what the website and the
search read: one row per product (``id`` is the ``raw_id``) with typed,
normalised columns:

* text: trademark signs (TM, (R)) dropped, whitespace collapsed;
* ``price`` / ``price_max`` as numbers ("465-493" ranges keep both ends),
  ``price_full`` when the notes say the product is on sale;
* ``lens_width``, ``bridge``, ``temple``, ``lens_height`` in mm as numbers and
  ``frame_width`` estimated as 2 x lens + bridge;
* ``shape`` folded into a small set of families (Rectangular -> Rectangle,
  Pilot / Navigator -> Aviator, Phantos -> Panto ...), ``shape_detail`` keeps
  the brand's own word;
* ``material`` cleaned (``titanium`` -> Titanium, ``O Matter(TM)`` -> O Matter)
  and ``material_family`` (Acetate, Plastic, Metal, Titanium, Mixed);
* ``gender`` in Men / Women / Unisex / Youth;
* ``fit`` in Narrow / Medium / Wide: the brand's stated fit when there is one,
  otherwise derived from the frame width (``fit_source`` says which);
* yes/no columns as 1 / 0 / NULL;
* ``description``: one generated paragraph built only from the cleaned fields,
  used for semantic search and on the product page.

Usage::

    uv run optifit-clean
"""

from __future__ import annotations

import argparse
import re
import sqlite3
from pathlib import Path

from optifit.data.build_products import PRODUCTS_TABLE
from optifit.data.load_raw import DEFAULT_DB, PROJECT_ROOT

FRAMES_TABLE = "frames"

SHAPE_FAMILIES = {
    "rectangle": "Rectangle", "rectangular": "Rectangle", "rectangle / square": "Rectangle",
    "square": "Square", "soft square": "Square", "octagonal / square": "Square",
    "round": "Round",
    "oval": "Oval", "oval / rectangle": "Oval",
    "phantos": "Panto", "round / panto": "Panto",
    "cat eye": "Cat Eye", "butterfly": "Butterfly",
    "aviator": "Aviator", "pilot": "Aviator", "navigator": "Aviator", "aviator / oval": "Aviator",
    "pillow": "Pillow",
    "irregular": "Irregular", "geometric": "Irregular", "fausto": "Irregular",
}

MATERIAL_FAMILIES = {
    "acetate": "Acetate", "propionate": "Plastic", "o matter": "Plastic", "injected": "Plastic",
    "nylon": "Plastic", "plastic": "Plastic", "peek": "Plastic",
    "metal": "Metal", "c-5": "Metal", "steel": "Metal", "magnesium": "Metal",
    "aluminium": "Metal", "solid gold": "Metal",
    "titanium": "Titanium",
}

# Colour families, most specific first. A colour takes the family of its
# earliest keyword ("Black on Gold" -> Black); clear only if nothing else fits.
COLOUR_FAMILIES = {
    "Gold": ["rose gold", "gold", "copper", "brass", "champagne"],
    "Tortoise": ["havana", "tortoise", "cocobolo", "mahogany", "horn", "dtb", "tuscany",
                 "amber", "honey", "espresso", "sepia"],
    "Black": ["black", "coal", "carbon", "onyx"],
    "Silver": ["silver", "gunmetal", "pewter", "steel", "chrome", "palladium", "titanium"],
    "Grey": ["grey", "gray", "smoke", "shadow", "cement", "lead", "stonewash"],
    "Blue": ["blue", "navy", "midnight", "abyss", "denim", "ink", "indigo", "teal"],
    "Brown": ["brown", "sand", "beige", "bark", "olivewood", "ginger", "mastic", "sencha",
              "bronze", "taupe"],
    "Green": ["green", "olive", "jade", "fern", "military", "camo"],
    "Red / Pink": ["red", "pink", "rose", "fuchsia", "bordeaux", "grenache", "berry",
                   "aubergine", "violet", "purple", "burgundy", "cherry", "strawberry"],
    "White": ["white", "alabaster", "ivory", "opaline"],
}
CLEAR_WORDS = ["clear", "transparent", "crystal", "translucent", "ice"]

FIT_WORDS = {"narrow": "Narrow", "petite": "Narrow", "regular": "Medium", "standard": "Medium",
             "wide": "Wide", "generous": "Wide"}

# Frame width (2 x lens + bridge) cut-offs for products with no stated fit,
# chosen near the data's tertiles (121 / 125 / 128 mm quartiles).
NARROW_MAX, WIDE_MIN = 122, 128

COLUMNS = """
id INTEGER PRIMARY KEY, brand TEXT NOT NULL, model TEXT, name TEXT NOT NULL,
collection TEXT, colour_code TEXT, colour TEXT, colour_family TEXT, colours_available TEXT, colour_count INTEGER,
lens_width REAL, bridge REAL, temple REAL, lens_height REAL, frame_width REAL,
sizes_available TEXT, frame_type TEXT, material TEXT, material_family TEXT,
shape TEXT, shape_detail TEXT, gender TEXT, product_type TEXT, is_smart INTEGER,
blue_block INTEGER, clip_on INTEGER, price REAL, price_max REAL, price_full REAL,
currency TEXT, made_in TEXT, fit TEXT, fit_source TEXT,
weight_class TEXT, weight_source TEXT, nose_pad TEXT, activities TEXT, notes TEXT, link TEXT,
image_count INTEGER, thumbnail_path TEXT, description TEXT
"""


def clean_text(value: str | None) -> str | None:
    """Drop trademark signs and the replacement character, collapse spaces; '' -> None."""
    if value is None:
        return None
    value = re.sub(r"[™®©�]", "", str(value))
    value = re.sub(r"\s+", " ", value).strip()
    return value or None


def to_number(value: str | None) -> float | None:
    value = clean_text(value)
    if value is None:
        return None
    m = re.search(r"\d+(?:\.\d+)?", value.replace(",", ""))
    return float(m.group()) if m else None


def parse_price(value: str | None) -> tuple[float | None, float | None]:
    """'187.00' -> (187, 187); '465-493' -> (465, 493)."""
    nums = [float(n) for n in re.findall(r"\d+(?:\.\d+)?", (value or "").replace(",", ""))]
    if not nums:
        return None, None
    return min(nums), max(nums)


def parse_full_price(notes: str | None) -> float | None:
    m = re.search(r"full price\s*\$?(\d+(?:\.\d+)?)", notes or "", re.I)
    return float(m.group(1)) if m else None


def normalise_shape(value: str | None) -> str | None:
    value = clean_text(value)
    if value is None:
        return None
    return SHAPE_FAMILIES.get(value.lower(), value.title())


def normalise_material(value: str | None) -> tuple[str | None, str | None]:
    """Return (cleaned material, material family)."""
    value = clean_text(value)
    if value is None:
        return None, None
    parts = [p.strip() for p in value.split("/") if p.strip()]
    cleaned = " / ".join(_title_material(p) for p in parts)
    families = {MATERIAL_FAMILIES.get(p.lower()) for p in parts if p.lower() != "combo"}
    families.discard(None)
    if len(parts) > 1 or value.lower() == "combo" or "buffalo horn" in value.lower():
        family = "Mixed" if len(families) != 1 else families.pop()
        if "buffalo horn" in value.lower():
            family = "Mixed"
    else:
        family = families.pop() if families else None
    return cleaned, family


def _title_material(part: str) -> str:
    special = {"o matter": "O Matter", "c-5": "C-5", "peek": "PEEK"}
    return special.get(part.lower(), part.title())


def normalise_gender(value: str | None) -> str | None:
    value = (clean_text(value) or "").lower()
    if not value:
        return None
    if value.startswith("unisex"):
        return "Unisex"
    return {"men": "Men", "women": "Women", "youth": "Youth"}.get(value, value.title())


def yes_no(value: str | None) -> int | None:
    value = (clean_text(value) or "").lower()
    return {"yes": 1, "no": 0}.get(value)


def colour_family(colour: str | None) -> str | None:
    low = (colour or "").lower()
    best = None
    for family, words in COLOUR_FAMILIES.items():
        for w in words:
            m = re.search(r"\b" + re.escape(w), low)
            if m and (best is None or m.start() < best[0]):
                best = (m.start(), family)
    if best:
        return best[1]
    return "Clear" if any(w in low for w in CLEAR_WORDS) else None


def stated_fit(notes: str | None) -> str | None:
    m = re.search(r"\bfit:\s*([A-Za-z]+)", notes or "", re.I)
    return FIT_WORDS.get(m.group(1).lower()) if m else None


def derived_fit(frame_width: float | None) -> str | None:
    if frame_width is None:
        return None
    if frame_width <= NARROW_MAX:
        return "Narrow"
    if frame_width >= WIDE_MIN:
        return "Wide"
    return "Medium"


LIGHT_MATERIALS = {"o matter", "peek", "nylon", "titanium"}
HEAVY_WORDS = ("buffalo horn", "solid gold")
NOSE_PADS = [  # (pattern in the notes or name, value), first match wins
    (r"bridge/nosepad:\s*adjustable", "Adjustable nose pads"),
    (r"bridge/nosepad:\s*high bridge|\bhigh bridge", "High bridge fit"),
    (r"bridge/nosepad:\s*low bridge|low bridge fit", "Low bridge fit"),
    (r"bridge/nosepad:\s*universal|universal fit", "Universal fit"),
    (r"keyhole bridge", "Keyhole bridge"),
    (r"saddle bridge", "Saddle bridge"),
    (r"double bridge", "Double bridge"),
]
ACTIVITIES = ("Everyday", "Sport", "Screen work", "Driving", "Smart audio and camera")


def weight_class(material: str | None, family: str | None, frame_type: str | None,
                 notes: str | None) -> tuple[str | None, str | None]:
    """(Light / Standard / Heavier, where that came from).

    The source has no weights in grams, so this is a class: the brand's own
    word "lightweight" when it uses one, otherwise an estimate from the
    material (titanium, PEEK, O Matter, nylon and rimless frames are light;
    horn and solid gold are heavier).
    """
    if re.search(r"lightweight|feather", notes or "", re.I):
        return "Light", "brand notes"
    mat = (material or "").lower()
    if not mat:
        return None, None
    if any(w in mat for w in HEAVY_WORDS):
        return "Heavier", "material"
    parts = {p.strip() for p in mat.split("/")}
    if parts <= LIGHT_MATERIALS or (frame_type or "").lower() == "rimless":
        return "Light", "material"
    return "Standard", "material"


def nose_pad(notes: str | None, name: str | None) -> str | None:
    """Nose-pad / bridge type as the brand describes it, or None when it does not."""
    text = f"{notes or ''} {name or ''}"
    for pattern, value in NOSE_PADS:
        if re.search(pattern, text, re.I):
            return value
    return None


def activities(collection: str | None, blue_block: int | None, clip_on: int | None,
               is_smart: int) -> str:
    """Suited activities from the brand's facts, as a comma-separated list."""
    out = ["Sport"] if "sport" in (collection or "").lower() else ["Everyday"]
    if blue_block:
        out.append("Screen work")
    if clip_on:
        out.append("Driving")
    if is_smart:
        out.append("Smart audio and camera")
    return ", ".join(out)


def _fmt(n: float | None) -> str:
    return "" if n is None else (f"{n:g}")


def describe(f: dict) -> str:
    """One plain paragraph about a frame, using only its cleaned fields."""
    parts = []
    who = {"Men": "for men", "Women": "for women", "Youth": "for youth"}.get(f["gender"] or "", "")
    kind = "smart (AI) glasses frame" if f["is_smart"] else "optical frame"
    shape = (f["shape"] or "").lower()
    head = f"{f['name']} by {f['brand']}"
    if f["model"]:
        head += f" (model {f['model']})"
    lead = " ".join(x for x in ["unisex" if f["gender"] == "Unisex" else "", shape, kind] if x)
    article = "an" if lead[0] in "aeio" else "a"
    parts.append(f"{head} is {article} {lead}{' ' + who if who else ''}.")
    if f["material"]:
        mat = f"It is made of {f['material']}"
        if f["frame_type"]:
            mat += f" with a {f['frame_type'].lower()} design"
        parts.append(mat + ".")
    if f["weight_class"] == "Light":
        parts.append("A lightweight frame." if f["weight_source"] == "brand notes"
                     else "The material is known for being lightweight and durable.")
    elif f["weight_class"] == "Heavier":
        parts.append("A heavier, more substantial frame.")
    if f["nose_pad"]:
        parts.append(f"Nose pads / bridge: {f['nose_pad'].lower()}.")
    if f["colour"]:
        family = f["colour_family"]
        family = {"Tortoise": "tortoiseshell", "Red / Pink": "red or pink"}.get(family, (family or "").lower())
        parts.append(f"Shown in {f['colour']}" + (f" ({family})." if family else "."))
    if f["lens_width"]:
        dims = f"{_fmt(f['lens_width'])}-{_fmt(f['bridge'])}-{_fmt(f['temple'])}".strip("-")
        txt = f"Measurements {dims} mm (lens-bridge-temple)"
        if f["lens_height"]:
            txt += f", lens height {_fmt(f['lens_height'])} mm"
        parts.append(txt + ".")
    if f["fit"]:
        parts.append(f"{f['fit']} fit, suited to a {f['fit'].lower()} face.")
    if f["price"] is not None:
        price = f"Priced at ${f['price']:.0f}"
        if f["price_max"] and f["price_max"] > f["price"]:
            price += f" to ${f['price_max']:.0f} depending on colour"
        if f["price_full"]:
            price += f", on sale from ${f['price_full']:.0f}"
        parts.append(price + ".")
    if f["colour_count"] and f["colour_count"] > 1:
        parts.append(f"Available in {f['colour_count']} colours.")
    if f["collection"]:
        parts.append(f"Part of the {f['collection']} collection.")
        if "sport" in f["collection"].lower():
            parts.append("Designed for sport and an active lifestyle.")
    if f["activities"]:
        parts.append(f"Suited to: {f['activities'].lower()}.")
    if f["made_in"]:
        parts.append(f"Made in {f['made_in']}.")
    if f["blue_block"]:
        parts.append("Comes with blue light blocking lenses.")
    if f["clip_on"]:
        parts.append("Includes a sun clip-on.")
    if f["notes"]:
        extra = [s.strip() for s in f["notes"].split(";")
                 if s.strip() and not re.match(r"(frame )?fit:|dimensions shown|hinge distance|"
                                               r"sale price|full price|overall width", s.strip(), re.I)]
        if extra:
            parts.append(" ".join(e.rstrip(".") + "." for e in extra))
    return " ".join(parts)


def clean_row(r: dict) -> dict:
    """One ``products`` row (raw CSV text, original headers) as one ``frames`` row."""
    notes = clean_text(r.get("Fit / Notes"))
    lens, bridge = to_number(r.get("Lens")), to_number(r.get("Bridge"))
    frame_width = 2 * lens + bridge if lens and bridge else None
    price, price_max = parse_price(r.get("Price"))
    material, family = normalise_material(r.get("Material"))
    fit = stated_fit(notes)
    product_type = clean_text(r.get("Product Type"))
    f = {
        "id": int(r["raw_id"]), "brand": clean_text(r["Brand"]),
        "model": clean_text(r.get("Model Number")),
        "name": clean_text(r.get("Product Name")) or clean_text(r.get("Model Number")),
        "collection": clean_text(r.get("Collection")),
        "colour_code": clean_text(r.get("Colour Code")),
        "colour": clean_text(r.get("Colour Shown")),
        "colour_family": colour_family(clean_text(r.get("Colour Shown"))),
        "colours_available": clean_text(r.get("Colours Available")),
        "colour_count": int(to_number(r.get("No. of Colours")) or 0) or None,
        "lens_width": lens, "bridge": bridge, "temple": to_number(r.get("Temple")),
        "lens_height": to_number(r.get("Lens Height")), "frame_width": frame_width,
        "sizes_available": clean_text(r.get("Sizes Available")),
        "frame_type": clean_text(r.get("Frame Type")),
        "material": material, "material_family": family,
        "shape": normalise_shape(r.get("Shape")), "shape_detail": clean_text(r.get("Shape")),
        "gender": normalise_gender(r.get("Gender")),
        "product_type": product_type,
        "is_smart": int("ai glasses" in (product_type or "").lower()),
        "blue_block": yes_no(r.get("Blue Block Lenses")),
        "clip_on": yes_no(r.get("Clip-On Included")),
        "price": price, "price_max": price_max, "price_full": parse_full_price(notes),
        "currency": "USD", "made_in": clean_text(r.get("Made In")),
        "fit": fit or derived_fit(frame_width),
        "fit_source": "brand" if fit else ("frame width" if frame_width else None),
        "notes": notes, "link": clean_text(r.get("Link")),
        "image_count": int(r.get("image_count") or 0),
        "thumbnail_path": r.get("thumbnail_path"),
    }
    f["weight_class"], f["weight_source"] = weight_class(
        material, family, f["frame_type"], notes)
    f["nose_pad"] = nose_pad(notes, f["name"])
    f["activities"] = activities(f["collection"], f["blue_block"], f["clip_on"], f["is_smart"])
    f["description"] = describe(f)
    return f


def is_video(path: Path) -> bool:
    """A few downloaded "images" are really MP4 videos named .jpg (they start with 'ftyp')."""
    try:
        with open(path, "rb") as f:
            return f.read(12)[4:8] == b"ftyp"
    except OSError:
        return False


def video_images(conn: sqlite3.Connection, root: Path = PROJECT_ROOT) -> set[str]:
    """image_path values in product_images that are videos, not pictures."""
    paths = [r[0] for r in conn.execute("SELECT image_path FROM product_images")]
    return {p for p in paths if is_video(root / p)}


def build_frames(db_path: Path = DEFAULT_DB) -> int:
    """(Re)create ``frames`` from ``products``. Returns the row count.

    A thumbnail that is really a video is replaced by the product's next picture.
    """
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        videos = video_images(conn)
        rows = []
        for r in conn.execute(f"SELECT * FROM {PRODUCTS_TABLE} ORDER BY raw_id"):
            r = dict(r)
            if r.get("thumbnail_path") in videos:
                pics = [p[0] for p in conn.execute(
                    "SELECT image_path FROM product_images WHERE raw_id = ? "
                    "ORDER BY is_shown_colour DESC, variant, view", (r["raw_id"],))
                    if p[0] not in videos]
                r["thumbnail_path"] = pics[0] if pics else None
            rows.append(clean_row(r))
        conn.execute(f"DROP TABLE IF EXISTS {FRAMES_TABLE}")
        conn.execute(f"CREATE TABLE {FRAMES_TABLE} ({COLUMNS})")
        if rows:
            cols = list(rows[0])
            conn.executemany(
                f"INSERT INTO {FRAMES_TABLE} ({', '.join(cols)}) "
                f"VALUES ({', '.join('?' for _ in cols)})",
                [tuple(r[c] for c in cols) for r in rows])
        from optifit.data.preferred_images import apply_to_frames

        apply_to_frames(conn)  # keep the front photo picked by optifit-preferred-images
        for col in ("brand", "shape", "material_family", "gender", "price", "model", "colour_family",
                "weight_class", "nose_pad", "lens_width", "bridge", "temple"):
            conn.execute(f"CREATE INDEX idx_frames_{col} ON {FRAMES_TABLE}({col})")
    conn.close()
    return len(rows)


def main() -> None:
    parser = argparse.ArgumentParser(description="Clean products into the frames table.")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB, help="SQLite database file")
    args = parser.parse_args()
    n = build_frames(args.db)
    print(f"Built '{FRAMES_TABLE}': {n} cleaned frames.")


if __name__ == "__main__":
    main()
