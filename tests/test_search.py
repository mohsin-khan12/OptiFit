"""Tests for query parsing and the hybrid search engine."""

from optifit.search.encoders import HashingEncoder
from optifit.search.engine import SearchEngine
from optifit.search.query import parse_query


def test_parse_filters_and_text():
    p = parse_query("lightweight round titanium frames for women under $400")
    assert p.shape == ["Round"] and p.material_family == ["Titanium"]
    assert p.gender == ["Women"] and p.price_max == 400
    assert "lightweight" in p.text and "400" not in p.text


def test_parse_price_range_brand_fit_model():
    p = parse_query("ray ban between $150 and $250 for a wide face")
    assert p.brand == ["Ray-Ban"] and (p.price_min, p.price_max) == (150, 250)
    assert p.fit == ["Wide"]
    assert parse_query("OX 8156").models == ["ox8156"]
    assert parse_query("women's frames").gender == ["Women"]  # not also Men


def test_round_face_is_not_round_shape():
    p = parse_query("frames for a round face")
    assert p.shape == [] and p.fit == ["Wide"]


def _engine(db, tmp_path):
    return SearchEngine(db, HashingEncoder(), tmp_path / "idx.npz")


def test_model_number_ranks_first_and_groups_colours(db, tmp_path):
    r = _engine(db, tmp_path).search("OX8156")
    assert r.hits[0].id in (1, 2) and r.hits[0].why.get("model")
    assert r.hits[0].variants == 2  # both Holbrook colours collapse into one result
    assert len({h.id for h in r.hits} & {1, 2}) == 1


def test_hard_filters(db, tmp_path):
    r = _engine(db, tmp_path).search("round titanium for women under $300")
    assert [h.id for h in r.hits] == [7]
    r = _engine(db, tmp_path).search("aviator")
    assert [h.id for h in r.hits] == [4]


def test_relaxes_filters_when_nothing_matches(db, tmp_path):
    r = _engine(db, tmp_path).search("cat eye titanium")
    assert "material_family" in r.relaxed and r.hits[0].id == 5


def test_new_review_is_searchable_and_index_is_cached(db, tmp_path):
    e = _engine(db, tmp_path)
    before = len(e.review_ids)
    e.add_review(99999, 6, "Zebra", "Perfect zebrawood feel")
    assert e.search("zebrawood").hits[0].id == 6
    again = _engine(db, tmp_path)  # reloads vectors from the .npz
    assert len(again.review_ids) == before  # 99999 is not in the DB, so it is not kept
