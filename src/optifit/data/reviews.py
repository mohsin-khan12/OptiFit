"""Step 5 of data preparation: the ``reviews`` table, seeded with sample reviews.

The source data has no reviews, so the website starts with realistic sample
reviews (``is_sample = 1``) written from each frame's cleaned facts: its
material (weight), fit, colour, shape, price, collection and so on. They give
the semantic search review text to work with ("light enough to forget",
"slides down my nose"). Reviews posted on the website are stored with
``is_sample = 0``. Seeding is deterministic, so a rebuild gives the same
reviews. Re-running drops the sample reviews but keeps posted ones.

Usage::

    uv run optifit-seed-reviews
"""

from __future__ import annotations

import argparse
import random
import re
import sqlite3
from datetime import date, timedelta
from pathlib import Path

from optifit.data.clean import FRAMES_TABLE
from optifit.data.load_raw import DEFAULT_DB

REVIEWS_TABLE = "reviews"
SEED = 7102

SCHEMA = f"""
CREATE TABLE IF NOT EXISTS {REVIEWS_TABLE} (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    product_id INTEGER NOT NULL REFERENCES {FRAMES_TABLE}(id),
    author TEXT NOT NULL,
    rating INTEGER NOT NULL CHECK (rating BETWEEN 1 AND 5),
    title TEXT,
    body TEXT NOT NULL,
    face_width TEXT CHECK (face_width IN ('Narrow', 'Medium', 'Wide') OR face_width IS NULL),
    created_at TEXT NOT NULL,
    is_sample INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_reviews_product ON {REVIEWS_TABLE}(product_id);
"""

FIRST_NAMES = [
    "Layla", "Omar", "Priya", "James", "Sofia", "Wei", "Fatima", "Lucas", "Aisha", "Daniel",
    "Mei", "Yusuf", "Hannah", "Carlos", "Noor", "Ethan", "Amara", "Kenji", "Zara", "Mateo",
    "Chloe", "Ravi", "Leila", "Tom", "Ines", "Hamza", "Grace", "Arjun", "Maya", "Felix",
    "Sara", "Ali", "Emma", "Diego", "Hana", "Rohan", "Olivia", "Karim", "Ana", "Ben",
]
INITIALS = "ABCDEFGHIJKLMNOPRSTVWZ"

TITLES = {
    5: ["Love these", "My new everyday pair", "Perfect fit", "Worth every penny", "Exactly what I wanted",
        "Beautiful frames", "So comfortable"],
    4: ["Really good", "Very happy overall", "Great frames, small niggle", "Nice and comfortable",
        "Good choice"],
    3: ["Decent but not perfect", "Mixed feelings", "Okay for the price", "Fine, not amazing"],
    2: ["Not for me", "Disappointed", "Fit was off"],
    1: ["Returned them", "Would not buy again"],
}


def _weight(f: dict, good: bool) -> list[str]:
    fam, mat = f["material_family"], (f["material"] or "").lower()
    if fam == "Titanium" or mat in ("peek", "o matter"):
        return (["Incredibly light, I forget I am wearing them.",
                 "So lightweight that I can wear them all day without any pressure marks.",
                 "Feather light and they still feel sturdy."] if good else
                ["Very light, but they feel a little flimsy in the hand."])
    if fam == "Acetate":
        return (["The acetate feels thick and premium, solid without being heavy.",
                 "Lovely chunky acetate with a polished finish."] if good else
                ["They are heavier than I expected and slide down my nose on hot days.",
                 "A bit heavy on the nose after a few hours."])
    if fam == "Metal":
        return (["Slim metal frame that feels refined and light on the face.",
                 "The adjustable nose pads make them sit perfectly."] if good else
                ["The nose pads dig in a little after a long day."])
    if fam == "Mixed":
        return (["The mix of materials looks really well made up close."] if good else
                ["The materials look great but the hinges feel stiff."])
    return []


def _fit(f: dict, face: str, good: bool) -> list[str]:
    fit = f["fit"]
    if not fit:
        return []
    if good and face == fit:
        return {"Narrow": ["Finally frames that do not look too big on my narrow face.",
                           "Great for a smaller, narrow face."],
                "Medium": ["True to size for my average-width face.",
                           "Fits my medium face perfectly, nothing pinches."],
                "Wide": ["At last a pair that is wide enough for my wide face and big head.",
                         "Roomy fit, great if you have a broad face."]}[fit]
    if not good and face != fit:
        return {"Narrow": ["Too narrow for me, they pinch at the temples."],
                "Medium": ["The fit was not quite right for my face."],
                "Wide": ["Too wide for my face, they keep slipping."]}[fit]
    return ["The size was as described."]


def _shape(f: dict, good: bool) -> list[str]:
    s = f["shape"]
    lines = {
        "Round": ["The round shape softens my angular features.",
                  "Classic round frames with a vintage, intellectual look."],
        "Square": ["Sharp square lines, they look professional at the office.",
                   "Bold square shape that gives my face more structure."],
        "Rectangle": ["Clean rectangular shape, smart and understated for work.",
                      "A timeless rectangle that goes with everything."],
        "Cat Eye": ["The cat-eye flick is subtle and very flattering.",
                    "Feminine cat eye shape, I get compliments all the time."],
        "Aviator": ["Classic aviator vibe, a little retro and very cool.",
                    "The pilot shape looks great with a beard."],
        "Panto": ["The panto shape is softly round and very elegant."],
        "Oval": ["Soft oval shape that is easy to wear every day."],
        "Pillow": ["The pillow shape is a nice in-between of round and square."],
        "Butterfly": ["The butterfly shape is glamorous without being too much."],
        "Irregular": ["Interesting geometric shape, it stands out in a good way."],
    }.get(s or "", [])
    if not good and lines:
        return [f"I like the {s.lower()} shape, but it was not as flattering on me as I hoped."]
    return lines


def _colour(f: dict, good: bool) -> list[str]:
    c = f["colour"]
    if not c:
        return []
    c = re.sub(r"^[A-Z]?\d+[A-Z]?\s+", "", c).lower()  # drop codes such as "F063 "
    return ([f"The {c} colour is even nicer in person.",
             f"{c[:1].upper() + c[1:]} looks rich and goes with everything I wear."] if good else
            [f"The {c} looked different in the photos."])


def _price(f: dict, good: bool) -> list[str]:
    p = f["price"]
    if p is None:
        return []
    if p < 220:
        return (["Great value for money, affordable and well made.",
                 "Cheap compared to other brands and the quality is good."] if good else
                ["Affordable, but you can tell where they saved money."])
    if p > 500:
        return (["Expensive, but the craftsmanship shows in every detail.",
                 "A luxury pair, pricey but worth it for daily wear."] if good else
                ["Far too expensive for what you get."])
    return (["Fair price for the quality."] if good else ["A bit overpriced."])


def _extras(f: dict, good: bool) -> list[str]:
    out = []
    coll = (f["collection"] or "").lower()
    if "sport" in coll:
        out += (["They stay put when I run, cycle and play padel.",
                 "Grippy and secure for sport, no bouncing at all."] if good else
                ["Sporty look, but they still move a bit during running."])
    if f["blue_block"]:
        out += ["The blue light lenses help a lot with long hours at the screen."]
    if f["clip_on"]:
        out += ["The sun clip-on is handy for driving."]
    if f["made_in"]:
        out += [f"You can feel the {f['made_in']} craftsmanship, especially the hinges."]
    if f["is_smart"]:
        out += (["The camera and speakers are surprisingly good and the battery lasts all day."]
                if good else ["The tech is fun but the arms are thick and heavy."])
    if f["frame_type"] == "Rimless":
        out += ["Rimless and minimal, almost invisible on the face."]
    if good:
        out += ["Comfortable for long days at the computer.",
                "The hinges feel strong and the temples sit nicely behind my ears.",
                "My optician said they are a good fit for progressive lenses."]
    else:
        out += ["The temples were too long and needed adjusting."]
    return out


def make_review(f: dict, rng: random.Random) -> dict:
    rating = rng.choices([5, 4, 3, 2, 1], weights=[45, 35, 12, 6, 2])[0]
    good = rating >= 4
    if f["fit"] and rng.random() < 0.6:
        face = f["fit"] if good else rng.choice([w for w in ("Narrow", "Medium", "Wide")
                                                  if w != f["fit"]])
    else:
        face = rng.choice(["Narrow", "Medium", "Wide"])
    pools = [_weight(f, good), _fit(f, face, good), _shape(f, good), _colour(f, good),
             _price(f, good), _extras(f, good)]
    pools = [p for p in pools if p]
    rng.shuffle(pools)
    sentences = [rng.choice(p) for p in pools[: rng.randint(2, 4)]]
    if rating == 3:
        sentences.append(rng.choice(["Overall fine, just not love.",
                                     "Good, but I expected more at this price."]))
    elif rating == 4 and rng.random() < 0.5:
        sentences.append("Only a small niggle, otherwise very happy.")
    return {
        "product_id": f["id"],
        "author": f"{rng.choice(FIRST_NAMES)} {rng.choice(INITIALS)}.",
        "rating": rating,
        "title": rng.choice(TITLES[rating]),
        "body": " ".join(sentences),
        "face_width": face,
        "created_at": (date(2025, 1, 1) + timedelta(days=rng.randint(0, 690))).isoformat(),
        "is_sample": 1,
    }


def create_table(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)


def seed_reviews(db_path: Path = DEFAULT_DB, seed: int = SEED) -> int:
    """Replace the sample reviews. Returns how many were written."""
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        create_table(conn)
        conn.execute(f"DELETE FROM {REVIEWS_TABLE} WHERE is_sample = 1")
        frames = [dict(r) for r in conn.execute(f"SELECT * FROM {FRAMES_TABLE} ORDER BY id")]
        reviews = []
        for f in frames:
            rng = random.Random(seed * 100_003 + f["id"])
            n = rng.choices([0, 1, 2, 3, 4, 5, 6], weights=[6, 14, 22, 24, 17, 10, 7])[0]
            reviews += [make_review(f, rng) for _ in range(n)]
        if reviews:
            cols = list(reviews[0])
            conn.executemany(
                f"INSERT INTO {REVIEWS_TABLE} ({', '.join(cols)}) "
                f"VALUES ({', '.join('?' for _ in cols)})",
                [tuple(r[c] for c in cols) for r in reviews])
    conn.close()
    return len(reviews)


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed sample reviews.")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB, help="SQLite database file")
    args = parser.parse_args()
    n = seed_reviews(args.db)
    print(f"Seeded {n} sample reviews into '{REVIEWS_TABLE}'.")


if __name__ == "__main__":
    main()
