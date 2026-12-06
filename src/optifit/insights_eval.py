"""Check review intelligence against hand labels: ``uv run optifit-insights-eval``.

``data/eval/review_labels.csv`` holds 50 sample reviews (10 for each star
rating, drawn at random) labelled by reading the title and text only:

* ``sentiment``: what a shopper would take away overall. Lukewarm titles with
  "overall fine" text are neutral; returns and "not for me" are negative.
* ``themes``: the themes the text talks about (the title is not tagged).

The report gives sentiment accuracy and macro F1 with a confusion matrix,
next to two baselines (always "positive", and the word list), and theme
precision / recall / F1. It is written to ``data/eval/review_insights_eval.md``.
The reviews are generated sample reviews, so the scores show the pipeline
works on this kind of text, not how it does on real customer reviews.
"""

from __future__ import annotations

import argparse
import csv
from pathlib import Path

from optifit.data.load_raw import PROJECT_ROOT
from optifit.insights import (LABELS, THEMES, LexiconSentiment, ThemeTagger, analyse,
                              default_sentiment)

LABELS_FILE = PROJECT_ROOT / "data" / "eval" / "review_labels.csv"
REPORT = PROJECT_ROOT / "data" / "eval" / "review_insights_eval.md"


def load_labels(path: Path = LABELS_FILE) -> list[dict]:
    with open(path, newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    for i, r in enumerate(rows):
        r["id"] = i
        r["body"] = r["body"] or None
        r["themes"] = set(filter(None, r["themes"].split(";")))
    return rows


def sentiment_scores(gold: list[str], pred: list[str]) -> dict:
    n = len(gold)
    acc = sum(g == p for g, p in zip(gold, pred)) / n
    f1s = []
    for c in LABELS:
        tp = sum(g == c and p == c for g, p in zip(gold, pred))
        fp = sum(g != c and p == c for g, p in zip(gold, pred))
        fn = sum(g == c and p != c for g, p in zip(gold, pred))
        f1s.append(2 * tp / (2 * tp + fp + fn) if tp else 0.0)
    confusion = {g: {p: sum(a == g and b == p for a, b in zip(gold, pred)) for p in LABELS}
                 for g in LABELS}
    return {"accuracy": acc, "macro_f1": sum(f1s) / len(f1s), "confusion": confusion}


def theme_scores(gold: list[set], pred: list[set]) -> dict:
    out = {}
    for t in list(THEMES) + ["all"]:
        def has(s):
            return s if t == "all" else s & {t}
        tp = sum(len(has(g) & has(p)) for g, p in zip(gold, pred))
        fp = sum(len(has(p) - has(g)) for g, p in zip(gold, pred))
        fn = sum(len(has(g) - has(p)) for g, p in zip(gold, pred))
        prec = tp / (tp + fp) if tp + fp else 0.0
        rec = tp / (tp + fn) if tp + fn else 0.0
        out[t] = {"precision": prec, "recall": rec,
                  "f1": 2 * prec * rec / (prec + rec) if prec + rec else 0.0, "support": tp + fn}
    return out


def evaluate(rows: list[dict], sentiment, encoder) -> dict:
    tagger = ThemeTagger(encoder)
    pred = analyse(rows, sentiment, tagger)
    lex = analyse(rows, LexiconSentiment(), tagger)
    gold = [r["sentiment"] for r in rows]
    import json
    return {
        "n": len(rows),
        "model": sentiment.name, "encoder": encoder.name,
        "sentiment": sentiment_scores(gold, [p["sentiment"] for p in pred]),
        "baseline_positive": sentiment_scores(gold, ["positive"] * len(rows)),
        "baseline_lexicon": sentiment_scores(gold, [p["sentiment"] for p in lex]),
        "themes": theme_scores([r["themes"] for r in rows],
                               [set(json.loads(p["themes"])) for p in pred]),
        "mistakes": [(r["title"], r["body"], r["sentiment"], p["sentiment"])
                     for r, p in zip(rows, pred) if r["sentiment"] != p["sentiment"]],
    }


def report(res: dict) -> str:
    s, bp, bl = res["sentiment"], res["baseline_positive"], res["baseline_lexicon"]
    lines = [
        "# Review intelligence: evaluation",
        "",
        f"{res['n']} sample reviews (10 per star rating, drawn at random) were labelled by hand "
        "from their title and text, without the star rating: overall sentiment, and the themes "
        "the text mentions. Labels: `data/eval/review_labels.csv`. "
        "Re-run with `uv run optifit-insights-eval`.",
        "",
        "**Caveat:** these are generated sample reviews built from a fixed set of sentences, "
        "so the numbers show the pipeline works on this kind of text, not how it would do on "
        "real customer reviews. The labeller (Claude, while building the feature) also knew the "
        "templates, and the theme examples and keywords were written while looking at the sample "
        "sentences, which flatters the theme scores. The sentiment model was not tuned at all.",
        "",
        "## Sentiment",
        "",
        f"Model: `{res['model']}`.",
        "",
        "| | Accuracy | Macro F1 |",
        "|---|---|---|",
        f"| RoBERTa model | {s['accuracy']:.0%} | {s['macro_f1']:.2f} |",
        f"| Word list (fallback) | {bl['accuracy']:.0%} | {bl['macro_f1']:.2f} |",
        f"| Always \"positive\" | {bp['accuracy']:.0%} | {bp['macro_f1']:.2f} |",
        "",
        "Confusion matrix of the model (rows = label, columns = prediction):",
        "",
        "| | " + " | ".join(LABELS) + " |",
        "|---|" + "---|" * len(LABELS),
    ]
    for g in LABELS:
        lines.append(f"| **{g}** | " + " | ".join(str(s["confusion"][g][p]) for p in LABELS) + " |")
    lines += ["", "## Themes", "", f"Sentence encoder: `{res['encoder']}` plus keywords.", "",
              "| Theme | Precision | Recall | F1 | Labelled mentions |", "|---|---|---|---|---|"]
    for t, v in res["themes"].items():
        name = "**all (micro)**" if t == "all" else t
        lines.append(f"| {name} | {v['precision']:.2f} | {v['recall']:.2f} | {v['f1']:.2f} | {v['support']} |")
    if res["mistakes"]:
        lines += ["", "## Sentiment mistakes", "", "| Title | Text | Label | Model |", "|---|---|---|---|"]
        for title, body, g, p in res["mistakes"]:
            lines.append(f"| {title} | {(body or '').replace('|', '/')} | {g} | {p} |")
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate review sentiment and themes.")
    parser.add_argument("--labels", type=Path, default=LABELS_FILE)
    parser.add_argument("--out", type=Path, default=REPORT)
    args = parser.parse_args()
    from optifit.search.encoders import default_encoder

    res = evaluate(load_labels(args.labels), default_sentiment(), default_encoder())
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(report(res), encoding="utf-8")
    s, t = res["sentiment"], res["themes"]["all"]
    print(f"Sentiment: accuracy {s['accuracy']:.0%}, macro F1 {s['macro_f1']:.2f} "
          f"(always-positive {res['baseline_positive']['accuracy']:.0%}). "
          f"Themes: precision {t['precision']:.2f}, recall {t['recall']:.2f}, F1 {t['f1']:.2f}. "
          f"Report: {args.out}")


if __name__ == "__main__":
    main()
