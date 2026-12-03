"""Silhouettes: segmentation, lens finding, mm scaling, view choice, similarity, API."""

import sqlite3

import numpy as np
import pytest
from PIL import Image, ImageDraw

from optifit.data import silhouettes as sil

LENS_PX, BRIDGE_PX, RIM = 220, 70, 14
TOP, HEIGHT = 120, 150


def draw_front(path, reflection=True, temple=True, shift=0):
    """A synthetic product photo: two rimmed lenses joined by a bridge, on light grey.

    Optionally a temple seen through the left lens (a diagonal bar) and a faint
    upside-down reflection under the frame, as many brand photos show.
    """
    img = Image.new("RGB", (800, 500), (242, 242, 242))
    d = ImageDraw.Draw(img)
    cx = 400 + shift
    left = (cx - BRIDGE_PX // 2 - LENS_PX, TOP, cx - BRIDGE_PX // 2, TOP + HEIGHT)
    right = (cx + BRIDGE_PX // 2, TOP, cx + BRIDGE_PX // 2 + LENS_PX, TOP + HEIGHT)
    for box in (left, right):
        # the rim drawn outside the lens opening, so the opening is LENS_PX wide
        d.rounded_rectangle((box[0] - RIM, box[1] - RIM, box[2] + RIM, box[3] + RIM), 40, fill=(30, 30, 30))
        d.rounded_rectangle(box, 30, fill=(242, 242, 242))
    d.rectangle((left[2], TOP + 20, right[0], TOP + 20 + RIM), fill=(30, 30, 30))  # bridge
    if temple:
        d.line((left[0] + 20, TOP + 10, left[2] - 30, TOP + HEIGHT - 10), fill=(30, 30, 30), width=10)
    if reflection:
        bottom = TOP + HEIGHT + RIM
        frame = img.crop((0, TOP - RIM, 800, bottom)).transpose(Image.FLIP_TOP_BOTTOM)
        faded = Image.blend(Image.new("RGB", frame.size, (242, 242, 242)), frame, 0.45)
        img.paste(faded.crop((0, 0, 800, 90)), (0, bottom))
    img.save(path)


def draw_side(path):
    img = Image.new("RGB", (800, 500), (255, 255, 255))
    d = ImageDraw.Draw(img)
    d.rectangle((150, 200, 700, 215), fill=(30, 30, 30))  # a temple seen from the side
    d.ellipse((100, 150, 180, 300), outline=(30, 30, 30), width=12)
    img.save(path)


def test_segment_cuts_reflection_and_finds_lenses(tmp_path):
    draw_front(tmp_path / "f.png")
    mask = sil.segment(sil.load_rgb(tmp_path / "f.png", 800))
    rows = np.flatnonzero(mask.any(axis=1))
    assert rows[-1] < TOP + HEIGHT + RIM + 0.15 * HEIGHT  # the reflection is gone
    lenses = sil.lens_regions(mask)
    assert lenses is not None
    for lens in lenses:
        x0, x1, y0, y1 = sil._box(lens)
        assert abs((x1 - x0 + 1) - LENS_PX) <= 4
        assert abs((y1 - y0 + 1) - HEIGHT) <= 4
    # the temple cuts the left opening in two, but it is still one whole lens
    assert abs(lenses[0].sum() - lenses[1].sum()) < 0.05 * lenses[1].sum()


def test_silhouette_scaled_and_centred_on_bridge(tmp_path):
    draw_front(tmp_path / "f.png", shift=40)
    frame = {"id": 1, "brand": "Ray-Ban", "lens_width": 50, "bridge": 16}
    s = sil.silhouette_for(frame, [(1, "Images/f.png")], tmp_path)
    assert s["scale_method"] == "lens" and s["quality"] == "good"
    mm_per_px = 50 / LENS_PX
    assert s["width_mm"] == pytest.approx((2 * LENS_PX + BRIDGE_PX + 2 * RIM) * mm_per_px, abs=1.5)
    pts = np.array(__import__("json").loads(s["points"]))
    assert len(pts) == sil.N_POINTS
    assert abs(pts[:, 0].max() + pts[:, 0].min()) < 1.0  # x = 0 in the middle of the bridge
    assert abs(pts[:, 1].max() + pts[:, 1].min()) < 1.5  # y = 0 at mid lens height


def test_front_view_is_picked_and_override_wins(tmp_path):
    draw_side(tmp_path / "side.png")
    draw_front(tmp_path / "front.png")
    frame = {"id": 1, "brand": "Tom Ford", "lens_width": 50, "bridge": 16}
    images = [(1, "Images/side.png"), (2, "Images/front.png")]
    assert sil.silhouette_for(frame, images, tmp_path)["view"] == 2
    forced = sil.silhouette_for(frame, images, tmp_path, force_view=1)
    assert forced is None or (forced["view"] == 1 and forced["source"] == "manual")
    sil.write_override(7, 2, tmp_path / "o.csv")
    sil.write_override(3, 1, tmp_path / "o.csv")
    assert sil.read_overrides(tmp_path / "o.csv") == {3: 1, 7: 2}


def test_no_frame_in_photo_gives_none(tmp_path):
    Image.new("RGB", (600, 300), (20, 20, 20)).save(tmp_path / "blank.png")
    assert sil.silhouette_for({"id": 1, "lens_width": 50}, [(1, "Images/blank.png")], tmp_path) is None


def test_similarity():
    t = np.linspace(0, 2 * np.pi, 300, endpoint=False)
    ring = np.stack([25 * np.cos(t), 20 * np.sin(t)], axis=1)
    assert sil.similarity(ring, ring) == {"gap_mm": 0.0, "score": 100}
    moved = sil.similarity(ring, ring + [2.0, 0])
    assert 40 <= moved["score"] <= 85
    assert sil.similarity(ring, ring * 1.5)["score"] < moved["score"]


def test_build_and_compare_api(db, images, client):
    for pid, brand, model in [(1, "Oakley", "OX8156"), (5, "Tom Ford", "FT5401")]:
        draw_front(images / brand / f"{model}-{pid}-1.png")
    counts = sil.build_silhouettes(db, images, workers=1)
    assert counts["frames"] == 7 and counts["built"] == 2 and counts["good"] == 2
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM silhouettes").fetchone()[0] == 2

    body = client.get("/api/compare", params={"ids": [1, 5, 3]}).json()
    assert set(body["silhouettes"]) == {"1", "5"}
    assert len(body["silhouettes"]["1"]["points"]) == sil.N_POINTS
    (pair,) = body["similarity"]
    assert (pair["a"], pair["b"]) == (1, 5)
    # same drawing, lens 55 vs 52 mm: alike but not identical
    assert 30 < pair["score"] < 100

    # rebuilding one frame keeps the others
    assert sil.build_silhouettes(db, images, only=[1], workers=1)["built"] == 1
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM silhouettes").fetchone()[0] == 2


def test_compare_without_silhouettes_table(client):
    body = client.get("/api/compare", params={"ids": [1, 5]}).json()
    assert body["silhouettes"] == {} and body["similarity"] == []
