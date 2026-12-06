"""Does OptiFit recommend frames that fit? ``uv run optifit-fit-eval``.

Fit is OptiFit's core claim, so it is checked in two parts and written to
``data/eval/fit_eval.md``:

**A. Are the fit labels right?** ``frames.fit`` (Narrow / Medium / Wide) is the
brand's stated fit for 769 frames (Oakley, Ray-Ban) and, for the other 461, a
rule on the frame width (2 x lens + bridge: <= 122 mm narrow, >= 128 mm wide).
On the 769 frames that have both, the width rule is compared with the
brand's own label (confusion matrix, accuracy, Cohen's kappa). This uses only
real catalogue data.

**B. Do the top results fit the shopper?** ``data/eval/fit_personas.csv``
holds synthetic shoppers: a face size (narrow / medium / wide), said either
in plain words ("for a narrow face") or in words the parser does not know
("my head is quite large"), plus up to two other wishes taken from a real
frame (shape, material, colour, gender, price ...). Each persona's top five
results are judged against three independent definitions of a good fit:

* ``label``  - the frame's ``fit`` column (what OptiFit filters on);
* ``brand``  - the brand's stated fit only (frames without one are left out,
  so this is precision over judged frames);
* ``width``  - the frame's physical width falls in the catalogue's third for
  that face size (lower third narrow, middle medium, upper wide). This needs
  no label at all.

plus ``wishes@5``, the share of results that meet the other wishes, so that
fit is not bought by ignoring the rest of the query. The catalogue base rate
(the share of all frames that fit) is what random picks would score.
"""

from __future__ import annotations

import argparse
import csv
import json
import random
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

from optifit.data.load_raw import DEFAULT_DB, PROJECT_ROOT
from optifit.evaluation.queries import (FIT_PARA, FIT_PLAIN, Generator, gain, load_frames,
                                        parser_coverage)
from optifit.evaluation.search_eval import BM25, K, bootstrap_ci, randomisation_test

PERSONAS = PROJECT_ROOT / "data" / "eval" / "fit_personas.csv"
REPORT = PROJECT_ROOT / "data" / "eval" / "fit_eval.md"
CLASSES = ["Narrow", "Medium", "Wide"]
NARROW_MAX, WIDE_MIN = 122, 128  # optifit.data.clean's rule


def derived(width):
    if width is None:
        return None
    return "Narrow" if width <= NARROW_MAX else "Wide" if width >= WIDE_MIN else "Medium"


def tercile_bands(frames: list[dict]) -> dict[str, tuple[float, float]]:
    w = np.array([f["frame_width"] for f in frames if f["frame_width"]])
    t1, t2 = np.percentile(w, [100 / 3, 200 / 3])
    return {"Narrow": (-np.inf, t1), "Medium": (t1, t2), "Wide": (t2, np.inf)}


def in_band(f: dict, band) -> bool:
    """Width in (lo, hi]; the narrow band is open below."""
    w = f.get("frame_width")
    return w is not None and band[0] < w <= band[1]


def kappa(a: list, b: list) -> float:
    n = len(a)
    po = sum(x == y for x, y in zip(a, b)) / n
    ca, cb = Counter(a), Counter(b)
    pe = sum(ca[c] * cb[c] for c in set(a) | set(b)) / n / n
    return (po - pe) / (1 - pe) if pe < 1 else 1.0


# ------------------------------------------------------------- part A
def label_validity(frames: list[dict]) -> str:
    rows = [f for f in frames if f["fit_source"] == "brand" and f["frame_width"]]
    gold = [f["fit"] for f in rows]
    pred = [derived(f["frame_width"]) for f in rows]
    acc = sum(g == p for g, p in zip(gold, pred)) / len(rows)
    out = [f"{len(rows)} frames carry the brand's own fit label and a frame width "
           f"({', '.join(f'{b} {n}' for b, n in Counter(f['brand'] for f in rows).most_common())}).\n",
           "Width rule (rows: brand's label, columns: what the width rule says):\n",
           "| Brand says \\ rule says | " + " | ".join(CLASSES) + " | Total |",
           "|---|" + "---|" * (len(CLASSES) + 1)]
    for g in CLASSES:
        cells = [sum(x == g and y == p for x, y in zip(gold, pred)) for p in CLASSES]
        out.append(f"| {g} | " + " | ".join(map(str, cells)) + f" | {sum(cells)} |")
    majority = Counter(gold).most_common(1)[0]
    out.append(f"\nAccuracy {acc:.1%} (always guessing the most common label, {majority[0]}, "
               f"scores {majority[1] / len(gold):.1%}); Cohen's kappa {kappa(gold, pred):.2f}.\n")
    out.append("Frame width (mm) by the brand's label:\n")
    out.append("| Brand's label | n | mean | 25th pct | median | 75th pct |")
    out.append("|---|---|---|---|---|---|")
    for g in CLASSES:
        w = np.array([f["frame_width"] for f in rows if f["fit"] == g])
        out.append(f"| {g} | {len(w)} | {w.mean():.1f} | {np.percentile(w, 25):.0f} | "
                   f"{np.median(w):.0f} | {np.percentile(w, 75):.0f} |")
    return "\n".join(out)


# ------------------------------------------------------------- part B
def make_personas(frames: list[dict], n_per_class: int = 40, seed: int = 7103) -> list[dict]:
    g = Generator(frames, seed)
    bands = tercile_bands(frames)
    rng = random.Random(seed)
    rows, seen = [], set()
    for c in CLASSES:
        pool = [f for f in frames if in_band(f, bands[c])]
        made = tries = 0
        while made < n_per_class and tries < 5000:
            tries += 1
            f = rng.choice(pool)
            para = made % 2 == 1
            phrase = rng.choice((FIT_PARA if para else FIT_PLAIN)[c])
            extra = rng.sample(["shape", "material", "colour", "gender", "price", "weight"],
                               rng.choice([0, 1, 1, 2]))
            out = g.compose(f, extra, para_prob=0.3)
            if out is None:
                continue
            parts, wishes = out
            parts["fit"] = phrase
            query = g.render(parts, rng.choice(["glasses", "frames", "eyeglasses"]),
                             rng.choice(["", "looking for ", "I need "]))
            if query.lower() in seen:
                continue
            ok = [h for h in frames if gain(h, wishes) == 1.0 and in_band(h, bands[c])] if wishes else pool
            if len({(h["brand"], h["model"]) for h in ok}) < K:
                continue
            seen.add(query.lower())
            made += 1
            rows.append({"pid": f"P{c[0]}{made:02d}", "face": c, "wording": "paraphrase" if para else "plain",
                         "query": query, "wishes": json.dumps(wishes, sort_keys=True),
                         "parser_reads_face": int(parser_coverage(query, {"fit": [c]}) == 1.0)})
    return rows


def save_personas(rows, path=PERSONAS):
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def load_personas(path=PERSONAS):
    with open(path, newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    for r in rows:
        r["wishes"] = json.loads(r["wishes"])
        r["parser_reads_face"] = int(r["parser_reads_face"])
    return rows


def judge(ids, frames_by_id, persona, bands) -> dict:
    c = persona["face"]
    top = [frames_by_id[i] for i in ids[:K]]
    brand_judged = [f for f in top if f["fit_source"] == "brand"]
    return {"label": sum(f["fit"] == c for f in top) / K,
            "width": sum(in_band(f, bands[c]) for f in top) / K,
            "brand": (sum(f["fit"] == c for f in brand_judged) / len(brand_judged)) if brand_judged else None,
            "brand_judged": len(brand_judged),
            "wishes": (sum(gain(f, persona["wishes"]) == 1.0 for f in top) / K) if persona["wishes"] else None,
            "both_width": sum(in_band(f, bands[c]) and gain(f, persona["wishes"]) == 1.0 for f in top) / K}


def persona_report(personas, frames, runs, bands) -> str:
    by_id = {f["id"]: f for f in frames}
    scores = {s: [judge(runs[s][p["pid"]], by_id, p, bands) for p in personas] for s in runs}
    out = [f"{len(personas)} personas ({', '.join(f'{c} {sum(p['face'] == c for p in personas)}' for c in CLASSES)}); "
           f"{sum(p['wording'] == 'paraphrase' for p in personas)} say their face size in words the parser does not know. "
           f"Width thirds of the catalogue: narrow <= {bands['Narrow'][1]:.0f} mm, medium "
           f"{bands['Medium'][0]:.0f}-{bands['Medium'][1]:.0f} mm, wide > {bands['Wide'][0]:.0f} mm.\n"]

    def mean(vals):
        return [x for x in vals if x is not None]

    out.append("| System | fit@5: label | fit@5: brand's label (judged only) | fit@5: width | wishes@5 | fits by width and meets wishes |")
    out.append("|---|---|---|---|---|---|")
    names = {"optifit": "OptiFit (hybrid)", "bm25": "Keyword baseline (BM25)"}
    for s in runs:
        sc = scores[s]
        cells = []
        for k in ("label", "brand", "width", "wishes", "both_width"):
            v = mean([x[k] for x in sc])
            lo, hi = bootstrap_ci(v)
            cells.append(f"{np.mean(v):.3f} [{lo:.2f}, {hi:.2f}]")
        out.append(f"| {names.get(s, s)} | " + " | ".join(cells) + " |")
    base = {k: np.mean([
        np.mean([(f["fit"] == p["face"]) if k == "label" else in_band(f, bands[p["face"]]) for f in frames])
        for p in personas]) for k in ("label", "width")}
    bj = [f for f in frames if f["fit_source"] == "brand"]
    base_brand = np.mean([np.mean([f["fit"] == p["face"] for f in bj]) for p in personas])
    out.append(f"| Random frame (catalogue base rate) | {base['label']:.3f} | {base_brand:.3f} | "
               f"{base['width']:.3f} | | |")

    a = [x["width"] for x in scores["optifit"]]
    b = [x["width"] for x in scores["bm25"]]
    d = np.array(a) - np.array(b)
    lo, hi = bootstrap_ci(d)
    out.append(f"\nOptiFit minus baseline on fit@5 by width: {d.mean():+.3f} [{lo:+.3f}, {hi:+.3f}], "
               f"p = {randomisation_test(a, b):.4f} (paired randomisation test). "
               f"Brand-labelled frames among OptiFit's top 5: {np.mean([x['brand_judged'] for x in scores['optifit']]):.1f} "
               f"on average (baseline {np.mean([x['brand_judged'] for x in scores['bm25']]):.1f}).\n")

    out.append("fit@5 by width, split by face size and by wording:\n")
    out.append("| Group | n | OptiFit | Baseline | Base rate |")
    out.append("|---|---|---|---|---|")
    groups = [(f"{c} face", [i for i, p in enumerate(personas) if p["face"] == c]) for c in CLASSES]
    groups += [("plain wording", [i for i, p in enumerate(personas) if p["wording"] == "plain"]),
               ("paraphrased face size", [i for i, p in enumerate(personas) if p["wording"] == "paraphrase"]),
               ("parser read the face size", [i for i, p in enumerate(personas) if p["parser_reads_face"]]),
               ("parser missed the face size", [i for i, p in enumerate(personas) if not p["parser_reads_face"]])]
    for name, idx in groups:
        if not idx:
            continue
        br = np.mean([np.mean([in_band(f, bands[personas[i]["face"]]) for f in frames]) for i in idx])
        out.append(f"| {name} | {len(idx)} | {np.mean([scores['optifit'][i]['width'] for i in idx]):.3f} | "
                   f"{np.mean([scores['bm25'][i]['width'] for i in idx]):.3f} | {br:.3f} |")
    return "\n".join(out)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--db", type=Path, default=DEFAULT_DB)
    ap.add_argument("--remake", action="store_true", help="regenerate data/eval/fit_personas.csv")
    args = ap.parse_args()
    frames = load_frames(args.db)
    bands = tercile_bands(frames)
    if args.remake or not PERSONAS.exists():
        save_personas(make_personas(frames))
    personas = load_personas()

    from optifit.search.encoders import default_encoder
    from optifit.search.engine import SearchEngine
    encoder = default_encoder()
    engine = SearchEngine(args.db, encoder)
    bm25 = BM25(frames)
    runs = defaultdict(dict)
    for p in personas:
        runs["optifit"][p["pid"]] = [h.id for h in engine.search(p["query"], limit=K).hits]
        runs["bm25"][p["pid"]] = bm25.search(p["query"], k=K)

    part_a = label_validity(frames)
    part_b = persona_report(personas, frames, runs, bands)
    template = PROJECT_ROOT / "data" / "eval" / "templates" / "fit_eval_template.md"
    text = template.read_text(encoding="utf-8") if template.exists() else \
        "# Fit evaluation\n\n## A\n\n{part_a}\n\n## B\n\n{part_b}\n"
    text = text.replace("{encoder}", encoder.name).replace("{part_a}", part_a).replace("{part_b}", part_b)
    REPORT.write_text(text, encoding="utf-8")
    print(part_a, "\n\n", part_b, f"\n\nWrote {REPORT}")


if __name__ == "__main__":
    main()
