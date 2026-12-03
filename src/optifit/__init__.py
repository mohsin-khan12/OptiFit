"""OptiFit: discover, compare and match optical frames."""

from __future__ import annotations


def main() -> None:
    """Run the website: ``uv run optifit [--host 127.0.0.1] [--port 8000]``."""
    import argparse
    import logging

    import uvicorn

    parser = argparse.ArgumentParser(description="Run the OptiFit website.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    print("Loading the search model and index (first run embeds every product, ~1 min) ...")
    from optifit.api.app import create_app

    app = create_app()
    print(f"OptiFit is ready at http://{args.host}:{args.port}")
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")
