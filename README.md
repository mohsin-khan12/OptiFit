# OptiFit

**Discover. Compare. Match.** A web app for finding and comparing optical frames across brands, using one clean catalogue of their facts and sizes.

MAAI-7102 Software Engineering and Programming, course project.

* **Team:** Mohsin Khan (200010569), sole member.
* **Final report:** [docs/PROJECT_SUMMARY.md](docs/PROJECT_SUMMARY.md) ([PDF](docs/PROJECT_SUMMARY.pdf)).
* **Architecture:** [docs/architecture.png](docs/architecture.png) ([SVG](docs/architecture.svg)): the app, its models, GitHub Actions CI/CD, Render and Hugging Face.
* **Tested on:** Windows, and Linux in the Docker image. Python 3.12, a laptop CPU (no GPU), about 2 GB of free RAM.
* **Paid services:** none required. An optional Anthropic API key turns on the price check and the review summaries.

![OptiFit architecture](docs/architecture.png)

## Quick start

You need [uv](https://docs.astral.sh/uv/) and [Node.js](https://nodejs.org/) 20+ (Node only builds the web pages).

The photos (`Images/`) and the database (`data/optifit.db`) are too big for git. Get them in one of two ways.

**A. From the Hugging Face dataset** (private: ask the owner for access, then use a read token):

```bash
uv sync
cd frontend && npm install && npm run build && cd ..
export OPTIFIT_HF_DATASET=<user>/optifit-data HF_TOKEN=hf_...   # PowerShell: $env:OPTIFIT_HF_DATASET="..."
uv run optifit                       # downloads the data on first start, then serves http://127.0.0.1:8000
```

**B. From the source data**, with the brand photos in `Images/<Brand>/`:

```bash
uv sync
uv run optifit-load-raw              # 1. CSV -> raw_data
uv run optifit-build-products        # 2-3. link photos, keep the five brands -> products
uv run optifit-prepare               # 4-6, 9. clean frames, sample reviews, search index, review insights (~10 min)
uv run optifit-preferred-images      # 7. one front photo per frame (optional, ~25 min)
uv run optifit-silhouettes           # 8. front outlines for Compare (optional, ~10 min)
cd frontend && npm install && npm run build && cd ..
uv run optifit
```

Open http://127.0.0.1:8000 and **log in as `demo` / `demo`**. The API docs are at http://127.0.0.1:8000/docs. The first start downloads the search model (all-MiniLM-L6-v2, about 90 MB). Use `--port` to change the port.

For the price check and review summaries, copy `.env.example` to `.env`, add `ANTHROPIC_API_KEY=sk-ant-...` and restart.

To work on the pages, keep `uv run optifit` running and run `cd frontend && npm run dev`, then open http://localhost:5173 (it forwards `/api`, `/images` and `/thumbs` to port 8000).

## What the website does

* **Login first.** Nothing (pages, API, photos) is reachable before you log in, and there is no sign-up. A `demo` / `demo` account is made at start-up if missing (change it with `OPTIFIT_DEMO_USER` / `OPTIFIT_DEMO_PASSWORD`; an empty `OPTIFIT_DEMO_USER` makes none). Add users on the server with `uv run optifit-add-user <username>`. Passwords are salted scrypt hashes; the login is a signed http-only cookie for 30 days; five wrong passwords lock a username for 15 minutes.
* **Search in plain words** (home page, `/search`), e.g. "lightweight round titanium frames for women under $400". The question is turned into filters (brand, shape, material, gender, fit, weight, price, smart glasses, blue-light lenses), and the frames that pass are ranked by `0.55 x cosine(query, product text) + 0.25 x best cosine(query, a review) + 0.20 x keyword score (FTS5 BM25)`, plus 1.0 for an exact model number and 0.12 for a named colour. If nothing passes, fit, then weight, material and shape are relaxed and the page says so. Each result shows a **% match** (60% from the asked-for details it has, 40% from text closeness) and why it matched.
* **Catalogue** (`/frames`): filters for brand, shape, material, gender, fit, colour, weight, activities, nose pads, price and lens, bridge and temple sizes in mm, with sorting.
* **Product page** (`/frames/<id>`): photos, measurements, other colours, ratings, reviews and review insights (sentiment and themes from a RoBERTa model, and a one-sentence Claude summary when a key is set).
* **Reviews**: stars, comfort, sports use, age group and "look younger / no different / older", with optional text. Posted under the logged-in user and searchable at once.
* **Saved frames** (`/saved`): keep up to 5 with the heart. They are kept per browser (an anonymous `optifit_session` cookie).
* **Price check** (on `/saved`): current AED prices of the saved frames at Yateem Optician, Magrabi and Dubai Optical. See [Price check](#price-check).
* **Compare** (`/compare`): up to five frames side by side, differences in bold, best price, rating and comfort marked. **Front shape** draws the frames' outlines over each other at true size; a shared slider fades between frames, each frame has its own strength slider, a click on a name hides it, and each pair gets a shape-similarity score.

## Data pipeline

All tables live in `data/optifit.db`. Each step is a command; re-running rebuilds its tables.

| Step | Command | What it does |
|---|---|---|
| 1 | `optifit-load-raw` | Loads `data/raw/all_brands_optical_frames.csv` unchanged into `raw_data`. |
| 2 | `optifit-link-images` | Matches `Images/<Brand>/<MODEL>-<COLOUR>-<VIEW>` files to rows (`product_images`). |
| 3 | `optifit-build-products` | Re-links photos and keeps the five brands chosen in the EDA notebook (Oliver Peoples, Ray-Ban, Oakley, Tom Ford, Garrett Leight) that have photos (`products`). |
| 4 | `optifit-clean` | Typed, normalised `frames`: prices (and full price when on sale), sizes in mm, shape, material and colour families, gender, fit (the brand's label, else frame width: ≤ 122 mm narrow, ≥ 128 mm wide), weight class, nose pads, activities and a generated description. |
| 5 | `optifit-seed-reviews` | 3,600 **sample** reviews written from each frame's facts (marked "sample" on the site). Reviews posted on the site are kept. |
| 6 | (in `optifit-prepare` / first start) | Search index: 384-d MiniLM vectors in [sqlite-vec](https://github.com/asg017/sqlite-vec) tables (`vec_products`, `vec_reviews`) and the FTS5 keyword table `frames_fts`. |
| 7 | `optifit-preferred-images` | Picks one front photo per frame (`--set ID=VIEW` to fix one). `optifit-archive-images` moves the other photos to `Images/unused/` (`--restore` brings them back). |
| 8 | `optifit-silhouettes` | Front outlines in mm for Compare (`--set ID=VIEW`, `--only ID`). 1,163 of 1,233 frames have one. |
| 9 | `optifit-insights` | Sentiment (cardiffnlp/twitter-roberta-base-sentiment-latest, ~500 MB) and themes per review sentence (`review_insights`). |

`optifit-prepare` runs steps 4, 5, 6 and 9. `OPTIFIT_ENCODER=hashing` uses a small offline encoder instead of MiniLM, and `OPTIFIT_SENTIMENT=lexicon` a word list instead of RoBERTa (the tests use both).

## Evaluation

Results are in `data/eval/` (run after the data is prepared):

* `uv run optifit-search-eval`: 170 labelled questions (150 descriptive, 20 model-number) from `data/eval/search_queries.csv`, run through OptiFit, a BM25 keyword baseline and two ablations. Precision@5 and nDCG@5 with 95% bootstrap intervals and a paired significance test, on the 148 questions with at least five correct frames: [search_eval.md](data/eval/search_eval.md). OptiFit P@5 0.56 against 0.30 for BM25. `--sample` writes a blind sheet for hand-checking the labels (`manual_check.csv`).
* `uv run optifit-make-queries` regenerates the question set (seed 7102; the committed file is the one used).
* `uv run optifit-fit-eval`: checks the fit labels against the brands' own and runs 120 synthetic shoppers through the search: [fit_eval.md](data/eval/fit_eval.md).
* `uv run optifit-insights-eval`: sentiment and themes against 50 hand-labelled sample reviews: [review_insights_eval.md](data/eval/review_insights_eval.md).

## API

| Method | Path | Returns |
|---|---|---|
| GET | `/api/health` | status, frame and review counts, encoder |
| GET | `/api/facets` | filter values with counts, price and size ranges |
| GET | `/api/products` | catalogue (catalogue filters, `sort`, `page`, `page_size`) |
| GET | `/api/products/{id}` | one frame with photos, colours, ratings and review insights |
| GET / POST | `/api/products/{id}/reviews` | its reviews / add one as the logged-in user |
| GET | `/api/products/{id}/review-summary` | Claude summary (`available: false` without a key) |
| GET | `/api/insights/age` | review sentiment by age group |
| GET | `/api/search?q=…` | hybrid search; also takes the catalogue filters and `limit` |
| GET | `/api/compare?ids=1&ids=2` | 2–5 frames, their outlines and pairwise similarity |
| POST | `/api/auth/login`, `/api/auth/logout` | log in (401, or 429 when locked) / log out |
| GET | `/api/auth/me` | the logged-in user or `null` |
| GET / PUT / DELETE | `/api/favorites[/{id}]` | saved frames (409 past 5) |
| POST | `/api/favorites/price-check` | AED prices of the saved frames (`refresh=true` skips the 4-hour cache) |

Photos are served at `/images/...`, resized WebP copies at `/thumbs/<160|480|960>/...`.

## Price check

The shops' sites are not scraped (Magrabi's terms and Yateem's robots.txt forbid it). Instead, one Claude request per frame (`claude-opus-5-5`) uses Anthropic's web search limited to the three shops' domains and reports retailer, AED price, link and matched model through a strict tool (`src/optifit/pricecheck.py`). The code checks that the link is on that shop's domain and was in the search results and that the model number matches. Results are cached for 4 hours. A check takes 20 to 40 seconds and costs a few cents per frame. Without a key the button explains how to set one up.

## Tests

```bash
uv run playwright install chromium   # once, for the browser tests
cd frontend && npm run build && cd ..   # the browser tests are skipped without a build
uv run pytest                        # unit, API and browser tests (about 1 minute)
uv run pytest tests/e2e --headed     # only the browser tests, visible
```

The tests use a small test catalogue, the offline encoder and a fake Claude client, so they need no model download, key or network. The browser tests click through search, the catalogue, the product page, login and logout, posting a review, saving five frames, the price check and Compare.

## Deployment

One Docker image, tested and built by GitHub Actions, runs on **Render** (main site) and a **Hugging Face Space** (backup). The database and photos come from a private **Hugging Face dataset** at start-up.

* **Docker:** `Dockerfile` stages are `frontend` (builds the pages), `deps` (CPU-only PyTorch and the ONNX MiniLM model baked in), `test` (runs the whole test suite; the build fails if a test fails) and `runtime` (slim, non-root user, health check on `/api/health`, listens on `$PORT`).

  ```bash
  docker compose up --build web                   # http://localhost:8000 with your local data/ and Images/
  docker compose --profile test build tests       # the test suite in the container
  OPTIFIT_HF_DATASET=<user>/optifit-data docker compose --profile hub up web-hub   # data from the Hub, 512 MB like Render
  ```

* **CI/CD** (`.github/workflows/ci-cd.yml`, on every push and pull request): **test** builds the `test` stage; **build** builds the runtime image and smoke-tests `/api/health`, and on `master` pushes it to `ghcr.io/<owner>/optifit`; **deploy-space** uploads the source to the Space when the `HF_TOKEN` secret and `HF_SPACE` variable are set.
* **Render:** `render.yaml` is a Blueprint (New > Blueprint). Free Docker service, `autoDeployTrigger: checksPass`, so a push to `master` deploys only after the checks pass. Set `OPTIFIT_HF_DATASET`, `HF_TOKEN` and optionally `ANTHROPIC_API_KEY`. A free service sleeps after 15 minutes; on wake-up it shows a "waking up" page for about 3 minutes while it loads, so open it before a demo.
* **Hugging Face:** `uv run optifit-hub-export --upload <user>/optifit-data` (write token in `HF_TOKEN`) uploads the database and 960 px WebP photos, without saved frames, the price cache or accounts. Render's disk is wiped on restart, so posted reviews and new accounts (password hashes only) are also written to `reviews/` and `accounts/` in the dataset and restored at start-up. `OPTIFIT_SECRET_KEY` keeps logins valid across restarts.

## Project layout

```
src/optifit/data/        loading, image linking, cleaning, reviews, photos, silhouettes
src/optifit/search/      query parser, encoders, hybrid search, % match
src/optifit/api/         FastAPI app and start-up page
src/optifit/evaluation/  search and fit evaluation
src/optifit/             accounts, insights, price check, Hugging Face (hub.py)
frontend/                React + Vite pages (built into frontend/dist)
data/raw/, data/eval/    source CSV; evaluation questions and results
notebooks/               EDA and brand selection
tests/                   unit, API and browser tests
docs/                    final report and architecture diagram
Dockerfile, docker-compose.yml, render.yaml, .github/workflows/, deploy/   deployment and CI/CD
```
