"""OptiFit: discover, compare and match optical frames."""

from __future__ import annotations


def main() -> None:
    """Run the website: ``uv run optifit [--host 127.0.0.1] [--port 8000]``.

    In a container the defaults come from ``HOST`` and ``PORT``. With
    ``OPTIFIT_HF_DATASET`` set, a missing database and photos are first
    downloaded from that Hugging Face dataset (see optifit.hub).
    """
    import argparse
    import logging
    import os

    import uvicorn

    parser = argparse.ArgumentParser(description="Run the OptiFit website.")
    parser.add_argument("--host", default=os.environ.get("HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", 8000)))
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    from optifit.api.warmup import Warmup

    def load():
        from optifit import hub

        hub.fetch()
        from optifit.api.app import create_app

        return create_app(backup=hub.ReviewBackup.from_env())

    # The port opens at once with a "starting up" page; the site loads behind it.
    print("Loading the data, search model and index (first run embeds every product, ~1 min) ...")
    print(f"OptiFit will be at http://{args.host}:{args.port}")
    uvicorn.run(Warmup(load), host=args.host, port=args.port, log_level="warning")
