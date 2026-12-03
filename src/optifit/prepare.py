"""One command for the website's data: ``uv run optifit-prepare``.

Runs, in order: clean ``products`` into ``frames`` (step 4), seed the sample
reviews (step 5) and build the search index (step 6: embeddings in the
sqlite-vec tables vec_products and vec_reviews, plus the FTS5 keyword table,
all inside the same SQLite database), then review sentiment and themes
(``review_insights``).
Steps 1-3 (load raw, link images, build products) are separate commands.
"""

from __future__ import annotations

import argparse
import logging
import time
from pathlib import Path

from optifit.data.clean import build_frames
from optifit.data.load_raw import DEFAULT_DB
from optifit.data.reviews import seed_reviews
from optifit.data.load_raw import PROJECT_ROOT

OLD_INDEX = PROJECT_ROOT / "data" / "processed" / "search_index.npz"  # before sqlite-vec


def main() -> None:
    parser = argparse.ArgumentParser(description="Prepare frames, reviews and the search index.")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")

    t = time.time()
    print(f"Cleaned {build_frames(args.db)} frames into 'frames'.")
    print(f"Seeded {seed_reviews(args.db)} sample reviews.")
    from optifit.search.encoders import default_encoder
    from optifit.search.engine import SearchEngine

    if OLD_INDEX.exists():
        OLD_INDEX.unlink()  # the vectors now live in the database
    engine = SearchEngine(args.db, default_encoder())  # re-embeds whatever changed
    print(f"Search index: {len(engine.ids)} frames and {len(engine.review_ids)} reviews "
          f"embedded with {engine.encoder.name} in {time.time() - t:.0f}s.")
    from optifit.insights import build_insights, default_sentiment

    t = time.time()
    c = build_insights(args.db, default_sentiment(), engine.encoder)
    print(f"Review insights: {c['analysed']} reviews analysed in {time.time() - t:.0f}s "
          f"({c['positive']} positive, {c['neutral']} neutral, {c['negative']} negative).")


if __name__ == "__main__":
    main()
