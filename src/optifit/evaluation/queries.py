"""The labelled query set: ``uv run optifit-make-queries``.

Writes ``data/eval/search_queries.csv``. Every query comes with machine-readable
relevance *criteria* (JSON), and a frame is relevant when it meets all of
them. Labels are therefore computed from the catalogue's facts for **every**
frame (no pooling, no unjudged results), and they can be re-checked by hand
(``optifit-search-eval --sample`` writes a blind sheet for that).

How the queries are made (deterministic, ``--seed``):

1. A *seed frame* is drawn at random from the catalogue and 2 to 4 of its
   attributes are picked (shape, material, colour, gender, price, brand, use,
   weight, fit, nose pads). Drawing from real frames keeps the combinations
   realistic and guarantees the query has answers.
2. The attributes are written as words, from one of two vocabularies:

   * ``PLAIN`` - the words a shopper would most likely type, which are also
     the words the OptiFit query parser knows ("round", "titanium", "for
     women", "under $300");
   * ``PARA``  - paraphrases chosen on purpose to be **outside** the parser's
     word lists ("Lennon-style", "Ti", "for my wife", "for running",
     "barely there on the nose"). These test whether the semantic part of
     the search carries the meaning when the rules do not.

3. The criteria are the seed's attribute *values* (not the words), so a
   paraphrase is judged by the same facts as the plain wording.
4. A query is kept only if at least 5 different models are relevant (so a
   perfect system can reach P@5 = 1), except known-item queries, which have
   one right model by design.

Categories: ``attribute`` (plain words), ``paraphrase`` (outside the parser),
``fit`` (face size, nose bridge, weight), ``conversational`` (long sentences
mixing both vocabularies) and ``known_item`` (a model number or name).

The query wording was written by the project team with help from Claude after
the parser existed; the ``parser_coverage`` column (share of a query's
criteria the parser turns into filters) makes that visible, and the results
are reported separately for queries the parser fully understands and those
it does not.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import random
import re
import sqlite3
from pathlib import Path

from optifit.data.load_raw import DEFAULT_DB, PROJECT_ROOT
from optifit.search.query import COLOURS, normalise_model, parse_query

QUERIES_FILE = PROJECT_ROOT / "data" / "eval" / "search_queries.csv"
MIN_RELEVANT_MODELS = 5
TARGETS = {"attribute": 40, "paraphrase": 40, "fit": 35, "conversational": 35,
           "known_item": 20}

# ---------------------------------------------------------------- vocabulary
SHAPE_PLAIN = {"Round": ["round"], "Square": ["square"], "Rectangle": ["rectangular", "rectangle"],
               "Oval": ["oval"], "Cat Eye": ["cat eye", "cat-eye"], "Aviator": ["aviator"],
               "Panto": ["panto"], "Irregular": ["geometric"]}
# Paraphrases: a word can stand for more than one shape family (criteria = the list).
SHAPE_PARA = {"Round": [("Lennon-style", ["Round"]), ("O-shaped", ["Round", "Panto"])],
              "Square": [("boxy", ["Square", "Rectangle"]), ("angular chunky", ["Square"])],
              "Rectangle": [("oblong", ["Rectangle"]), ("slim horizontal", ["Rectangle"]),
                            ("boxy", ["Square", "Rectangle"])],
              "Oval": [("egg-shaped", ["Oval"]), ("softly elliptical", ["Oval"])],
              "Cat Eye": [("upswept retro", ["Cat Eye"]), ("winged vintage", ["Cat Eye"])],
              "Aviator": [("teardrop", ["Aviator"]), ("Top Gun style", ["Aviator"])],
              "Panto": [("keyhole retro round", ["Panto", "Round"])]}
MATERIAL_PLAIN = {"Titanium": ["titanium"], "Acetate": ["acetate"], "Metal": ["metal"],
                  "Plastic": ["plastic"]}
MATERIAL_PARA = {"Titanium": ["Ti", "aerospace-alloy"], "Acetate": ["cellulose", "hand-polished"],
                 "Metal": ["metallic", "stainless"], "Plastic": ["polymer", "injection-moulded"]}
COLOUR_PLAIN = {"Black": ["black"], "Tortoise": ["tortoise"], "Gold": ["gold"],
                "Silver": ["silver"], "Grey": ["grey"], "Blue": ["blue"], "Brown": ["brown"],
                "Green": ["green"], "Red / Pink": ["red", "pink"], "Clear": ["clear"]}
COLOUR_PARA = {"Black": ["jet", "onyx", "ebony"], "Tortoise": ["turtle-shell", "mottled amber"],
               "Gold": ["brass-toned", "champagne"], "Silver": ["pewter", "platinum-toned"],
               "Grey": ["charcoal", "slate"], "Blue": ["indigo", "cobalt"],
               "Brown": ["chocolate", "espresso"], "Green": ["khaki", "forest"],
               "Red / Pink": ["crimson", "rose", "wine-coloured"], "Clear": ["see-through", "translucent"]}
GENDER_PLAIN = {"Women": ["for women", "women's"], "Men": ["for men", "men's"]}
GENDER_PARA = {"Women": ["for my wife", "for my mum", "feminine"],
               "Men": ["for my husband", "for my dad", "masculine"]}
USE_PLAIN = {"Sport": ["sport"], "Screen work": ["blue light"], "Smart audio and camera": ["smart"]}
USE_PARA = {"Sport": ["for running", "for cycling", "for the gym", "for golf"],
            "Screen work": ["for long hours at the computer", "for gaming", "for office screen time"],
            "Smart audio and camera": ["with built-in speakers", "with open-ear audio"]}
WEIGHT_PLAIN = {"Light": ["lightweight"]}
WEIGHT_PARA = {"Light": ["featherlight", "barely there on the nose", "so light I forget I'm wearing them"]}
FIT_PLAIN = {"Narrow": ["for a narrow face", "for a small face", "for a petite face"],
             "Wide": ["for a wide face", "for a big head", "for a broad face"],
             "Medium": ["for an average face", "medium fit"]}
FIT_PARA = {"Narrow": ["my face is on the small side", "I have a slim, small-boned face",
                        "my temples are close together", "most frames slide off, my face is tiny"],
            "Wide": ["my head is quite large", "standard frames always pinch my temples",
                     "I need extra-wide frames", "frames always feel tight on the sides of my head"],
            "Medium": ["regular-sized face", "my face is a normal width", "standard-sized head",
                       "nothing unusual about my face size"]}
NOSE = {"Low bridge fit": ["low nose bridge", "glasses keep sliding down my low bridge",
                           "Asian fit, low bridge"],
        "High bridge fit": ["high nose bridge", "for a prominent nose bridge"],
        "Adjustable nose pads": ["adjustable nose pads", "with nose pads I can adjust"]}
BUDGET_PARA = ["budget", "affordable", "cheap"]
LUXURY_PARA = ["luxury", "high-end", "premium designer"]
LEADS = ["", "", "looking for ", "I want ", "show me ", "need "]
NOUNS = ["glasses", "frames", "eyeglasses", "specs", "optical frames"]


def load_frames(db_path: Path = DEFAULT_DB) -> list[dict]:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in conn.execute("SELECT * FROM frames ORDER BY id")]
    finally:
        conn.close()


# ------------------------------------------------------------------ relevance
def _acts(f: dict) -> set[str]:
    return set((f.get("activities") or "").split(", ")) - {""}


def list_price(f: dict) -> float | None:
    """The catalogue (list) price: the full price when the frame is on sale.

    Labels judge price on the list price, not on a temporary discount (the
    hand check showed a shopper does not count "$118, was $236" as a $118 frame).
    """
    if f.get("price_full"):
        return f["price_full"]
    m = re.search(r"was \$\s*([\d,.]+)", f.get("notes") or "")
    if m:
        return float(m.group(1).replace(",", ""))
    return f.get("price")


def colour_matches(f: dict, families: list[str]) -> bool:
    """The colour family, or a family named anywhere in a two-tone colour ("Black On Gold")."""
    if f.get("colour_family") in families:
        return True
    name = (f.get("colour") or "").lower()
    return any(re.search(COLOURS[c], name) for c in families if c in COLOURS)


def criterion_met(f: dict, key: str, value) -> bool:
    if key == "colour_family":
        return colour_matches(f, value)
    if key in ("brand", "shape", "material_family", "fit", "weight_class", "nose_pad"):
        return f.get(key) in value
    if key == "gender":
        return f.get("gender") in value
    if key == "price_max":
        p = list_price(f)
        return p is not None and p <= value
    if key == "price_min":
        p = list_price(f)
        hi = max(p, f.get("price_max") or 0) if p is not None else None
        return hi is not None and hi >= value
    if key == "activities":
        return set(value) <= _acts(f)
    if key == "model":
        return normalise_model(f.get("model") or "") in value
    raise KeyError(key)


def gain(f: dict, criteria: dict) -> float:
    """Share of the criteria the frame meets (1.0 = relevant)."""
    met = [criterion_met(f, k, v) for k, v in criteria.items()]
    return sum(met) / len(met) if met else 0.0


def relevant_ids(frames: list[dict], criteria: dict) -> set[int]:
    return {f["id"] for f in frames if gain(f, criteria) == 1.0}


def relevant_models(frames: list[dict], criteria: dict) -> int:
    return len({(f["brand"], f["model"] or f["id"]) for f in frames if gain(f, criteria) == 1.0})


# ------------------------------------------------------------ parser coverage
def parser_coverage(query: str, criteria: dict) -> float:
    """Share of the criteria that the OptiFit parser turns into a filter (or model/colour hint)."""
    p = parse_query(query)
    got = {"brand": p.brand, "shape": p.shape, "material_family": p.material_family,
           "gender": p.gender, "fit": p.fit, "weight_class": p.weight_class,
           "colour_family": p.colour, "nose_pad": p.nose_pad, "activities": p.activities,
           "model": p.models}
    hits = 0
    for k, v in criteria.items():
        if k == "price_max":
            hits += p.price_max is not None
        elif k == "price_min":
            hits += p.price_min is not None
        elif k == "activities":
            hits += ("Screen work" in v and p.blue_block) or ("Smart audio and camera" in v and p.smart) \
                or bool(set(p.activities) & set(v))
        else:
            hits += bool(set(got.get(k) or []) & set(v))
    return round(hits / len(criteria), 2) if criteria else 0.0


# ------------------------------------------------------------------ generator
class Generator:
    def __init__(self, frames: list[dict], seed: int):
        self.frames = frames
        self.rng = random.Random(seed)
        prices = sorted(f["price"] for f in frames if f["price"] is not None)
        self.p25 = round(prices[len(prices) // 4], -1)
        self.p75 = round(prices[3 * len(prices) // 4], -1)

    def pick(self, seq):
        return self.rng.choice(seq)

    def seed_frame(self, need=()):
        pool = [f for f in self.frames if all(f.get(k) for k in need)]
        return self.pick(pool)

    # Each slot returns (words, {criterion: value}) or None when the seed lacks it.
    def slot(self, f: dict, kind: str, para: bool):
        r = self.rng
        if kind == "shape" and f["shape"] in SHAPE_PLAIN:
            if para and f["shape"] in SHAPE_PARA:
                w, shapes = self.pick(SHAPE_PARA[f["shape"]])
                return w, {"shape": shapes}
            return self.pick(SHAPE_PLAIN[f["shape"]]), {"shape": [f["shape"]]}
        if kind == "material" and f["material_family"] in MATERIAL_PLAIN:
            lex = MATERIAL_PARA if para else MATERIAL_PLAIN
            fams = [f["material_family"]]
            if f["material_family"] == "Titanium" and not para and r.random() < 0.5:
                return "metal", {"material_family": ["Metal", "Titanium"]}
            word = self.pick(lex[f["material_family"]])
            if word == "polymer":  # acetate is a polymer too (hand check, v2 labels)
                fams = ["Acetate", "Plastic"]
            return word, {"material_family": fams}
        if kind == "colour" and f["colour_family"] in COLOUR_PLAIN:
            lex = COLOUR_PARA if para else COLOUR_PLAIN
            return self.pick(lex[f["colour_family"]]), {"colour_family": [f["colour_family"]]}
        if kind == "gender" and f["gender"] in ("Women", "Men"):
            lex = GENDER_PARA if para else GENDER_PLAIN
            return self.pick(lex[f["gender"]]), {"gender": [f["gender"], "Unisex"]}
        if kind == "price" and f["price"]:
            if para:
                if f["price"] <= self.p25:
                    return self.pick(BUDGET_PARA), {"price_max": self.p25}
                if f["price"] >= self.p75:
                    return self.pick(LUXURY_PARA), {"price_min": self.p75}
                return None
            cap = int(math.ceil(f["price"] / 50.0) * 50)
            return self.pick([f"under ${cap}", f"below ${cap}", f"less than ${cap}"]), {"price_max": cap}
        if kind == "brand":
            return f["brand"], {"brand": [f["brand"]]}
        if kind == "use":
            acts = _acts(f) & set(USE_PLAIN)
            if not acts:
                return None
            a = self.pick(sorted(acts))
            lex = USE_PARA if para else USE_PLAIN
            return self.pick(lex[a]), {"activities": [a]}
        if kind == "weight" and f["weight_class"] == "Light":
            lex = WEIGHT_PARA if para else WEIGHT_PLAIN
            return self.pick(lex["Light"]), {"weight_class": ["Light"]}
        if kind == "fit" and f["fit"]:
            lex = FIT_PARA if para else FIT_PLAIN
            return self.pick(lex[f["fit"]]), {"fit": [f["fit"]]}
        if kind == "nose" and f["nose_pad"] in NOSE:
            return self.pick(NOSE[f["nose_pad"]]), {"nose_pad": [f["nose_pad"]]}
        return None

    def compose(self, f, kinds, para_prob):
        parts, crit = {}, {}
        for k in kinds:
            s = self.slot(f, k, self.rng.random() < para_prob)
            if s is None:
                return None
            parts[k], c = s
            crit.update(c)
        return parts, crit

    @staticmethod
    def render(parts: dict, noun: str, lead: str = "") -> str:
        """Adjectives before the noun, "for/with/under" phrases after it, clauses last."""
        before, after, clauses = [], [], []
        for k in ("price", "gender", "weight", "brand", "colour", "material", "shape", "use"):
            v = parts.get(k)
            if not v:
                continue
            if v.startswith(("for ", "with ", "under ", "below ", "less than ")):
                after.append(v)
            elif " " in v and k in ("weight", "use"):
                clauses.append(v)
            else:
                before.append(v)
        for k in ("fit", "nose"):
            v = parts.get(k)
            if v:
                (after if v.startswith(("for ", "with ")) else clauses).append(v)
        text = " ".join(before + [noun] + after)
        return (lead + text + "".join(", " + c for c in clauses)).strip()

    def make(self, category: str):
        r = self.rng
        f = self.seed_frame()
        if category == "attribute":
            kinds = r.sample(["shape", "material", "colour", "gender", "price", "brand"], r.choice([2, 2, 3]))
            out = self.compose(f, kinds, para_prob=0.0)
            if out:
                return self.render(out[0], self.pick(NOUNS), self.pick(LEADS)), out[1]
        elif category == "paraphrase":
            kinds = r.sample(["shape", "material", "colour", "gender", "price", "use", "weight"],
                             r.choice([2, 2, 3]))
            out = self.compose(f, kinds, para_prob=1.0)
            if out:
                return self.render(out[0], self.pick(NOUNS), self.pick(LEADS)), out[1]
        elif category == "fit":
            extra = r.choice([[], ["nose"], ["weight"], ["shape"], ["gender"]])
            kinds = r.choice([["fit"], ["fit"], ["nose"]]) + extra
            kinds = list(dict.fromkeys(kinds))
            out = self.compose(f, kinds, para_prob=0.4)
            if out:
                return self.render(out[0], self.pick(NOUNS), self.pick(LEADS)), out[1]
        elif category == "conversational":
            kinds = r.sample(["shape", "material", "colour", "gender", "price", "use", "weight", "fit"],
                             r.choice([3, 3, 4]))
            out = self.compose(f, kinds, para_prob=0.5)
            if out:
                parts, crit = out
                lead = self.pick(["I'm after some ", "Hi, I need new ", "Can you find me ",
                                  "Looking for ", "My optician said I should get "])
                return self.render(parts, self.pick(NOUNS), lead), crit
        elif category == "known_item":
            f = self.seed_frame(need=("model",))
            key = normalise_model(f["model"])
            form = r.random()
            if form < 0.4:
                q = f"{f['brand']} {f['model']}"
            elif form < 0.7:
                q = f["model"].lower()
            else:
                q = f"{f['brand']} {f['name']}"
                same = {normalise_model(g["model"]) for g in self.frames
                        if g["brand"] == f["brand"] and g["name"] == f["name"] and g["model"]}
                return q, {"model": sorted(same)}
            return q, {"model": [key]}
        return None


def generate(frames: list[dict], seed: int = 7102, targets: dict = TARGETS) -> list[dict]:
    g = Generator(frames, seed)
    rows, seen = [], set()
    for category, n in targets.items():
        made, tries = 0, 0
        while made < n and tries < 20000:
            tries += 1
            out = g.make(category)
            if not out:
                continue
            query, crit = out
            query = re.sub(r"\s+", " ", query).replace(" ,", ",").strip()
            if query.lower() in seen:
                continue
            n_models = relevant_models(frames, crit)
            if category == "known_item":
                if n_models != 1 and not (1 <= n_models <= 3):
                    continue
            elif n_models < MIN_RELEVANT_MODELS:
                continue
            seen.add(query.lower())
            made += 1
            rows.append({"qid": f"{category[:3].upper()}{made:03d}", "category": category,
                         "query": query, "criteria": json.dumps(crit, sort_keys=True),
                         "n_relevant_frames": len(relevant_ids(frames, crit)),
                         "n_relevant_models": n_models,
                         "parser_coverage": parser_coverage(query, crit)})
    return rows


def save(rows: list[dict], path: Path = QUERIES_FILE) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def load_queries(path: Path = QUERIES_FILE) -> list[dict]:
    with open(path, newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    for r in rows:
        r["criteria"] = json.loads(r["criteria"])
        r["parser_coverage"] = float(r["parser_coverage"])
    return rows


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--db", type=Path, default=DEFAULT_DB)
    ap.add_argument("--out", type=Path, default=QUERIES_FILE)
    ap.add_argument("--seed", type=int, default=7102)
    args = ap.parse_args()
    rows = generate(load_frames(args.db), args.seed)
    save(rows, args.out)
    by = {}
    for r in rows:
        by[r["category"]] = by.get(r["category"], 0) + 1
    print(f"Wrote {len(rows)} queries to {args.out}: {by}")


if __name__ == "__main__":
    main()
