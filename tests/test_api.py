"""API tests: catalogue, product page, reviews, compare, search and images."""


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
    new = {"author": "Test User", "rating": 5, "title": "Great",
           "body": "Featherweight and the zebrawood temples are gorgeous.", "face_width": "Narrow"}
    r = client.post("/api/products/3/reviews", json=new)
    assert r.status_code == 201
    created = r.json()
    assert created["is_sample"] is False and created["product_id"] == 3
    reviews = client.get("/api/products/3/reviews").json()["items"]
    assert reviews[0]["id"] == created["id"]
    assert client.get("/api/products/3").json()["rating"]["count"] == before + 1
    # the new review is searchable straight away
    top = client.get("/api/search", params={"q": "zebrawood temples"}).json()["items"][0]
    assert top["id"] == 3


def test_post_review_validation(client):
    bad = {"author": "A", "rating": 9, "body": "short"}
    assert client.post("/api/products/3/reviews", json=bad).status_code == 422
    ok = {"author": "Sam", "rating": 4, "body": "Nice frames overall."}
    assert client.post("/api/products/999/reviews", json=ok).status_code == 404


def test_compare(client):
    body = client.get("/api/compare", params={"ids": [1, 5]}).json()
    assert [p["id"] for p in body["items"]] == [1, 5]
    assert client.get("/api/compare", params={"ids": [1]}).status_code == 422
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
