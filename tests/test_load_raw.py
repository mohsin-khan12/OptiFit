"""Tests for loading the raw CSV into the SQLite raw_data table."""

import csv
import sqlite3

import pytest

from optifit.data.load_raw import DEFAULT_CSV, RAW_TABLE, load_raw

HEADER = ["Brand", "Model Number", "Fit / Notes", "Price"]


def _write_csv(path, rows, header=HEADER):
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(header)
        writer.writerows(rows)


def _fetch(db, sql):
    with sqlite3.connect(db) as conn:
        result = conn.execute(sql).fetchall()
    conn.close()
    return result


def test_values_are_stored_unchanged(tmp_path):
    csv_path, db = tmp_path / "frames.csv", tmp_path / "test.db"
    _write_csv(csv_path, [["Oakley", "OX8046", "Fit: Narrow, Adjustable", "135.00"],
                          ["Persol", "PO3007V", "", "0363"]])

    assert load_raw(csv_path, db) == 2
    rows = _fetch(db, f'SELECT raw_id, Brand, "Model Number", "Fit / Notes", Price, source_file '
                      f"FROM {RAW_TABLE} ORDER BY raw_id")
    assert rows == [
        (1, "Oakley", "OX8046", "Fit: Narrow, Adjustable", "135.00", "frames.csv"),
        (2, "Persol", "PO3007V", "", "0363", "frames.csv"),  # empty + leading zero kept
    ]


def test_all_columns_are_text(tmp_path):
    csv_path, db = tmp_path / "frames.csv", tmp_path / "test.db"
    _write_csv(csv_path, [["Oakley", "OX8046", "", "135"]])
    load_raw(csv_path, db)

    types = {name: typ for _, name, typ, *_ in _fetch(db, f"PRAGMA table_info({RAW_TABLE})")}
    assert all(types[col] == "TEXT" for col in HEADER)


def test_reload_replaces_table(tmp_path):
    csv_path, db = tmp_path / "frames.csv", tmp_path / "test.db"
    _write_csv(csv_path, [["A", "1", "", ""], ["B", "2", "", ""]])
    load_raw(csv_path, db)
    _write_csv(csv_path, [["C", "3", "", ""]])

    assert load_raw(csv_path, db) == 1
    assert _fetch(db, f"SELECT Brand FROM {RAW_TABLE}") == [("C",)]


def test_ragged_row_is_rejected(tmp_path):
    csv_path, db = tmp_path / "frames.csv", tmp_path / "test.db"
    _write_csv(csv_path, [["A", "1", ""]])  # one column short
    with pytest.raises(ValueError, match="expected 4 columns"):
        load_raw(csv_path, db)


@pytest.mark.skipif(not DEFAULT_CSV.exists(), reason="project CSV not present")
def test_real_csv_loads_every_row(tmp_path):
    db = tmp_path / "test.db"
    with DEFAULT_CSV.open(newline="", encoding="utf-8-sig") as f:
        reader = csv.reader(f)
        header = next(reader)
        expected = sum(1 for row in reader if any(c.strip() for c in row))

    assert load_raw(DEFAULT_CSV, db) == expected
    cols = [name for _, name, *_ in _fetch(db, f"PRAGMA table_info({RAW_TABLE})")]
    assert cols == ["raw_id", *header, "source_file", "loaded_at"]
