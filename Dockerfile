# syntax=docker/dockerfile:1.7
#
# OptiFit: one image for local runs, CI, Render and the Hugging Face Space.
#
#   docker build -t optifit .                 # the website (last stage, "runtime")
#   docker build --target test .              # runs the whole test suite; fails the build if a test fails
#
# Stages: frontend (Node builds the React pages) -> deps (uv installs the locked
# Python packages, CPU-only PyTorch) -> test (adds pytest + Chromium, runs the
# tests) / runtime (slim, non-root, only what the site needs).
# The database and photos are not baked in: at start-up they are downloaded from
# the Hugging Face dataset named by OPTIFIT_HF_DATASET (or mounted, see compose).

ARG PYTHON_VERSION=3.12

# ---------------------------------------------------------------- frontend
FROM node:22-alpine AS frontend
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN --mount=type=cache,target=/root/.npm npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# -------------------------------------------------------------------- deps
FROM ghcr.io/astral-sh/uv:python${PYTHON_VERSION}-bookworm-slim AS deps
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    HF_HOME=/app/.cache/huggingface
WORKDIR /app
# Dependencies first (cached until pyproject.toml or uv.lock change), then the code.
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    uv sync --frozen --no-install-project --no-default-groups
COPY pyproject.toml uv.lock README.md ./
COPY src/ src/
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-default-groups
# Bake the search model (all-MiniLM-L6-v2 as ONNX, ~90 MB, from its Hub repo) into
# the image, so a start-up neither downloads it nor imports PyTorch.
RUN .venv/bin/python -c "from huggingface_hub import hf_hub_download as get; \
[get('sentence-transformers/all-MiniLM-L6-v2', f) for f in ('onnx/model.onnx', 'tokenizer.json')]"

# -------------------------------------------------------------------- test
FROM deps AS test
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-default-groups --group dev
ENV PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
# Playwright's bundled Node needs libatomic; --with-deps adds Chromium's libraries.
RUN apt-get update && apt-get install -y --no-install-recommends libatomic1 \
    && .venv/bin/playwright install --with-deps chromium \
    && rm -rf /var/lib/apt/lists/*
COPY data/ data/
COPY tests/ tests/
COPY --from=frontend /web/dist frontend/dist
# Offline encoder and word-list sentiment, as in the tests' own fixtures.
ENV OPTIFIT_ENCODER=hashing OPTIFIT_SENTIMENT=lexicon
RUN .venv/bin/pytest -q -p no:cacheprovider --junitxml=/app/test-results.xml

# ----------------------------------------------------------------- runtime
FROM python:${PYTHON_VERSION}-slim-bookworm AS runtime
LABEL org.opencontainers.image.title="OptiFit" \
      org.opencontainers.image.description="Discover, compare and match optical frames" \
      org.opencontainers.image.source="https://github.com/mohsin-khan12/OptiFit"
# uid 1000: Hugging Face Spaces run containers as this user.
RUN useradd --create-home --uid 1000 optifit
ENV PATH=/app/.venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    HF_HOME=/app/.cache/huggingface \
    HOST=0.0.0.0 \
    PORT=8000 \
    MALLOC_ARENA_MAX=2 \
    OMP_NUM_THREADS=1 \
    TOKENIZERS_PARALLELISM=false \
    OPTIFIT_ENCODER=onnx
# The search model runs on ONNX Runtime, so start-up never imports PyTorch: that
# import alone took nearly 5 minutes on Render's 0.1 CPU. PyTorch stays installed
# for the optional RoBERTa sentiment (OPTIFIT_SENTIMENT=roberta, on the Space).
WORKDIR /app
COPY --from=deps --chown=optifit:optifit /app /app
COPY --from=frontend --chown=optifit:optifit /web/dist frontend/dist
COPY --chown=optifit:optifit data/silhouette_overrides.csv data/silhouette_overrides.csv
RUN mkdir -p data/processed Images && chown -R optifit:optifit data Images
USER optifit
EXPOSE 8000
# The port opens at once (optifit.api.warmup), so the health check answers early.
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD python -c "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\", \"8000\")}/api/health', timeout=4)" || exit 1
CMD ["optifit"]
