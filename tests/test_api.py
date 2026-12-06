"""API tests: catalogue, product page, reviews, compare, search and images."""

from tests.conftest import log_in_as


def test_health(client):
    body = client.get("/api/health").json()
    assert body["status"] == "ok" and body["frames"] == 7 and body["reviews"] > 0


def test_facets(client):
    f = client.get("/api/facets").json()
    brands = {b["value"]: b["count"] for b in f["brand"]}
    assert brands["Oakley"] == 3 and f["total"] == 7
    assert f["price"] == {"min": 182.5, "max": 455.0}


def test_catalogue_groups_colours_and_paginates(client):
    body = client.get("/api/products", params={"page_size": 3}).json()
    assert body["total"] == 6  # 7 rows, the two Holbrook colours are one card
    assert len(body["items"]) == 3
    all_rows = client.get("/api/products", params={"group": False}).json()
    assert all_rows["total"] == 7


def test_catalogue_filters_and_sort(client):
    body = client.get("/api/products", params={"brand": ["Oakley"], "sort": "price_asc"}).json()
    assert [i["brand"] for i in body["items"]] == ["Oakley", "Oakley"]
    assert body["items"][0]["price"] <= body["items"][1]["price"]
    women = client.get("/api/products", params={"gender": "Women"}).json()
    assert {i["gender"] for i in women["items"]} <= {"Women", "Unisex"}
    cheap = client.get("/api/products", params={"price_max": 200}).json()
    assert all(i["price"] <= 200 for i in cheap["items"])
    card = cheap["items"][0]
    assert card["image"].startswith("/thumbs/480/")


def test_catalogue_rejects_bad_params(client):
    assert client.get("/api/products", params={"sort": "nope"}).status_code == 422
    assert client.get("/api/products", params={"page_size": 1000}).status_code == 422


def test_product_detail(client):
    p = client.get("/api/products/1").json()
    assert p["name"] == "Holbrook" and p["brand"] == "Oakley"
    assert p["images"][0]["url"] == "/images/Oakley/OX8156-1-1.png"
    assert [s["id"] for s in p["siblings"]] == [2]
    assert set(p["rating"]["distribution"]) == {"1", "2", "3", "4", "5"}
    assert client.get("/api/products/424242").status_code == 404


def test_post_review_and_read_back(client):
    before = client.get("/api/products/3").json()["rating"]["count"]
    user = log_in_as(client, "Test_User")
    new = {"author": "Someone Else", "rating": 5, "title": "Great",
           "body": "Featherweight and the zebrawood temples are gorgeous.", "face_width": "Narrow",
           "comfort": 5, "sports_use": 2, "age_effect": "Younger", "age_group": "30-40"}
    r = client.post("/api/products/3/reviews", json=new)
    assert r.status_code == 201
    created = r.json()
    assert created["is_sample"] is False and created["product_id"] == 3
    assert (created["comfort"], created["sports_use"], created["age_effect"]) == (5, 2, "Younger")
    assert created["age_group"] == "30-40"
    # the review is shown under the account's username, whatever "author" says
    assert created["author"] == "Test_User" and created["user_id"] == user["id"]
    reviews = client.get("/api/products/3/reviews").json()["items"]
    assert reviews[0]["id"] == created["id"]
    assert client.get("/api/products/3").json()["rating"]["count"] == before + 1
    # the new review is searchable straight away
    top = client.get("/api/search", params={"q": "zebrawood temples"}).json()["items"][0]
    assert top["id"] == 3


def test_post_review_needs_a_login(client):
    ok = {"rating": 4, "comfort": 4, "age_group": "70+"}
    r = client.post("/api/products/3/reviews", json=ok)
    assert r.status_code == 201 and r.json()["author"] == "demo"
    client.post("/api/auth/logout")
    assert client.post("/api/products/3/reviews", json=ok).status_code == 401
    client.cookies.set("optifit_auth", "0" * 32 + ".99999999999.forged")
    assert client.post("/api/products/3/reviews", json=ok).status_code == 401


def test_post_review_validation(client):
    log_in_as(client)
    bad = {"author": "A", "rating": 9, "body": "short", "comfort": 4}
    assert client.post("/api/products/3/reviews", json=bad).status_code == 422
    ok = {"author": "Sam", "rating": 4, "body": "Nice frames overall.", "comfort": 4, "age_group": "70+"}
    assert client.post("/api/products/999/reviews", json=ok).status_code == 404
    for wrong in ({"comfort": None}, {"comfort": 6}, {"sports_use": 0},
                  {"age_effect": "Ancient"}, {"body": "too short"},
                  {"age_group": None}, {"age_group": "0-10"}, {"age_group": "25"}):
        assert client.post("/api/products/3/reviews", json={**ok, **wrong}).status_code == 422


def test_structured_review_without_text(client):
    """The written part is optional; the ratings alone make a review."""
    log_in_as(client, "Runner")
    r = client.post("/api/products/7/reviews",
                    json={"author": "Runner", "rating": 5, "comfort": 5, "sports_use": 5,
                          "age_effect": "No change", "age_group": "20-30", "body": "   "})
    assert r.status_code == 201 and r.json()["body"] is None
    summary = client.get("/api/products/7").json()["rating"]
    assert 1 <= summary["comfort"] <= 5
    assert summary["sports_use_count"] >= 1 and 1 <= summary["sports_use"] <= 5
    assert set(summary["age_effect"]) == {"Younger", "No change", "Older"}
    assert summary["age_effect"]["No change"] >= 1
    # no words at all: the sentiment falls back to the stars
    by_age = client.get("/api/products/7").json()["insights"]["by_age"]
    assert any(g["age_group"] == "20-30" and g["positive_pct"] > 0 for g in by_age)


def test_fit_attribute_facets_and_filters(client):
    f = client.get("/api/facets").json()
    weights = {w["value"]: w["count"] for w in f["weight_class"]}
    assert weights == {"Light": 4, "Standard": 3}  # O Matter and titanium are light
    assert {a["value"]: a["count"] for a in f["activities"]}["Sport"] == 1
    assert f["measures"]["bridge"] == {"min": 14.0, "max": 23.0}
    light = client.get("/api/products", params={"weight_class": "Light", "group": False}).json()
    assert sorted(i["id"] for i in light["items"]) == [1, 2, 6, 7]
    sport = client.get("/api/products", params={"activities": "Sport"}).json()
    assert [i["id"] for i in sport["items"]] == [7]
    both = client.get("/api/products", params={"activities": ["Sport", "Everyday"]}).json()
    assert both["total"] == 0  # every chosen activity must apply
    wide_bridge = client.get("/api/products", params={"bridge_min": 20}).json()
    assert sorted(i["id"] for i in wide_bridge["items"]) == [3, 6]
    lens = client.get("/api/products", params={"lens_min": 50, "lens_max": 55, "group": False}).json()
    assert sorted(i["id"] for i in lens["items"]) == [1, 4, 5, 7]
    found = client.get("/api/search", params={"q": "frames", "activities": "Sport"}).json()
    assert [i["id"] for i in found["items"]] == [7]
    found = client.get("/api/search", params={"q": "frames", "bridge_min": 20}).json()
    assert sorted(i["id"] for i in found["items"]) == [3, 6]


def test_lightweight_in_query_filters_weight(client):
    body = client.get("/api/search", params={"q": "lightweight frames"}).json()
    assert body["filters"]["weight_class"] == ["Light"]
    assert {i["weight_class"] for i in body["items"]} == {"Light"}
    assert all("Light weight" in i["match"]["met"] for i in body["items"])


def test_favorites_are_per_visitor_and_capped(client):
    empty = client.get("/api/favorites")
    assert empty.json() == {"ids": [], "items": [], "max": 5}
    assert "optifit_session" in empty.cookies or "optifit_session" in client.cookies
    for pid in (1, 3, 4, 5, 6):
        assert client.put(f"/api/favorites/{pid}").status_code == 200
    assert client.put("/api/favorites/3").status_code == 200  # saving twice is harmless
    full = client.put("/api/favorites/7")
    assert full.status_code == 409 and "5" in full.json()["detail"]
    body = client.get("/api/favorites").json()
    assert body["ids"] == [1, 3, 4, 5, 6] and body["items"][0]["brand"] == "Oakley"
    assert client.delete("/api/favorites/4").json()["ids"] == [1, 3, 5, 6]
    assert client.put("/api/favorites/7").json()["ids"] == [1, 3, 5, 6, 7]
    assert client.put("/api/favorites/424242").status_code == 404
    # another visitor (no favourites cookie) starts with an empty list
    client.cookies.delete("optifit_session")
    assert client.get("/api/favorites").json()["ids"] == []


def test_favorites_ignore_a_forged_cookie(client):
    client.cookies.set("optifit_session", "'; DROP TABLE favorites; --")
    r = client.get("/api/favorites")
    assert r.status_code == 200 and r.json()["ids"] == []


def test_compare(client):
    body = client.get("/api/compare", params={"ids": [1, 5]}).json()
    assert [p["id"] for p in body["items"]] == [1, 5]
    assert client.get("/api/compare", params={"ids": [1]}).status_code == 422
    five = client.get("/api/compare", params={"ids": [1, 3, 4, 5, 6]}).json()
    assert [p["id"] for p in five["items"]] == [1, 3, 4, 5, 6]
    assert client.get("/api/compare", params={"ids": [1, 2, 3, 4, 5, 6]}).status_code == 422
    assert client.get("/api/compare", params={"ids": [1, 999]}).status_code == 404


def test_search(client):
    body = client.get("/api/search", params={"q": "round titanium for women under $300"}).json()
    assert body["filters"]["price_max"] == 300 and body["filters"]["shape"] == ["Round"]
    assert [i["id"] for i in body["items"]] == [7]
    item = body["items"][0]
    assert {"score", "why", "variants", "image", "rating"} <= set(item)
    model = client.get("/api/search", params={"q": "OX8156"}).json()
    assert model["items"][0]["model"] == "OX8156"
    # explicit filters from the page combine with the text
    body = client.get("/api/search", params={"q": "glasses", "brand": "Tom Ford"}).json()
    assert {i["brand"] for i in body["items"]} == {"Tom Ford"}


def test_images_and_thumbnails(client):
    assert client.get("/images/Oakley/OX8156-1-1.png").status_code == 200
    r = client.get("/thumbs/160/Oakley/OX8156-1-1.png")
    assert r.status_code == 200 and r.headers["content-type"] == "image/webp"
    assert client.get("/thumbs/123/Oakley/OX8156-1-1.png").status_code == 400
    # an encoded "../" cannot reach files outside Images/
    assert client.get("/thumbs/160/Oakley/..%2F..%2Fsecret.png").status_code == 404
