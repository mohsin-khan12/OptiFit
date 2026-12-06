"""The "% match" shown on each search result.

A raw cosine similarity is a poor percentage (MiniLM rarely goes above 0.6
even for a perfect match), so the figure is built from two parts a person
can check:

* **constraints** - the share of the things the query asked for that the
  frame has: brand, shape, material, gender, face fit, price, weight, nose
  pads, activities, sizes, smart, blue light, colour and model number. The
  search treats most of these as hard filters, but it relaxes them when
  nothing matches and treats colour as a preference, so a frame can miss
  some;
* **text relevance** - the engine's semantic + keyword score
  (``0.55 x product cos + 0.25 x review cos + 0.20 x keyword``), mapped
  linearly from ``TEXT_FLOOR`` (what an unrelated query scores) to
  ``TEXT_CEIL`` (what a strong match scores) onto 0..1. An exact model
  number counts as full relevance.

``match = 0.6 x constraints + 0.4 x text`` when the query has constraints,
and ``match = text`` when it is free text only.
"""

from __future__ import annotations

import math

from optifit.search.query import ParsedQuery

TEXT_FLOOR, TEXT_CEIL = 0.10, 0.55
W_CONSTRAINTS = 0.6


def text_relevance(score: float) -> float:
    """The engine's text score (semantic + keyword) on a 0..1 scale."""
    return min(1.0, max(0.0, (score - TEXT_FLOOR) / (TEXT_CEIL - TEXT_FLOOR)))


def _money(x: float) -> str:
    return f"${x:,.0f}"


def _num(x) -> float:
    return math.nan if x is None else float(x)


def constraints(p: ParsedQuery, frame: dict, model_hit: bool = False) -> list[tuple[str, bool]]:
    """(label, met) for each thing the query asked for, checked against ``frame``."""
    out: list[tuple[str, bool]] = []

    def one_of(label: str, wanted: list[str], value, extra: dict | None = None):
        if wanted:
            allowed = set(wanted)
            for k, also in (extra or {}).items():
                if k in allowed:
                    allowed |= also
            out.append((label, value in allowed))

    one_of(" / ".join(p.brand), p.brand, frame.get("brand"))
    one_of(" / ".join(p.shape) + " shape", p.shape, frame.get("shape"))
    one_of(" / ".join(p.material_family), p.material_family, frame.get("material_family"),
           {"Metal": {"Titanium"}})
    one_of("For " + " / ".join(g.lower() for g in p.gender), p.gender, frame.get("gender"),
           {"Men": {"Unisex"}, "Women": {"Unisex"}})
    one_of(" / ".join(p.fit) + " fit", p.fit, frame.get("fit"))
    one_of(" / ".join(p.weight_class) + " weight", p.weight_class, frame.get("weight_class"))
    one_of(" / ".join(p.nose_pad) + " nose pads", p.nose_pad, frame.get("nose_pad"))

    if p.price_min is not None or p.price_max is not None:
        lo, hi = _num(frame.get("price")), _num(frame.get("price_max"))
        hi = lo if math.isnan(hi) else hi
        ok = not math.isnan(lo)
        if p.price_max is not None:
            ok = ok and lo <= p.price_max
        if p.price_min is not None:
            ok = ok and hi >= p.price_min
        if p.price_min is not None and p.price_max is not None:
            label = f"{_money(p.price_min)} to {_money(p.price_max)}"
        elif p.price_max is not None:
            label = f"Under {_money(p.price_max)}"
        else:
            label = f"Over {_money(p.price_min)}"
        out.append((label, ok))

    if p.activities:
        have = set((frame.get("activities") or "").split(", "))
        for a in p.activities:
            out.append((f"Suits {a.lower()}", a in have))
    for name, key, lo, hi in (("Lens", "lens_width", p.lens_min, p.lens_max),
                              ("Bridge", "bridge", p.bridge_min, p.bridge_max),
                              ("Temple", "temple", p.temple_min, p.temple_max)):
        if lo is None and hi is None:
            continue
        v = _num(frame.get(key))
        ok = not math.isnan(v) and (lo is None or v >= lo) and (hi is None or v <= hi)
        if lo is not None and hi is not None:
            label = f"{name} {lo:g}-{hi:g} mm"
        elif lo is not None:
            label = f"{name} {lo:g} mm or more"
        else:
            label = f"{name} up to {hi:g} mm"
        out.append((label, ok))
    if p.smart:
        out.append(("Smart glasses", bool(frame.get("is_smart"))))
    if p.blue_block:
        out.append(("Blue-light lenses", bool(frame.get("blue_block"))))
    one_of(" / ".join(p.colour) + " colour", p.colour, frame.get("colour_family"))
    if p.models:
        out.append(("Model number", model_hit))
    return out


def match(p: ParsedQuery, frame: dict, text_score: float, model_hit: bool = False) -> dict:
    """The percentage and what went into it, for the result card."""
    checks = constraints(p, frame, model_hit)
    text = 1.0 if model_hit else text_relevance(text_score)
    if checks:
        share = sum(ok for _, ok in checks) / len(checks)
        value = W_CONSTRAINTS * share + (1 - W_CONSTRAINTS) * text
    else:
        value = text
    return {"percent": int(round(100 * value)),
            "met": [label for label, ok in checks if ok],
            "missed": [label for label, ok in checks if not ok],
            "text": int(round(100 * text))}
