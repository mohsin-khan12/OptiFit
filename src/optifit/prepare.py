"""One command for the website's data: ``uv run optifit-prepare``.

Runs, in order: clean ``products`` into ``frames`` (step 4), seed the sample
reviews (step 5) and build the search index (step 6: embeddings in
data/processed/search_index.npz plus the SQLite FTS5 keyword table).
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
from optifit.search.engine import DEFAULT_INDEX


def main() -> None:
    parser = argparse.ArgumentParser(description="Prepare frames, reviews and the search index.")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--index", type=Path, default=DEFAULT_INDEX)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")

    t = time.time()
    print(f"Cleaned {build_frames(args.db)} frames into 'frames'.")
    print(f"Seeded {seed_reviews(args.db)} sample reviews.")
    from optifit.search.encoders import default_encoder
    from optifit.search.engine import SearchEngine

    if args.index.exists():
        args.index.unlink()  # descriptions may have changed
    engine = SearchEngine(args.db, default_encoder(), args.index)
    print(f"Search index: {len(engine.ids)} frames and {len(engine.review_ids)} reviews "
          f"embedded with {engine.encoder.name} in {time.time() - t:.0f}s.")


if __name__ == "__main__":
    main()
