"""Tests for the search and fit evaluation (labels, metrics, baseline, runs)."""

import math

import pytest

from optifit.evaluation import fit_eval
from optifit.evaluation.queries import (FIT_PARA, SHAPE_PARA, Generator, gain, load_frames,
                                        list_price, parser_coverage, relevant_ids)
from optifit.evaluation.search_eval import (BM25, bootstrap_ci, ndcg_at_k, precision_at_k,
                                            randomisation_test, run_systems, score)
from optifit.search.encoders import HashingEncoder


def test_gain_and_relevance(db):
    frames = {f["id"]: f for f in load_frames(db)}
    crit = {"shape": ["Round"], "gender": ["Women", "Unisex"], "price_max": 250}
    assert gain(frames[7], crit) == 1.0          # round, women, list price $245
    assert math.isclose(gain(frames[6], crit), 2 / 3)  # round, women, but $395
    assert relevant_ids(list(frames.values()), crit) == {7}
    # judged on the list price: $182.50 on sale, full price $245
    assert list_price(frames[7]) == 245 and gain(frames[7], {"price_max": 200}) == 0.0
    assert list_price({"price": 118, "notes": "Frame fit: Generous; On sale (was $236.00)"}) == 236
    # two-tone colours count for both colours
    assert gain({"colour_family": "Black", "colour": "Polished Black On Gold"},
                {"colour_family": ["Gold"]}) == 1.0
    assert gain(frames[1], {"model": ["ox8156"]}) == 1.0


def test_paraphrases_are_outside_the_parser():
    for shape, options in SHAPE_PARA.items():
        for words, _ in options:
            assert parser_coverage(f"{words} glasses", {"shape": [shape]}) == 0.0, words
    for size, phrases in FIT_PARA.items():
        for p in phrases:
            assert parser_coverage(f"glasses, {p}", {"fit": [size]}) == 0.0, p
    assert parser_coverage("round titanium glasses for women", {
        "shape": ["Round"], "material_family": ["Titanium"], "gender": ["Women"]}) == 1.0


def test_metrics(db):
    frames = {f["id"]: f for f in load_frames(db)}
    crit = {"shape": ["Round"]}
    assert precision_at_k([7, 6, 1], frames, crit) == pytest.approx(2 / 5)
    assert ndcg_at_k([7, 6], frames, crit) == pytest.approx(1.0)
    assert ndcg_at_k([1, 7, 6], frames, crit) < 1.0
    lo, hi = bootstrap_ci([0.0, 1.0] * 20)
    assert lo < 0.5 < hi
    assert randomisation_test([1] * 30, [0] * 30) < 0.01
    assert randomisation_test([1, 0] * 10, [1, 0] * 10) == 1.0


def test_bm25_baseline_groups_colours(db):
    bm25 = BM25(load_frames(db))
    ids = bm25.search("holbrook square")
    assert ids[0] in (1, 2) and not {1, 2} <= set(ids)


def test_run_and_score(db):
    frames = load_frames(db)
    queries = [{"qid": "Q1", "category": "attribute", "query": "round titanium for women",
                "criteria": {"shape": ["Round"], "material_family": ["Titanium"]},
                "parser_coverage": 1.0, "n_relevant_models": 2}]
    runs = run_systems(queries, frames, db, HashingEncoder())
    assert set(runs) == {"optifit", "bm25", "optifit_no_parser", "filters_bm25"}
    rows = score(queries, runs, {f["id"]: f for f in frames})
    best = {r["system"]: r["p5"] for r in rows}
    assert best["optifit"] >= best["bm25"]


def test_generator_render():
    text = Generator.render({"colour": "black", "shape": "round", "gender": "for women",
                             "fit": "my head is quite large"}, "glasses", "show me ")
    assert text == "show me black round glasses for women, my head is quite large"


def test_fit_label_helpers(db):
    frames = load_frames(db)
    assert fit_eval.derived(120) == "Narrow" and fit_eval.derived(130) == "Wide"
    bands = fit_eval.tercile_bands(frames)
    assert sum(fit_eval.in_band(f, bands[c]) for f in frames for c in fit_eval.CLASSES) == \
        sum(1 for f in frames if f["frame_width"])
    assert fit_eval.kappa(["a", "b"] * 5, ["a", "b"] * 5) == 1.0
