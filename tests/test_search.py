"""Tests for query parsing and the hybrid search engine."""

from optifit.search.encoders import HashingEncoder
import numpy as np

from optifit.search.engine import SearchEngine, connect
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
    return SearchEngine(db, HashingEncoder())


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
    e.add_review({"id": 99999, "product_id": 6, "title": "Zebra", "body": "Perfect zebrawood feel",
                  "comfort": 4, "sports_use": None, "age_effect": None})
    assert e.search("zebrawood").hits[0].id == 6
    again = _engine(db, tmp_path)  # reloads; 99999 is not in the reviews table, so it is dropped
    assert len(again.review_ids) == before
    conn = connect(db)
    assert conn.execute("SELECT 1 FROM vec_reviews WHERE rowid = 99999").fetchone() is None
    conn.close()


def test_vectors_live_in_sqlite_vec(db, tmp_path):
    e = _engine(db, tmp_path)
    conn = connect(db)
    try:
        n_products = conn.execute("SELECT COUNT(*) FROM vec_products").fetchone()[0]
        n_reviews = conn.execute("SELECT COUNT(*) FROM vec_reviews").fetchone()[0]
        meta = dict(conn.execute("SELECT key, value FROM vec_meta").fetchall())
        # a k-nearest-neighbour query straight in SQL: frame 6's own vector finds frame 6
        vec = conn.execute("SELECT embedding FROM vec_products WHERE rowid = 6").fetchone()[0]
        top = conn.execute("SELECT rowid, distance FROM vec_products WHERE embedding MATCH ? "
                           "AND k = 3", (vec,)).fetchall()
    finally:
        conn.close()
    assert n_products == 7 and n_reviews == len(e.review_ids) > 0
    assert meta["encoder"] == "hashing-384" and meta["dim"] == "384"
    assert top[0][0] == 6 and abs(top[0][1]) < 1e-6


def test_sqlite_vec_scores_match_plain_cosine(db, tmp_path):
    """The store returns the same similarities as numpy would, so ranking is unchanged."""
    e = _engine(db, tmp_path)
    qv = e.encoder.encode(["round titanium frames"])[0]
    sem_p, _, _ = e._semantic(qv)
    plain = e.encoder.encode([f["description"] for f in e.frames]) @ qv
    assert np.allclose(sem_p, plain, atol=1e-5)


def test_vectors_rebuild_when_descriptions_change(db, tmp_path):
    _engine(db, tmp_path)
    conn = connect(db)
    old = conn.execute("SELECT value FROM vec_meta WHERE key = 'fingerprint'").fetchone()[0]
    conn.execute("UPDATE frames SET description = 'A completely new paragraph.' WHERE id = 6")
    conn.commit()
    conn.close()
    e = _engine(db, tmp_path)
    conn = connect(db)
    new = conn.execute("SELECT value FROM vec_meta WHERE key = 'fingerprint'").fetchone()[0]
    conn.close()
    assert new != old
    assert e.search("completely new paragraph").hits[0].id == 6


def test_reseeded_reviews_replace_old_vectors(db, tmp_path):
    from optifit.data.reviews import seed_reviews

    _engine(db, tmp_path)
    seed_reviews(db)  # deletes and rewrites the sample reviews with new ids
    e = _engine(db, tmp_path)
    conn = connect(db)
    stored = {r[0] for r in conn.execute("SELECT rowid FROM vec_reviews")}
    conn.close()
    assert stored == set(e.review_ids)


def test_onnx_encoder_matches_pytorch_minilm():
    """The Docker image's ONNX encoder must give the stored (PyTorch) vectors."""
    import numpy as np
    import pytest

    from optifit.search.encoders import MiniLMEncoder, OnnxMiniLMEncoder

    texts = ["lightweight round titanium frames for women", "ok"]
    try:
        a = MiniLMEncoder().encode(texts)
        b = OnnxMiniLMEncoder().encode(texts)
    except Exception as exc:  # offline and not cached
        pytest.skip(f"model not available: {exc}")
    assert OnnxMiniLMEncoder.name == MiniLMEncoder.name
    assert np.all((a * b).sum(1) > 0.999)


def test_match_percent_from_constraints_and_text():
    from optifit.search.match import match, text_relevance
    frame = {"brand": "Oakley", "shape": "Round", "material_family": "Titanium", "gender": "Unisex",
             "price": 250, "price_max": 250, "colour_family": "Black"}
    p = parse_query("round titanium for women under $300 in gold")
    m = match(p, frame, text_score=0.55)
    assert m["missed"] == ["Gold colour"] and len(m["met"]) == 4  # Unisex counts for women
    assert m["percent"] == round(100 * (0.6 * 4 / 5 + 0.4 * 1.0))
    assert text_relevance(0.0) == 0 and text_relevance(1.0) == 1
    # free text only: the percentage is the text relevance alone
    assert match(parse_query("elegant"), frame, 0.325)["percent"] == 50
    # an exact model number is a full match
    assert match(parse_query("OX8156"), frame, 0.2, model_hit=True)["percent"] == 100
    assert match(parse_query("over $300"), frame, 0.55)["missed"] == ["Over $300"]


def test_search_hits_carry_match(db, tmp_path):
    r = _engine(db, tmp_path).search("round titanium for women under $300")
    m = r.hits[0].match
    assert 0 <= m["percent"] <= 100 and not m["missed"]
    r = _engine(db, tmp_path).search("cat eye titanium")  # material relaxed, so it is missed
    assert "Titanium" in r.hits[0].match["missed"] and r.hits[0].match["percent"] < 100
