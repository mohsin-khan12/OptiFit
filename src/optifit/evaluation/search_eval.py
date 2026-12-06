"""Search relevance on the labelled query set: ``uv run optifit-search-eval``.

Runs every query in ``data/eval/search_queries.csv`` (see
``optifit.evaluation.queries`` for how they are made and labelled) through:

* ``optifit``          - the website's hybrid search (parser filters + MiniLM
  product and review vectors + FTS5 keywords + model/colour boosts);
* ``bm25``             - the keyword baseline: SQLite FTS5 BM25 over the
  product fields (brand, model, name, colour, material, shape, description),
  the raw query OR-ed term by term, no filters, no reviews;
* ``optifit_no_parser`` - ablation: the hybrid ranking with the query parser
  switched off (no filters, no model or colour boosts), to show how much of
  the gain comes from the rules and how much from the embeddings;
* ``filters_bm25``      - ablation: the parser's filters (with the same
  relaxation) followed by BM25 ranking, i.e. OptiFit without embeddings.

Every system returns one colour per model (as the website does) and is
judged on its first five results. Metrics per query: P@5 (a missing result
counts as not relevant), nDCG@5 with graded gain (share of the criteria a
frame meets) and, for known-item queries, the reciprocal rank of the right
model within the first 10. Means come with 95% bootstrap confidence
intervals over queries; system differences with a paired bootstrap interval
and a paired randomisation test.

``--sample`` writes a blind sheet for checking the rule labels by hand, and
``--agreement`` reads it back and reports Cohen's kappa (see the report).
"""

from __future__ import annotations

import argparse
import csv
import math
import random
import re
import sqlite3
from collections import defaultdict
from pathlib import Path

import numpy as np

from optifit.data.load_raw import DEFAULT_DB, PROJECT_ROOT
from optifit.evaluation.queries import QUERIES_FILE, gain, load_frames, load_queries
from optifit.search import engine as engine_mod
from optifit.search.query import STOP, ParsedQuery

REPORT = PROJECT_ROOT / "data" / "eval" / "search_eval.md"
RESULTS = PROJECT_ROOT / "data" / "eval" / "search_eval_results.csv"
SHEET = PROJECT_ROOT / "data" / "eval" / "manual_check.csv"
SHEET_KEY = PROJECT_ROOT / "data" / "eval" / "manual_check_key.csv"
K = 5
SYSTEMS = ["optifit", "bm25", "optifit_no_parser", "filters_bm25"]
LABELS = {"optifit": "OptiFit (hybrid)", "bm25": "Keyword baseline (BM25)",
          "optifit_no_parser": "Ablation: hybrid, no parser",
          "filters_bm25": "Ablation: parser filters + BM25"}
BASE_STOP = {"a", "an", "the", "and", "or", "for", "with", "of", "in", "on", "to", "me", "my", "i",
             "some", "show", "need", "want", "looking", "can", "you", "find", "is", "am", "it"}
PRODUCT_COLUMNS = ["brand", "model", "name", "colour", "material", "shape", "description"]


# ------------------------------------------------------------------ baseline
class BM25:
    """FTS5 BM25 over the product fields, in memory, the same porter tokenizer as the site."""

    def __init__(self, frames: list[dict]):
        self.frames = {f["id"]: f for f in frames}
        self.conn = sqlite3.connect(":memory:")
        self.conn.execute(f"CREATE VIRTUAL TABLE t USING fts5({', '.join(PRODUCT_COLUMNS)}, "
                          "tokenize='porter unicode61')")
        self.conn.executemany(
            f"INSERT INTO t (rowid, {', '.join(PRODUCT_COLUMNS)}) VALUES (?{', ?' * len(PRODUCT_COLUMNS)})",
            [(f["id"], *[f[c] or "" for c in PRODUCT_COLUMNS]) for f in frames])

    def scores(self, query: str) -> dict[int, float]:
        terms = [t for t in re.findall(r"[a-z0-9]+", query.lower()) if len(t) > 1 and t not in BASE_STOP]
        if not terms:
            return {}
        match = " OR ".join(f'"{t}"' for t in terms)
        rows = self.conn.execute("SELECT rowid, -bm25(t) FROM t WHERE t MATCH ?", (match,)).fetchall()
        return dict(rows)

    def search(self, query: str, allowed: set[int] | None = None, k: int = K) -> list[int]:
        s = self.scores(query)
        ids = sorted((i for i in s if allowed is None or i in allowed), key=lambda i: (-s[i], i))
        if allowed is not None and len(ids) < k:  # filters left frames with no matching word
            ids += sorted(i for i in allowed if i not in s)
        return group(ids, self.frames)[:k]


def group(ids: list[int], frames: dict[int, dict]) -> list[int]:
    """Keep the first colour of each model, like the website."""
    out, seen = [], set()
    for i in ids:
        f = frames[i]
        key = (f["brand"], f["model"] or f"id{i}")
        if key not in seen:
            seen.add(key)
            out.append(i)
    return out


# ------------------------------------------------------------------ systems
def _plain_parse(query: str) -> ParsedQuery:
    words = [w for w in re.findall(r"[a-z0-9][a-z0-9'-]*", query.lower()) if w not in STOP]
    return ParsedQuery(raw=query, text=" ".join(words))


def run_systems(queries: list[dict], frames: list[dict], db_path: Path, encoder=None,
                systems=SYSTEMS, k: int = K) -> dict[str, dict[str, list[int]]]:
    from optifit.search.encoders import default_encoder
    from optifit.search.engine import SearchEngine

    engine = SearchEngine(db_path, encoder or default_encoder())
    by_id = {f["id"]: f for f in frames}
    bm25 = BM25(frames)
    runs: dict[str, dict[str, list[int]]] = {s: {} for s in systems}
    for q in queries:
        text, qid = q["query"], q["qid"]
        if "optifit" in systems:
            runs["optifit"][qid] = [h.id for h in engine.search(text, limit=k).hits]
        if "bm25" in systems:
            runs["bm25"][qid] = bm25.search(text, k=k)
        if "optifit_no_parser" in systems:
            original = engine_mod.parse_query
            engine_mod.parse_query = _plain_parse
            try:
                runs["optifit_no_parser"][qid] = [h.id for h in engine.search(text, limit=k).hits]
            finally:
                engine_mod.parse_query = original
        if "filters_bm25" in systems:
            p = engine_mod.parse_query(text)
            mask = engine._mask(p)
            relaxed = []
            for key in engine_mod.RELAX_ORDER:
                if mask.any():
                    break
                if getattr(p, key):
                    relaxed.append(key)
                    mask = engine._mask(p, set(relaxed))
            allowed = {int(i) for i in engine.ids[mask]}
            runs["filters_bm25"][qid] = bm25.search(text, allowed=allowed, k=k)
    del by_id
    return runs


# ------------------------------------------------------------------ metrics
def precision_at_k(ids: list[int], frames: dict, crit: dict, k: int = K) -> float:
    return sum(gain(frames[i], crit) == 1.0 for i in ids[:k]) / k


def ndcg_at_k(ids: list[int], frames: dict, crit: dict, k: int = K) -> float:
    gains = [gain(frames[i], crit) for i in ids[:k]]
    dcg = sum(g / math.log2(r + 2) for r, g in enumerate(gains))
    ideal = sorted((gain(f, crit) for f in grouped_best(frames, crit)), reverse=True)[:k]
    idcg = sum(g / math.log2(r + 2) for r, g in enumerate(ideal))
    return dcg / idcg if idcg else 0.0


_BEST_CACHE: dict = {}


def grouped_best(frames: dict, crit: dict) -> list[dict]:
    """The best-gain colour of each model (the ideal ranking for nDCG)."""
    key = (id(frames), repr(sorted(crit.items())))
    if key not in _BEST_CACHE:
        best: dict = {}
        for f in frames.values():
            m = (f["brand"], f["model"] or f"id{f['id']}")
            g = gain(f, crit)
            if m not in best or g > best[m][0]:
                best[m] = (g, f)
        _BEST_CACHE[key] = [f for _, f in best.values()]
    return _BEST_CACHE[key]


def reciprocal_rank(ids: list[int], frames: dict, crit: dict, k: int = 10) -> float:
    for r, i in enumerate(ids[:k]):
        if gain(frames[i], crit) == 1.0:
            return 1.0 / (r + 1)
    return 0.0


def bootstrap_ci(values, n: int = 10000, seed: int = 0) -> tuple[float, float]:
    v = np.asarray(values, dtype=float)
    if len(v) == 0:
        return (float("nan"), float("nan"))
    rng = np.random.default_rng(seed)
    means = v[rng.integers(0, len(v), size=(n, len(v)))].mean(axis=1)
    return float(np.percentile(means, 2.5)), float(np.percentile(means, 97.5))


def randomisation_test(a, b, n: int = 10000, seed: int = 0) -> float:
    """Two-sided paired randomisation (sign-flip) test on the mean difference."""
    d = np.asarray(a, float) - np.asarray(b, float)
    if not d.any():
        return 1.0
    rng = np.random.default_rng(seed)
    signs = rng.choice([-1.0, 1.0], size=(n, len(d)))
    null = np.abs((signs * d).mean(axis=1))
    return float((np.sum(null >= abs(d.mean()) - 1e-12) + 1) / (n + 1))


def score(queries, runs, frames_by_id) -> list[dict]:
    rows = []
    for q in queries:
        for system, run in runs.items():
            ids = run[q["qid"]]
            rows.append({"qid": q["qid"], "category": q["category"], "system": system,
                         "parser_coverage": q["parser_coverage"],
                         "p5": precision_at_k(ids, frames_by_id, q["criteria"]),
                         "ndcg5": ndcg_at_k(ids, frames_by_id, q["criteria"]),
                         "rr10": reciprocal_rank(ids, frames_by_id, q["criteria"]),
                         "returned": len(ids), "top5": " ".join(map(str, ids[:K]))})
    return rows


# ------------------------------------------------------------------ report
def _fmt_ci(vals) -> str:
    lo, hi = bootstrap_ci(vals)
    return f"{np.mean(vals):.3f} [{lo:.3f}, {hi:.3f}]"


def summarise(rows: list[dict], queries: list[dict], systems) -> str:
    per = defaultdict(dict)
    for r in rows:
        per[r["system"]][r["qid"]] = r
    short = [q for q in queries if q["category"] != "known_item" and int(q["n_relevant_models"]) < K]
    ranked = [q for q in queries if q["category"] != "known_item" and q not in short]
    known = [q for q in queries if q["category"] == "known_item"]
    cats = list(dict.fromkeys(q["category"] for q in ranked))
    out = []
    n_rel = [int(q["n_relevant_models"]) for q in ranked]
    out.append(f"**Query set:** {len(queries)} queries: {len(ranked)} ranked-retrieval queries "
               f"({', '.join(f'{c} {sum(q['category'] == c for q in ranked)}' for c in cats)}) and "
               f"{len(known)} known-item queries. Relevant models per ranked query: median "
               f"{int(np.median(n_rel))}, min {min(n_rel)}, max {max(n_rel)}."
               + (f" {len(short)} queries ({', '.join(q['qid'] for q in short)}) have fewer than {K} relevant "
                  "models under the current rules and are left out of the P@5 tables." if short else "") + "\n")

    out.append(f"### Headline: {len(ranked)} ranked queries\n")
    out.append("| System | P@5 [95% CI] | nDCG@5 [95% CI] |")
    out.append("|---|---|---|")
    for s in systems:
        p = [per[s][q["qid"]]["p5"] for q in ranked]
        n = [per[s][q["qid"]]["ndcg5"] for q in ranked]
        out.append(f"| {LABELS[s]} | {_fmt_ci(p)} | {_fmt_ci(n)} |")

    out.append("\n### OptiFit against each other system (paired, P@5)\n")
    out.append("| Comparison | Mean difference [95% CI] | OptiFit better / tied / worse | p (randomisation) |")
    out.append("|---|---|---|---|")
    a = [per["optifit"][q["qid"]]["p5"] for q in ranked]
    for s in systems:
        if s == "optifit":
            continue
        b = [per[s][q["qid"]]["p5"] for q in ranked]
        d = np.array(a) - np.array(b)
        lo, hi = bootstrap_ci(d)
        out.append(f"| OptiFit vs {LABELS[s]} | {d.mean():+.3f} [{lo:+.3f}, {hi:+.3f}] | "
                   f"{(d > 0).sum()} / {(d == 0).sum()} / {(d < 0).sum()} | {randomisation_test(a, b):.4f} |")

    out.append("\n### P@5 by query type\n")
    out.append("| Query type | n | " + " | ".join(LABELS[s] for s in systems) + " |")
    out.append("|---|---|" + "---|" * len(systems))
    groups = [(c, [q for q in ranked if q["category"] == c]) for c in cats]
    groups += [("parser understood every criterion", [q for q in ranked if q["parser_coverage"] == 1.0]),
               ("parser missed at least one criterion", [q for q in ranked if q["parser_coverage"] < 1.0]),
               ("parser understood nothing", [q for q in ranked if q["parser_coverage"] == 0.0])]
    for name, qs in groups:
        if not qs:
            continue
        cells = [f"{np.mean([per[s][q['qid']]['p5'] for q in qs]):.3f}" for s in systems]
        out.append(f"| {name} | {len(qs)} | " + " | ".join(cells) + " |")

    if known:
        out.append(f"\n### Known-item queries ({len(known)}: a model number or a model name)\n")
        out.append("| System | Right model first | Right model in top 5 | MRR@10 |")
        out.append("|---|---|---|---|")
        for s in systems:
            rr = [per[s][q["qid"]]["rr10"] for q in known]
            out.append(f"| {LABELS[s]} | {sum(r == 1 for r in rr)}/{len(rr)} | "
                       f"{sum(r >= 0.2 for r in rr)}/{len(rr)} | {np.mean(rr):.3f} |")
    return "\n".join(out)


def write_results(rows: list[dict], path: Path = RESULTS) -> None:
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


# ------------------------------------------------------------- manual check
SHEET_FIELDS = ["row", "qid", "query", "brand", "model", "name", "colour", "shape", "material",
                "gender", "fit", "weight_class", "nose_pad", "activities", "price", "frame_width",
                "link", "relevant (1/0)", "comment"]


def write_sample(queries, runs, frames_by_id, per_category: int = 4, seed: int = 1) -> int:
    """A blind sheet: pooled top-5 of OptiFit and BM25 for a stratified sample of queries,
    shuffled, with no system or rule label shown. The key goes to a separate file."""
    rng = random.Random(seed)
    by_cat = defaultdict(list)
    for q in queries:
        if q["category"] != "known_item":
            by_cat[q["category"]].append(q)
    picked = [q for c in by_cat for q in rng.sample(by_cat[c], min(per_category, len(by_cat[c])))]
    rows, key = [], []
    for q in picked:
        pool = list(dict.fromkeys(runs["optifit"][q["qid"]][:K] + runs["bm25"][q["qid"]][:K]))
        rng.shuffle(pool)
        for i in pool:
            f = frames_by_id[i]
            rows.append({"qid": q["qid"], "query": q["query"],
                         **{c: f.get(c) for c in SHEET_FIELDS[3:17]}, "relevant (1/0)": "", "comment": ""})
            key.append({"qid": q["qid"], "frame_id": i,
                        "rule_label": int(gain(f, q["criteria"]) == 1.0),
                        "in_optifit_top5": int(i in runs["optifit"][q["qid"]][:K]),
                        "in_bm25_top5": int(i in runs["bm25"][q["qid"]][:K])})
    for n, (r, k) in enumerate(zip(rows, key), 1):
        r["row"], k["row"] = n, n
    for path, data, fields in ((SHEET, rows, SHEET_FIELDS),
                               (SHEET_KEY, key, ["row", "qid", "frame_id", "rule_label",
                                                 "in_optifit_top5", "in_bm25_top5"])):
        with open(path, "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=fields)
            w.writeheader()
            w.writerows(data)
    return len(rows)


AVAILABILITY = re.compile(r"sold out|link does not open|no price", re.I)


def _kappa(pairs) -> tuple[float, float]:
    n = len(pairs)
    po = sum(a == b for a, b in pairs) / n
    pa, pb = sum(a for a, _ in pairs) / n, sum(b for _, b in pairs) / n
    pe = pa * pb + (1 - pa) * (1 - pb)
    return po, ((po - pe) / (1 - pe) if pe < 1 else 1.0)


def agreement(queries: list[dict] | None = None, frames_by_id: dict | None = None,
              sheet: Path = SHEET, key_path: Path = SHEET_KEY) -> str | None:
    """Compare the hand labels with the rule labels.

    Rows whose comment says the product is sold out, its link is dead or it has
    no price are about the live shop, not about whether the frame matches the
    query, so they are counted but left out of the agreement. Two rule versions
    are compared: v1 (the labels the sheet was made with, in the key file) and
    the current rules (recomputed from ``queries``).
    """
    if not sheet.exists() or not key_path.exists():
        return None
    with open(sheet, newline="", encoding="utf-8-sig") as fh:
        human = {int(r["row"]): r for r in csv.DictReader(fh)}
    with open(key_path, newline="", encoding="utf-8") as fh:
        key = list(csv.DictReader(fh))
    crit = {q["qid"]: q for q in (queries or [])}
    rows, skipped = [], 0
    for k in key:
        h = human.get(int(k["row"]))
        if not h or h["relevant (1/0)"].strip() not in ("0", "1"):
            continue
        if AVAILABILITY.search(h.get("comment") or ""):
            skipped += 1
            continue
        v2 = k["rule_label"]
        if frames_by_id and k["qid"] in crit:
            v2 = int(gain(frames_by_id[int(k["frame_id"])], crit[k["qid"]]["criteria"]) == 1.0)
        rows.append({"qid": k["qid"], "v1": int(k["rule_label"]), "v2": int(v2),
                     "human": int(h["relevant (1/0)"].strip()), "key": k,
                     "category": crit.get(k["qid"], {}).get("category", "")})
    if not rows:
        return None
    n = len(rows)
    lines = [f"{n + skipped} rows were judged over {len({r['qid'] for r in rows})} queries. "
             f"{skipped} rows were marked sold out, with a dead link or no price on the live "
             f"shop. That is about availability, which the catalogue snapshot cannot know, so "
             f"they are left out below.\n",
             "| Rules | Agreement | Cohen's kappa | Rules say relevant, judge says no | Rules say no, judge says relevant |",
             "|---|---|---|---|---|"]
    for v, name in (("v1", "v1 (used to make the sheet)"), ("v2", "v2 (current, after the fixes below)")):
        po, kap = _kappa([(r[v], r["human"]) for r in rows])
        fp = sum(r[v] == 1 and r["human"] == 0 for r in rows)
        fn = sum(r[v] == 0 and r["human"] == 1 for r in rows)
        lines.append(f"| {name} | {po:.1%} | {kap:.2f} | {fp} | {fn} |")
    lines += ["\nAgreement with the current rules by query type:\n",
              "| Query type | Rows | Agreement | Cohen's kappa |", "|---|---|---|---|"]
    for cat in dict.fromkeys(r["category"] for r in rows):
        sub = [(r["v2"], r["human"]) for r in rows if r["category"] == cat]
        po, kap = _kappa(sub)
        lines.append(f"| {cat} | {len(sub)} | {po:.1%} | {kap:.2f} |")
    lines += ["\nP@5 on the sampled queries, judged by the person instead of the rules "
              "(availability rows count as not relevant here, as a shopper would see them):\n",
              "| System | P@5, current rules | P@5, hand labels |", "|---|---|---|"]
    allrows = []
    for k in key:
        h = human.get(int(k["row"]))
        if h and h["relevant (1/0)"].strip() in ("0", "1"):
            v2 = int(gain(frames_by_id[int(k["frame_id"])], crit[k["qid"]]["criteria"]) == 1.0) \
                if frames_by_id and k["qid"] in crit else int(k["rule_label"])
            allrows.append((k, v2, int(h["relevant (1/0)"].strip())))
    for s, col in (("optifit", "in_optifit_top5"), ("bm25", "in_bm25_top5")):
        by_q = defaultdict(lambda: [0, 0])
        for k, a, b in allrows:
            by_q[k["qid"]]
            if k[col] == "1":
                by_q[k["qid"]][0] += a
                by_q[k["qid"]][1] += b
        lines.append(f"| {LABELS[s]} | {np.mean([v[0] / K for v in by_q.values()]):.3f} | "
                     f"{np.mean([v[1] / K for v in by_q.values()]):.3f} |")
    return "\n".join(lines)


def load_runs(path: Path = RESULTS) -> dict[str, dict[str, list[int]]]:
    """The saved top 5 of each system, to re-score after a label fix without re-running search."""
    runs: dict = defaultdict(dict)
    with open(path, newline="", encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            runs[r["system"]][r["qid"]] = [int(i) for i in r["top5"].split()]
    return dict(runs)


# ------------------------------------------------------------------ main
def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--db", type=Path, default=DEFAULT_DB)
    ap.add_argument("--queries", type=Path, default=QUERIES_FILE)
    ap.add_argument("--report", type=Path, default=REPORT)
    ap.add_argument("--sample", action="store_true", help="also write the blind hand-check sheet")
    ap.add_argument("--rescore", action="store_true",
                    help="re-score the saved top 5s in search_eval_results.csv (after a label fix)")
    args = ap.parse_args()

    frames = load_frames(args.db)
    by_id = {f["id"]: f for f in frames}
    queries = load_queries(args.queries)
    if args.rescore:
        runs = load_runs()
        with open(RESULTS, newline="", encoding="utf-8") as fh:
            encoder_name = next(csv.DictReader(fh)).get("encoder") or "sentence-transformers/all-MiniLM-L6-v2 (saved top 5s, re-scored)"
    else:
        from optifit.search.encoders import default_encoder
        encoder = default_encoder()
        encoder_name = encoder.name
        runs = run_systems(queries, frames, args.db, encoder)
    rows = score(queries, runs, by_id)
    for r in rows:
        r["encoder"] = encoder_name
    write_results(rows)
    if args.sample:
        n = write_sample(queries, runs, by_id)
        print(f"Wrote {n} rows to {SHEET} (key in {SHEET_KEY})")
    body = summarise(rows, queries, SYSTEMS)
    agree = agreement(queries, by_id)
    template = (PROJECT_ROOT / "data" / "eval" / "templates" / "search_eval_template.md")
    text = template.read_text(encoding="utf-8") if template.exists() else "# Search evaluation\n\n{results}\n\n{agreement}\n"
    text = text.replace("{encoder}", encoder_name).replace("{results}", body).replace(
        "{agreement}", agree or "_Not filled in yet: fill in `data/eval/manual_check.csv` and re-run._")
    args.report.write_text(text, encoding="utf-8")
    print(body)
    print(f"\nWrote {args.report}")


if __name__ == "__main__":
    main()
