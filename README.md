# OptiFit

**Discover. Compare. Match.** — a locally runnable web app for discovering and comparing optical frames across brands using normalised factual data.

MAAI-7102 Software Engineering and Programming — Course Project.

## Quick start

Requires [uv](https://docs.astral.sh/uv/) and [Node.js](https://nodejs.org/) 20+ (only to build the web pages).

```bash
uv sync                                   # Python packages (FastAPI, sentence-transformers ...)
uv run optifit-prepare                    # frames, sample reviews, search vectors, review insights (~10 min)
uv run optifit-preferred-images           # one front photo per frame (~25 min, optional)
uv run optifit-silhouettes                # front outlines for Compare (~10 min, optional)
cd frontend && npm install && npm run build && cd ..   # React pages -> frontend/dist
uv run optifit                            # open http://127.0.0.1:8000
```

`uv run optifit` loads the search model (first start downloads all-MiniLM-L6-v2, about 90 MB) and serves the website and the API on port 8000 (`--port` to change). The API docs are at http://127.0.0.1:8000/docs.

**Developing the pages:** keep `uv run optifit` running and, in a second terminal, `cd frontend && npm run dev`, then open http://localhost:5173. Vite reloads on every save and forwards `/api`, `/images` and `/thumbs` to port 8000.

### What the website does

* **Natural-language search** (home page and `/search`): e.g. "lightweight round titanium frames for women under $400". The query is parsed into filters (brand, shape, material, gender, fit, weight ("lightweight"), price, smart glasses, blue-light lenses), and the frames that pass are ranked by a hybrid score: `0.55 x cosine(query, product paragraph) + 0.25 x best cosine(query, one of its reviews) + 0.20 x keyword score (SQLite FTS5 BM25) + 1.0 for an exact model number (e.g. OX8156) + 0.12 for a named colour`. Embeddings are all-MiniLM-L6-v2, stored in the **sqlite-vec** vector store inside `data/optifit.db` (see step 6). If the filters leave nothing, fit, then weight, then material, then shape are relaxed and the page says so. Each result says why it matched.
* **Catalogue** (`/frames`): filters for brand, shape, material, gender, fit, colour, weight, suited activities, nose pads, price, and lens width / bridge / temple ranges in mm; sorting; colours of one model shown once.
* **Product page** (`/frames/<id>`): image gallery with every view and colourway, measurements, details, other colours, rating summary and reviews.
* **Login first**: the site opens on a login screen and nothing else (pages, API, photos) is reachable until you log in. There is **no sign-up**. At start-up a demo account is made if it is missing: username `demo`, password `demo` (change them with `OPTIFIT_DEMO_USER` / `OPTIFIT_DEMO_PASSWORD`; an empty `OPTIFIT_DEMO_USER` makes none). More users are added on the server with `uv run optifit-add-user <username>` (asks for the password; with `OPTIFIT_HF_DATASET` and `HF_TOKEN` set it also writes the account to the dataset backup, so the live site has it after its next restart). Passwords are stored as salted scrypt hashes; a login is an http-only, signed cookie (HMAC-SHA256 with `OPTIFIT_SECRET_KEY`, 30 days); five wrong passwords lock a username for 15 minutes. Reviews are posted under the logged-in username. Saved frames are kept per browser.
* **Reviews**: structured feedback (overall stars, comfort 1–5, sports use 1–5 or left empty, and whether the frames make you look younger, no different or older), with the written text optional. The product page shows the averages; reviews are stored in `reviews` and are searchable at once (the ratings are added to the search text in words).
* **Price check** (on `/saved`): finds current AED prices of the saved frames at three UAE retailers (Yateem Optician, Magrabi, Dubai Optical). See [Price check](#price-check) below.
* **Saved frames** (`/saved`): press the heart on any frame to keep up to 5. No login: the browser gets an anonymous random id in the `optifit_session` cookie and nothing else about the visitor is stored.
* **Compare** (`/compare`): pick up to five frames with *Compare* and see them side by side, differences in bold and the best price, rating and comfort marked. Above the table, **Front shape** draws the frames' front outlines over each other at true size (mm grid), lined up on the bridge, one colour per frame. A slider fades from one frame to the next, a click on a name hides it, and each pair gets a shape-similarity score.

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
   * fit attributes: `weight_class` (Light / Standard / Heavier) with `weight_source` (the source has no weights in grams, so this is the brand's "lightweight" note or an estimate from the material: titanium, O Matter, PEEK, nylon and rimless are light, horn and solid gold heavier); `nose_pad` (Adjustable nose pads, High / Low bridge fit, Universal fit, Keyhole, Saddle, Double bridge) when the brand states it; `activities` (Everyday or Sport, plus Screen work, Driving, Smart audio and camera) from the collection, blue-light lenses, clip-ons and smart frames;
   * `description`: one generated paragraph built only from these fields, embedded for search.

5. **Reviews** — `uv run optifit-seed-reviews` creates `reviews` and fills it with 3,600 **sample** reviews (`is_sample = 1`, shown with a "sample" badge), written deterministically from each frame's facts (weight, fit, colour, shape, price, sport collection …) so the semantic search has review text. Each has `comfort` (follows the rating, weight and fit), `sports_use` (always for sport frames, sometimes for others) and `age_effect`; about one in eight has no text. An older `reviews` table is upgraded in place (comfort = its rating). Re-running replaces the sample reviews and keeps reviews posted on the website.

6. **Search index** — built on first start, or by `optifit-prepare`, all inside `data/optifit.db`:

   * `vec_products` and `vec_reviews`: [sqlite-vec](https://github.com/asg017/sqlite-vec) `vec0` virtual tables of 384-d MiniLM vectors with cosine distance (rowid = frame id / review id). Queries are k-nearest-neighbour `MATCH` searches inside SQLite. `vec_meta` stores the encoder and a fingerprint of the product paragraphs: when either changes the vectors are rebuilt; reviews missing a vector are embedded at start-up, and a posted review is embedded at once.
   * `frames_fts`: the FTS5 keyword table (porter stemming) for model numbers and exact words.

7. **Preferred images** — `uv run optifit-preferred-images` picks one straight-on front photo per frame and stores it in `preferred_images` (`image_path`, `view`, `front_score`, `source` auto/manual, `confidence` clear/unclear). It also sets `frames.thumbnail_path` to it, so cards, Compare and the first photo of the product gallery use it; `optifit-prepare` keeps it when it rebuilds `frames`.

   * *Choice:* the shown colour's first eight photos (videos skipped) are scored like the silhouette front view. The brand's usual front view wins if it scores at least 0.5 (Oakley, Ray-Ban and Oliver Peoples view 2, Garrett Leight view 1; Tom Ford has no fixed habit), because a view from above or from behind can score as high as the front. Otherwise the best score wins; under 0.5 the pick is marked *unclear*.
   * *Fixes:* `--set ID=VIEW` saves a manual choice in `data/silhouette_overrides.csv` (shared with the silhouettes) and redoes that frame.
   * *Set aside the rest:* `uv run optifit-archive-images` moves every other photo to `Images/unused/<Brand>/` (nothing is deleted), lists each move in `Images/unused/manifest.csv` and drops those photos from `product_images`, so the site shows only the preferred photo. `--restore` moves them back and relinks. `Images/unused` is never read as a brand. Done on 4 Dec 2026: 10,301 photos (4.9 GB) moved, 1,233 kept (about 460 MB).
   * *Current build:* all 1,233 frames have one. 3 Ray-Ban picks were views from above and were set by hand (363, 417, 546). 3 Tom Ford rimless frames are marked unclear (138, 141, 207), but checked by eye they show the front.

8. **Silhouettes** — `uv run optifit-silhouettes` fills `silhouettes` (one row per frame) offline, in about 10 minutes on 4 processes:

   * *Front photo:* the first four photos of the shown colour (or the first colourway when none is flagged) are cut out and scored; a straight-on front is wide, left-right symmetric and has two lens openings. The brand's usual front view gets a small bonus.
   * *Cut-out:* pixels clearly unlike the background colour (read from the image border), gaps closed, largest piece kept. Each lens is the convex hull of the background the rim encloses, so a temple seen through the lens does not split it. The mirror reflection under many product shots is cut off just below the lenses.
   * *Outline and scale:* the outer edge plus both lens edges, 600 points, scaled with the brand's lens width over the lens openings' pixel width and centred on the bridge (x = 0 between the lenses, y = 0 mid-lens, y up). Frames without closed rims are scaled by frame width (2 × lens + bridge, + 8 % for the hinges) and marked *rough*. Outlines that come out implausibly sized (not 95–175 × 20–80 mm) are dropped.
   * *Wrong front photo:* `uv run optifit-silhouettes --set 611=3` uses photo 3 as the front of frame 611, saves it in `data/silhouette_overrides.csv` and rebuilds that frame; `--only ID` rebuilds single frames.
   * *Similarity:* symmetric Chamfer distance between two outlines (mean distance to the nearest point on the other, in mm), shown as 100 × 2^(−gap / 2 mm): identical 100 %, 2 mm apart 50 %.

   Current build: 1,163 of 1,233 frames have an outline (1,036 good, 127 rough); 70 have none (45 of them Oakleys, mostly sport and rimless frames whose cut-out failed).

9. **Review intelligence** — `uv run optifit-insights` (part of `optifit-prepare`) fills `review_insights`, one row per review; reviews posted on the site are analysed when saved.

   * *Sentiment:* the local model [cardiffnlp/twitter-roberta-base-sentiment-latest](https://huggingface.co/cardiffnlp/twitter-roberta-base-sentiment-latest) (RoBERTa, positive / neutral / negative, ~500 MB, downloaded once). The title and text get one label; each sentence of the text gets its own too, so a 4-star review can still carry a complaint. Distinct texts are scored once (the sample reviews repeat sentences), about 6 minutes for all 3,600 on a CPU.
   * *Themes:* each sentence is tagged comfort, fit, weight, durability, style or value by cosine similarity (MiniLM, the search model) to a few example sentences per theme, backed by a short keyword list. Bump `THEMES_VERSION` after changing them and every review is re-analysed.
   * *Age groups:* the review form asks for the reviewer's age group (10–20, 20–30 … 60–70, 70 and over; required) instead of a title, and "do they make you look younger / no different / older" is a three-step slider (optional). Sample reviews get an age group drawn per review id, weighted towards 20–50; it is random, so the sample data shows no real difference between ages. `GET /api/insights/age` gives the split over all frames.
   * *Product page:* "Review insights" shows % positive / neutral / negative, the most praised and most criticised themes with the most repeated sentence as a quote, a bar per theme split by sentiment, and a "By age group" table (sentiment, most liked and main complaint per age group). Each review shows its label and age group. A review with no words at all takes its sentiment from its stars. Compare gets "Reviews positive", "Main praise" and "Main complaint" rows.
   * *Claude summary (optional):* with `ANTHROPIC_API_KEY` set, the product page also shows a one-sentence summary of the reviews written by Claude, cached in `review_summaries` until the frame gets a new review. Without a key it is simply not shown.
   * *Evaluation:* `uv run optifit-insights-eval` compares the models with 50 hand-labelled reviews (`data/eval/review_labels.csv`, 10 per star rating) and writes [docs/review_insights_eval.md](docs/review_insights_eval.md). `OPTIFIT_SENTIMENT=lexicon` swaps the model for a small word list (tests, offline).

`uv run optifit-prepare` runs steps 4–6 and 8 in one go. Set `OPTIFIT_ENCODER=hashing` to use a small offline bag-of-words encoder instead of MiniLM (the tests do this).

## API

| Method | Path | What it returns |
|---|---|---|
| GET | `/api/health` | status, frame and review counts, encoder |
| GET | `/api/facets` | filter values with counts (incl. `weight_class`, `nose_pad`, `activities`), price range, `measures` (lens, bridge, temple ranges) |
| GET | `/api/products` | catalogue; `brand`, `shape`, `material_family`, `gender`, `fit`, `colour_family`, `weight_class`, `nose_pad`, `activities` (repeatable; a frame must suit every activity), `price_min`, `price_max`, `lens_min`/`lens_max`, `bridge_min`/`bridge_max`, `temple_min`/`temple_max` (mm), `sort` (featured, rating, price_asc, price_desc, name), `group`, `page`, `page_size` |
| GET | `/api/products/{id}` | one frame with images, other colours and rating summary (average, distribution, comfort, sports use, age-effect counts) and review insights (sentiment mix, themes, top praise and complaints) |
| GET | `/api/products/{id}/reviews` | its reviews (`sort` = newest, highest, lowest) |
| POST | `/api/auth/login` | log in (401 wrong details, 429 after five wrong passwords) |
| POST | `/api/auth/logout` | log out |
| GET | `/api/auth/me` | the logged-in user, or `null` |
| POST | `/api/products/{id}/reviews` | add a review as the logged-in user: `rating` 1–5, `comfort` 1–5; optional `sports_use` 1–5, `age_effect` (Younger, No change, Older), `body` (10+ characters), `title`, `face_width` |
| GET | `/api/products/{id}/review-summary` | one-sentence Claude summary of the reviews (`available: false` without an API key) |
| GET | `/api/compare?ids=1&ids=2` | 2–5 frames side by side, plus `silhouettes` (points in mm) and `similarity` per pair |
| GET | `/api/search?q=…` | hybrid search; also accepts the catalogue filters and `limit` |
| GET | `/api/favorites` | this visitor's saved frames (`ids`, `items`, `max` = 5) |
| PUT | `/api/favorites/{id}` | save a frame; 409 when 5 are already saved, 404 for an unknown frame |
| DELETE | `/api/favorites/{id}` | remove a saved frame |
| POST | `/api/favorites/price-check` | AED prices of the saved frames at the three retailers (`refresh=true` skips the 4-hour cache) |

Images are served at `/images/<Brand>/<file>`; resized WebP copies at `/thumbs/<160|480|960>/<Brand>/<file>` are made on first request and cached in `data/processed/thumbs/`.

## Price check

The **Price check** button on the Saved page looks up each saved frame at Yateem Optician (yateem.com), Magrabi (magrabi.com) and Dubai Optical (dubaioptical.com). The shops' own sites are not scraped: Magrabi's terms forbid automated collection and Yateem's robots.txt blocks its search and API. Instead, one Claude API request per frame (`claude-opus-5-5`, all frames in parallel) uses Anthropic's server-side **web search**, limited to those three domains, and reports its findings through a strict `report_prices` tool: retailer, AED price, product link, matched model and colour, and confidence (`src/optifit/pricecheck.py`).

The answer is checked in code before it is shown: the link must be on that shop's domain and among the pages the search returned (otherwise confidence is lowered), the matched model number must equal the frame's, and prices must be positive. Each price is shown with its link, the time it was checked and a note that it came from web search; shops without the frame show "Not found", failures show "Couldn't check". Results are cached in the `price_checks` table for 4 hours. A check takes about 20 to 40 seconds and costs a few cents per frame.

Setup: put your Anthropic API key in a `.env` file in the project root (it is git-ignored), then restart `uv run optifit`:

```
ANTHROPIC_API_KEY=sk-ant-...
```

`.env.example` shows the format. Without a key the button explains how to set it up. The tests use a recorded fake client, so they need no key or network.

## Tests

```bash
uv run pytest                    # everything: unit, API and browser tests (~1 min)
uv run pytest tests/e2e          # only the browser tests (add --headed to watch them)
```

The first time, install the browser for the end-to-end tests: `uv run playwright install chromium` (about 150 MB), and build the pages (`cd frontend && npm run build`); without a build the browser tests are skipped.

**Browser tests** (`tests/e2e`, pytest-playwright with Chromium) start the real website, the built React pages and the API, on a small test catalogue in a background thread, and click through the main journeys: describing frames in the search box, ticking a fit filter in the catalogue, the product page with its review insights, the login screen (shown first at any address, no sign-up, a refused login, the demo login opening the page asked for, logging out), posting a structured review (stars, age group, the younger / older slider), saving five favourites and being stopped at a sixth, the price check (with a fake Claude client, so no key or network is needed), Compare with the silhouette overlay (fade slider, hiding a frame, similarity) and the catalogue's compare buttons.

The other tests cover loading, image linking, cleaning and fit attributes, structured review seeding and the table upgrade, query parsing, the sqlite-vec vector store, the search engine and every API endpoint including favourites (on a small test database with the offline encoder, so no model download is needed).

## Deployment

The site runs from one Docker image, tested and built by GitHub Actions, served by **Render** (main URL) and a **Hugging Face Space** (backup with more memory). The data that is too big for git, the database and the 1,233 photos, lives in a **Hugging Face dataset** that the container downloads when it starts.

```mermaid
flowchart LR
    dev["git push master"] --> gha
    subgraph gha["GitHub Actions (ci-cd.yml)"]
        t["test: docker build --target test<br/>pytest + Playwright in the container"] --> b["build: runtime image,<br/>smoke test /api/health"]
        b --> ghcr[("GHCR image<br/>optifit:latest")]
        b --> sp["deploy-space:<br/>push source to HF Space"]
    end
    gha -- "checks pass" --> render["Render web service<br/>(render.yaml, Docker, free plan)"]
    sp --> space["Hugging Face Space<br/>(Docker, same image)"]
    subgraph hub["Hugging Face Hub"]
        ds[("dataset: data/optifit.db<br/>Images/*.webp, reviews/*.jsonl, accounts/*.jsonl")]
        m[("models: all-MiniLM-L6-v2,<br/>twitter-roberta sentiment")]
    end
    ds -- "download at start-up" --> render & space
    render & space -- "back up posted reviews" --> ds
    m -- "baked into image / loaded on demand" --> render & space
    user(("visitor")) --> render & space
```

### Docker

* `Dockerfile` has four stages: **frontend** (Node builds the React pages), **deps** (uv installs the locked packages with the CPU-only PyTorch wheel, set in `pyproject.toml`, and bakes the ONNX export of the MiniLM search model into the image), **test** (adds pytest and Chromium and runs the whole test suite; the build fails if a test fails) and **runtime** (slim Python image, non-root user `optifit` with uid 1000, `HEALTHCHECK` on `/api/health`, listens on `$PORT`).
* `.dockerignore` keeps the photos, the database, `.venv` and `node_modules` out of the build context.
* `docker-compose.yml`:

```bash
docker compose up --build web                    # http://localhost:8000 with your local data/ and Images/
docker compose --profile test build tests        # the test suite inside the container
OPTIFIT_HF_DATASET=you/optifit-data docker compose --profile hub up web-hub   # data from the Hub, 512 MB limit like Render
```

On Windows, Docker Desktop keeps its images in a virtual disk on C: by default (about 3 GB for this project). To keep it off C:, move it under Docker Desktop > Settings > Resources > Advanced > Disk image location.

### Hugging Face

* **Dataset** (private): `uv run optifit-hub-export --upload <user>/optifit-data` (with `HF_TOKEN` set to a write token) resizes the photos to 960 px WebP (about 480 MB down to a small fraction), copies the database with the image paths pointed at the WebP files and the visitor tables (favourites, price cache) emptied, and uploads both. Without `--upload` it only writes `build/hub/`.
* **Start-up download**: when `OPTIFIT_HF_DATASET` is set and `data/optifit.db` is missing, `optifit` downloads the dataset first (`src/optifit/hub.py`).
* **Models**: the search model all-MiniLM-L6-v2 comes from the Hub at image build time, as the ONNX export its repository publishes. The image runs it with ONNX Runtime (`OPTIFIT_ENCODER=onnx`): the vectors are the same as PyTorch's (cosine > 0.9999, tested), but start-up never imports PyTorch, which alone took about 5 minutes on Render's 0.1 CPU. The sentiment model `cardiffnlp/twitter-roberta-base-sentiment-latest` is loaded from the Hub when a review is posted; the sample reviews' insights are already in the database.
* **Space**: GitHub Actions uploads the source with `deploy/hf-space/README.md` as the Space card (`sdk: docker`, `app_port: 8000`). Set the repository secret `HF_TOKEN` and the repository variable `HF_SPACE` (e.g. `you/optifit`) to turn it on.

### Render

`render.yaml` is a Blueprint: in Render choose **New > Blueprint** and this repository. It is a free Docker web service with health check `/api/health` and `autoDeployTrigger: checksPass`, so a push to `master` deploys only after the GitHub Actions checks pass. Fill in `OPTIFIT_HF_DATASET` and `HF_TOKEN` when asked (and optionally `ANTHROPIC_API_KEY`).

**Cold start.** A free Render service sleeps after 15 minutes without visitors. `optifit` opens the port at once (`src/optifit/api/warmup.py`): while the data and model load, pages show a "waking up" page that reloads itself, the API answers 503 with `Retry-After`, and `/api/health` reports `starting`. Measured in Docker at Render's limits (0.1 CPU, 512 MB): the site is ready after about 3 minutes instead of nearly 10, and uses about 225 MB instead of 415 MB. Render's real CPU is somewhat faster than this test, so expect a little less there. Open the site a couple of minutes before a demo.

### Posted reviews and Render's disk

Render's free plan has no persistent disk: the SQLite file is rebuilt from the dataset on every restart, and a free service restarts after 15 minutes without visitors. So that posted reviews are not lost, each new review is also appended to `reviews/<OPTIFIT_INSTANCE>.jsonl` in the dataset (Render writes `render.jsonl`, the Space `space.jsonl`), and on start-up the reviews from all those files are put back before the search index loads. This needs `HF_TOKEN` to have write access to the dataset. User accounts are kept the same way in `accounts/<OPTIFIT_INSTANCE>.jsonl` (username, scrypt password hash and creation time, never a password), and `OPTIFIT_SECRET_KEY` (generated once by Render, see `render.yaml`) keeps login cookies valid across restarts; without it a random key is made at start-up and everyone is logged out on restart. The published database copy never contains the `users` table. Saved frames (favourites) are not backed up: they are tied to a browser cookie and are fine to lose. A paid Render disk or a hosted database would replace this if the site ever had real traffic.

### CI/CD

`.github/workflows/ci-cd.yml` runs on every push and pull request:

1. **test**: builds the `test` stage, so the unit, API and Playwright tests run inside the same image the site runs in.
2. **build**: builds the runtime image, starts it on the tests' small catalogue and waits for `/api/health`; on `master` pushes it to `ghcr.io/<owner>/optifit` (tags `latest` and `sha-<commit>`).
3. **deploy**: Render deploys itself once the checks pass; the **deploy-space** job pushes the same source to the Hugging Face Space.

## Project layout

```
data/raw/            raw source CSVs (as extracted)
data/processed/      normalised outputs (generated, not committed)
src/optifit/data/    data cleaning, normalisation, validation, SQLite loading
src/optifit/api/     FastAPI app and endpoints (app.py)
src/optifit/search/  query parsing, encoders, hybrid search engine
frontend/            React + Vite website (built into frontend/dist, served by FastAPI)
src/optifit/hub.py   Hugging Face dataset export, start-up download, review backup
Dockerfile, docker-compose.yml, render.yaml, .github/workflows/   deployment and CI/CD
deploy/              Hugging Face Space card, CI smoke-test helper
tests/               pytest unit, API and end-to-end tests
notebooks/           evaluation notebooks (precision@5, etc.)
docs/                technical and evaluation documentation
```
