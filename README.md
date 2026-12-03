# OptiFit

**Discover. Compare. Match.** — a locally runnable web app for discovering and comparing optical frames across brands using normalised factual data.

MAAI-7102 Software Engineering and Programming — Course Project.

## Quick start

Requires [uv](https://docs.astral.sh/uv/) and [Node.js](https://nodejs.org/) 20+ (only to build the web pages).

```bash
uv sync                                   # Python packages (FastAPI, sentence-transformers ...)
uv run optifit-prepare                    # frames table, sample reviews, search index (~1.5 min)
cd frontend && npm install && npm run build && cd ..   # React pages -> frontend/dist
uv run optifit                            # open http://127.0.0.1:8000
```

`uv run optifit` loads the search model (first start downloads all-MiniLM-L6-v2, about 90 MB) and serves the website and the API on port 8000 (`--port` to change). The API docs are at http://127.0.0.1:8000/docs.

**Developing the pages:** keep `uv run optifit` running and, in a second terminal, `cd frontend && npm run dev`, then open http://localhost:5173. Vite reloads on every save and forwards `/api`, `/images` and `/thumbs` to port 8000.

### What the website does

* **Natural-language search** (home page and `/search`): e.g. "lightweight round titanium frames for women under $400". The query is parsed into filters (brand, shape, material, gender, fit, price, smart glasses, blue-light lenses), and the frames that pass are ranked by a hybrid score: `0.55 x cosine(query, product paragraph) + 0.25 x best cosine(query, one of its reviews) + 0.20 x keyword score (SQLite FTS5 BM25) + 1.0 for an exact model number (e.g. OX8156) + 0.12 for a named colour`. Embeddings are all-MiniLM-L6-v2, stored in a NumPy file. If the filters leave nothing, fit, then material, then shape are relaxed and the page says so. Each result says why it matched.
* **Catalogue** (`/frames`): filters for brand, shape, material, gender, fit, colour and price; sorting; colours of one model shown once.
* **Product page** (`/frames/<id>`): image gallery with every view and colourway, measurements, details, other colours, rating summary and reviews.
* **Reviews**: anyone can post a review; it is stored in `reviews` and is searchable at once.
* **Compare** (`/compare`): pick two frames with *Compare* and see them side by side, differences in bold.

## Data preparation

1. **Raw data** — load the source CSV, unchanged, into the `raw_data` table of `data/optifit.db`:

   ```bash
   uv run optifit-load-raw
   ```

   Every CSV column is kept with its original header as TEXT, plus `raw_id`, `source_file` and `loaded_at`. Re-running rebuilds the table.

2. **Product images** — match the files in `Images/<Brand>/` (named `<MODEL>-<COLOUR>-<VIEW>`) to `raw_data` rows and write the `product_images` table:

   ```bash
   uv run optifit-link-images
   ```

   Model numbers and colour codes are compared after upper-casing and dropping spaces, dashes and underscores. It prints the images and products that did not match. In code, `optifit.data.link_images.images_for(raw_id)` returns a product's image paths, thumbnail first. Re-run it after `optifit-load-raw`.

3. **Products table** — keep the five brands chosen in the EDA notebook (Oliver Peoples, Ray-Ban, Oakley, Tom Ford, Garrett Leight), only the products that have images:

   ```bash
   uv run optifit-build-products
   ```

   This re-runs the image linking, then writes `products` (the raw columns plus `image_count` and `thumbnail_path`) and trims `product_images` to those products. It prints the products and image files it left out.

4. **Frames table (cleaning)** — `uv run optifit-clean` writes `frames`, the typed and normalised version of `products` used by the website (one row per product, `id` = `raw_id`):

   * trademark signs dropped (`Holbrook™` → `Holbrook`, `O Matter™` → `O Matter`);
   * `price` / `price_max` as numbers (`465-493` keeps both ends), `price_full` when the notes say "Sale price; full price …";
   * `lens_width`, `bridge`, `temple`, `lens_height` in mm, `frame_width` ≈ 2 × lens + bridge;
   * `shape` folded into families (Rectangular → Rectangle, Pilot/Navigator → Aviator, Phantos → Panto, Soft Square → Square …), the brand's word kept in `shape_detail`;
   * `material` cleaned and `material_family` (Acetate, Plastic, Metal, Titanium, Mixed); `colour_family` (Black, Tortoise, Gold …) from the colour name;
   * `gender` in Men / Women / Unisex / Youth; yes/no columns as 1/0/NULL;
   * `fit` (Narrow / Medium / Wide): the brand's stated fit (Petite → Narrow, Regular/Standard → Medium, Generous → Wide), otherwise from the frame width (≤ 122 mm narrow, ≥ 128 mm wide); `fit_source` says which;
   * `description`: one generated paragraph built only from these fields, embedded for search.

5. **Reviews** — `uv run optifit-seed-reviews` creates `reviews` and fills it with 3,600 **sample** reviews (`is_sample = 1`, shown with a "sample" badge), written deterministically from each frame's facts (weight from material, fit, colour, shape, price, sport collection …) so the semantic search has review text. Re-running replaces the sample reviews and keeps reviews posted on the website.

6. **Search index** — built on first start, or by `optifit-prepare`: product and review embeddings in `data/processed/search_index.npz` and the FTS5 table `frames_fts`. It is rebuilt automatically when the products or the encoder change.

`uv run optifit-prepare` runs steps 4–6 in one go. Set `OPTIFIT_ENCODER=hashing` to use a small offline bag-of-words encoder instead of MiniLM (the tests do this).

## API

| Method | Path | What it returns |
|---|---|---|
| GET | `/api/health` | status, frame and review counts, encoder |
| GET | `/api/facets` | filter values with counts, price range |
| GET | `/api/products` | catalogue; `brand`, `shape`, `material_family`, `gender`, `fit`, `colour_family` (repeatable), `price_min`, `price_max`, `sort` (featured, rating, price_asc, price_desc, name), `group`, `page`, `page_size` |
| GET | `/api/products/{id}` | one frame with images, other colours and rating summary |
| GET | `/api/products/{id}/reviews` | its reviews (`sort` = newest, highest, lowest) |
| POST | `/api/products/{id}/reviews` | add a review: `author`, `rating` 1–5, `body`, optional `title`, `face_width` |
| GET | `/api/compare?ids=1&ids=2` | 2–4 frames side by side |
| GET | `/api/search?q=…` | hybrid search; also accepts the catalogue filters and `limit` |

Images are served at `/images/<Brand>/<file>`; resized WebP copies at `/thumbs/<160|480|960>/<Brand>/<file>` are made on first request and cached in `data/processed/thumbs/`.

## Tests

```bash
uv run pytest
```

Covers loading, image linking, cleaning, review seeding, query parsing, the search engine and every API endpoint (on a small test database with the offline encoder, so no model download is needed).

## Project layout

```
data/raw/            raw source CSVs (as extracted)
data/processed/      normalised outputs (generated, not committed)
src/optifit/data/    data cleaning, normalisation, validation, SQLite loading
src/optifit/api/     FastAPI app and endpoints (app.py)
src/optifit/search/  query parsing, encoders, hybrid search engine
frontend/            React + Vite website (built into frontend/dist, served by FastAPI)
tests/               pytest unit, API and end-to-end tests
notebooks/           evaluation notebooks (precision@5, etc.)
docs/                technical and evaluation documentation
```
