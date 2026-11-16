"""Step 1 of data preparation: load the raw frames CSV into SQLite, unchanged.

The ``raw_data`` table is an exact, untouched copy of the source CSV:
every column keeps its original header and every value is stored as TEXT
exactly as it appears in the file (empty cells stay empty strings). Cleaning
and normalisation happen in a later step that reads from this table and
writes the ``foundation`` table.

Three bookkeeping columns are added so each row can be traced back:
``raw_id`` (1-based CSV row order), ``source_file`` and ``loaded_at``.

Usage::

    uv run optifit-load-raw                      # defaults below
    uv run optifit-load-raw --csv path.csv --db path.db
"""

from __future__ import annotations

import argparse
import csv
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_CSV = PROJECT_ROOT / "data" / "raw" / "all_brands_optical_frames.csv"
DEFAULT_DB = PROJECT_ROOT / "data" / "optifit.db"
RAW_TABLE = "raw_data"


def _quote(identifier: str) -> str:
    """Quote a column name for SQLite (headers contain spaces, '/', '(' ...)."""
    return '"' + identifier.replace('"', '""') + '"'


def read_csv(csv_path: Path) -> tuple[list[str], list[list[str]]]:
    """Return (header, rows) with every value kept as the original string."""
    with csv_path.open(newline="", encoding="utf-8-sig") as f:
        reader = csv.reader(f)
        header = next(reader)
        rows = [row for row in reader if any(cell.strip() for cell in row)]

    if len(set(header)) != len(header):
        raise ValueError(f"Duplicate column names in {csv_path.name}: {header}")
    for i, row in enumerate(rows, start=2):
        if len(row) != len(header):
            raise ValueError(
                f"{csv_path.name} line {i}: expected {len(header)} columns, got {len(row)}"
            )
    return header, rows


def load_raw(csv_path: Path = DEFAULT_CSV, db_path: Path = DEFAULT_DB) -> int:
    """(Re)create the raw_data table from the CSV. Returns the number of rows loaded.

    The table is dropped and rebuilt each run, so re-running is safe and the
    table always mirrors the current CSV.
    """
    header, rows = read_csv(csv_path)
    loaded_at = datetime.now(timezone.utc).isoformat(timespec="seconds")

    columns_sql = ",\n    ".join(f"{_quote(col)} TEXT" for col in header)
    create_sql = f"""
CREATE TABLE {RAW_TABLE} (
    raw_id INTEGER PRIMARY KEY,
    {columns_sql},
    source_file TEXT NOT NULL,
    loaded_at TEXT NOT NULL
)"""
    insert_cols = ["raw_id", *header, "source_file", "loaded_at"]
    insert_sql = (
        f"INSERT INTO {RAW_TABLE} ({', '.join(_quote(c) for c in insert_cols)}) "
        f"VALUES ({', '.join('?' for _ in insert_cols)})"
    )
    records = [
        (i, *row, csv_path.name, loaded_at) for i, row in enumerate(rows, start=1)
    ]

    db_path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(db_path) as conn:
        conn.execute(f"DROP TABLE IF EXISTS {RAW_TABLE}")
        conn.execute(create_sql)
        conn.executemany(insert_sql, records)
    conn.close()
    return len(records)


def main() -> None:
    parser = argparse.ArgumentParser(description="Load the raw frames CSV into SQLite.")
    parser.add_argument("--csv", type=Path, default=DEFAULT_CSV, help="source CSV file")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB, help="SQLite database file")
    args = parser.parse_args()

    count = load_raw(args.csv, args.db)
    print(f"Loaded {count} rows from {args.csv.name} into {args.db} (table '{RAW_TABLE}').")


if __name__ == "__main__":
    main()
