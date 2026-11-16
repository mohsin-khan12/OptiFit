# OptiFit

**Discover. Compare. Match.** — a locally runnable web app for discovering and comparing optical frames across brands using normalised factual data.

MAAI-7102 Software Engineering and Programming — Course Project.

## Setup

Requires [uv](https://docs.astral.sh/uv/).

```bash
uv sync
uv run optifit
```

## Data preparation

1. **Raw data** — load the source CSV, unchanged, into the `raw_data` table of `data/optifit.db`:

   ```bash
   uv run optifit-load-raw
   ```

   Every CSV column is kept with its original header as TEXT, plus `raw_id`, `source_file` and `loaded_at`. Re-running rebuilds the table.

2. **Foundation table** — cleaning/normalisation rules: _to be defined_.

## Tests

```bash
uv run pytest
```

## Project layout

```
data/raw/            raw source CSVs (as extracted)
data/processed/      normalised outputs (generated, not committed)
src/optifit/data/    data cleaning, normalisation, validation, SQLite loading
src/optifit/api/     FastAPI app and endpoints
src/optifit/search/  semantic search + keyword baseline
src/optifit/web/     browser interface (templates / static)
tests/               pytest unit, API and end-to-end tests
notebooks/           evaluation notebooks (precision@5, etc.)
docs/                technical and evaluation documentation
```
