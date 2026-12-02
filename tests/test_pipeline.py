"""Automated tests for pipeline.py.

Each test feeds a small, fixed input to one pipeline function and asserts that
the result equals a known correct value. Sections follow the required cases:
extraction, transformation, invalid or missing data, loading, complete pipeline,
plus the optional MySQL load.

Run inside the container:  docker run --rm airports-etl python -m pytest -v
"""

import json
import os
from pathlib import Path

import pytest

import pipeline

ROOT = Path(__file__).resolve().parent.parent
# In the container the sample lives in /data; on the host it is data/sample
SAMPLE_DIR = Path("/data") if Path("/data/airports.csv").exists() else ROOT / "data" / "sample"
EXPECTED = ROOT / "examples" / "airport_counts_sample.csv"

AIRPORT_FIELDS = [
    "id", "ident", "type", "name", "latitude_deg", "longitude_deg", "elevation_ft",
    "continent", "iso_country", "iso_region", "municipality", "scheduled_service",
    "icao_code", "iata_code", "gps_code", "local_code", "home_link",
    "wikipedia_link", "keywords",
]


def airport(id_, type_="small_airport", country="IS"):
    """Minimal airport record with only the fields the transforms use."""
    return {"id": id_, "type": type_, "iso_country": country}


# 1. Extraction: a known input produces the expected records and fields

def test_extract_airports_sample_gives_30_records_with_all_fields():
    # Input: data/sample/airports.csv  ->  30 records, every field present, first row exact
    rows = pipeline.extract_airports(SAMPLE_DIR / "airports.csv")
    assert len(rows) == 30
    assert all(list(r.keys()) == AIRPORT_FIELDS for r in rows)
    first = rows[0]
    assert (first["id"], first["ident"], first["type"], first["name"], first["iso_country"]) == (
        "117", "BIAR", "large_airport", "Akureyri International Airport", "IS")


def test_extract_countries_sample_gives_code_to_name_map():
    # Input: data/sample/countries.csv  ->  exactly these 5 countries; "NA" stays a string
    countries = pipeline.extract_countries(SAMPLE_DIR / "countries.csv")
    assert countries == {
        "DK": "Denmark", "IS": "Iceland", "LU": "Luxembourg",
        "MT": "Malta", "NA": "Namibia",
    }


# 2. Transformation: specific, correct values

def test_filter_keeps_only_large_medium_small_airports():
    # Input: one row of each type  ->  only the three airport types are kept
    types = ["large_airport", "medium_airport", "small_airport",
             "heliport", "seaplane_base", "balloonport", "closed"]
    rows = [airport(str(i), t) for i, t in enumerate(types)]
    valid, rejected = pipeline.filter_airports(rows)
    assert [r["type"] for r in valid] == ["large_airport", "medium_airport", "small_airport"]
    assert [r["type"] for r in rejected] == ["heliport", "seaplane_base", "balloonport", "closed"]


def test_filter_with_custom_types_keeps_only_those_types():
    # Input: heliport + small airport, types=("heliport",)  ->  only the heliport kept
    valid, _ = pipeline.filter_airports(
        [airport("1", "heliport"), airport("2")], types=("heliport",))
    assert [r["id"] for r in valid] == ["1"]


def test_remove_duplicates_keeps_first_row_per_id():
    # Input: ids 1, 2, 1  ->  ids 1, 2 (the first "1" row, name "a", is kept)
    rows = [{"id": "1", "name": "a"}, {"id": "2", "name": "b"}, {"id": "1", "name": "c"}]
    assert pipeline.remove_duplicates(rows) == [{"id": "1", "name": "a"}, {"id": "2", "name": "b"}]


def test_add_country_names_adds_name_field():
    # Input: airport in "IS"  ->  same record plus country_name "Iceland"
    joined, unmatched = pipeline.add_country_names([airport("1", country="IS")], {"IS": "Iceland"})
    assert joined == [{"id": "1", "type": "small_airport", "iso_country": "IS",
                       "country_name": "Iceland"}]
    assert unmatched == []


def test_count_by_country_counts_and_sorts_by_name():
    # Input: Luxembourg x1, Iceland x2  ->  Iceland 2, Luxembourg 1 (alphabetical)
    rows = [{"iso_country": "LU", "country_name": "Luxembourg"},
            {"iso_country": "IS", "country_name": "Iceland"},
            {"iso_country": "IS", "country_name": "Iceland"}]
    assert pipeline.count_by_country(rows) == [
        {"iso_country": "IS", "country_name": "Iceland", "airports": 2},
        {"iso_country": "LU", "country_name": "Luxembourg", "airports": 1},
    ]


def test_transform_reports_read_rejected_duplicate_counts():
    # Input: 5 rows (1 heliport, 1 duplicate, 1 unknown country)  ->  stats 5 / 2 / 1, IS = 2
    rows = [airport("1"), airport("2"), airport("1"),
            airport("3", "heliport"), airport("4", country="ZZ")]
    summary, stats = pipeline.transform(rows, {"IS": "Iceland"})
    assert summary == [{"iso_country": "IS", "country_name": "Iceland", "airports": 2}]
    assert stats == {"read": 5, "rejected": 2, "duplicates": 1}


# 3. Invalid or missing data: intended behavior is rejection or a clear error

@pytest.mark.parametrize("missing_code", ["", "   "])
def test_filter_rejects_airport_with_missing_country_code(missing_code):
    # Input: empty / blank iso_country  ->  row goes to rejected, not valid
    valid, rejected = pipeline.filter_airports([airport("1", country=missing_code)])
    assert valid == []
    assert [r["id"] for r in rejected] == ["1"]


def test_add_country_names_rejects_unknown_country_code():
    # Input: iso_country "ZZ" not in countries  ->  row goes to unmatched, not joined
    joined, unmatched = pipeline.add_country_names([airport("1", country="ZZ")], {"IS": "Iceland"})
    assert joined == []
    assert [r["id"] for r in unmatched] == ["1"]


def test_extract_missing_file_raises_error():
    # Input: path that does not exist  ->  FileNotFoundError
    with pytest.raises(FileNotFoundError):
        pipeline.extract_airports(SAMPLE_DIR / "does_not_exist.csv")


def test_main_with_missing_input_folder_exits_with_status_1(tmp_path):
    # Input: empty input folder  ->  logged error and exit status 1, no output file
    out = tmp_path / "o.csv"
    with pytest.raises(SystemExit) as exc:
        pipeline.main(["--input-dir", str(tmp_path), "--output", str(out)])
    assert exc.value.code == 1
    assert not out.exists()


# 4. Loading: the saved file contains the expected fields and values

def test_load_writes_header_and_rows_and_creates_folder(tmp_path):
    # Input: two summary rows, path in a missing folder  ->  folder created, exact CSV text
    out = tmp_path / "nested" / "out.csv"
    pipeline.load([{"iso_country": "IS", "country_name": "Iceland", "airports": 2},
                   {"iso_country": "NA", "country_name": "Namibia", "airports": 7}], str(out))
    assert out.read_text(encoding="utf-8") == (
        "iso_country,country_name,airports\n"
        "IS,Iceland,2\n"
        "NA,Namibia,7\n")


def test_save_metrics_writes_json_with_all_counts(tmp_path):
    # Input: metrics dict, path in a missing folder  ->  JSON file with the same values
    metrics = {"read": 5, "rejected": 2, "duplicates": 1, "written": 1, "elapsed_seconds": 0.01}
    out = tmp_path / "nested" / "run_metrics.json"
    pipeline.save_metrics(metrics, str(out))
    assert json.loads(out.read_text(encoding="utf-8")) == metrics


# 5. Complete pipeline: extract -> transform -> load on the fixed sample

def test_run_on_sample_produces_expected_output_file(tmp_path):
    # Input: data/sample/  ->  file identical to examples/airport_counts_sample.csv
    out = tmp_path / "airport_counts.csv"
    stats = pipeline.run(SAMPLE_DIR / "airports.csv", SAMPLE_DIR / "countries.csv", str(out))
    elapsed = stats.pop("elapsed_seconds")
    assert stats == {"read": 30, "rejected": 10, "duplicates": 1, "written": 4}
    assert elapsed >= 0
    assert out.read_text(encoding="utf-8") == EXPECTED.read_text(encoding="utf-8")
    assert out.read_text(encoding="utf-8") == (
        "iso_country,country_name,airports\n"
        "IS,Iceland,8\n"
        "LU,Luxembourg,3\n"
        "MT,Malta,1\n"
        "NA,Namibia,7\n")


def test_run_on_sample_saves_metrics_next_to_output(tmp_path):
    # Input: data/sample/  ->  run_metrics.json beside the CSV with 30 / 10 / 1 / 4
    pipeline.run(SAMPLE_DIR / "airports.csv", SAMPLE_DIR / "countries.csv",
                 str(tmp_path / "airport_counts.csv"))
    metrics = json.loads((tmp_path / "run_metrics.json").read_text(encoding="utf-8"))
    assert list(metrics) == ["read", "rejected", "duplicates", "written", "elapsed_seconds"]
    assert (metrics["read"], metrics["rejected"], metrics["duplicates"], metrics["written"]) == (
        30, 10, 1, 4)
    assert isinstance(metrics["elapsed_seconds"], float) and metrics["elapsed_seconds"] >= 0


# 6. MySQL loading (optional stage, enabled when DBHOST is set)

class FakeCursor:
    def __init__(self, log, fail_on=None):
        self.log, self.fail_on = log, fail_on

    def execute(self, sql):
        if self.fail_on and self.fail_on in sql:
            raise RuntimeError("simulated MySQL error")
        self.log.append(("execute", sql))

    def executemany(self, sql, values):
        self.log.append(("executemany", sql, values))


class FakeConnection:
    """Records what load_mysql does, in place of a real MySQL connection."""

    def __init__(self, fail_on=None, **params):
        self.params, self.log, self.fail_on = params, [], fail_on

    def cursor(self):
        return FakeCursor(self.log, self.fail_on)

    def commit(self):
        self.log.append("commit")

    def rollback(self):
        self.log.append("rollback")

    def close(self):
        self.log.append("close")


DB_ENV = {"DBHOST": "db.example", "DBUSER": "etl", "DBPASS": "secret", "DBNAME": "airports"}
SUMMARY = [{"iso_country": "IS", "country_name": "Iceland", "airports": 8},
           {"iso_country": "NA", "country_name": "Namibia", "airports": 7}]


def test_db_config_without_dbhost_is_none():
    # Input: no DBHOST  ->  None (MySQL load skipped, CSV only)
    assert pipeline.db_config_from_env({}) is None


def test_db_config_reads_env_with_defaults():
    # Input: DBHOST/DBUSER/DBPASS/DBNAME  ->  port 3306 and table airport_counts by default
    assert pipeline.db_config_from_env(DB_ENV) == {
        "host": "db.example", "port": 3306, "user": "etl", "password": "secret",
        "database": "airports", "table": "airport_counts"}


@pytest.mark.parametrize("env", [
    {"DBHOST": "db.example", "DBUSER": "etl"},                  # DBNAME missing
    {**DB_ENV, "DBTABLE": "counts; DROP TABLE x"},              # unsafe table name
])
def test_db_config_with_missing_or_invalid_setting_raises(env):
    # Input: incomplete or unsafe settings  ->  DatabaseLoadError (clear error, nothing loaded)
    with pytest.raises(pipeline.DatabaseLoadError):
        pipeline.db_config_from_env(env)


def test_load_mysql_creates_table_replaces_rows_and_commits():
    # Input: 2 summary rows  ->  CREATE TABLE, DELETE, parameterized INSERT of 2 tuples, commit
    conns = []

    def connect(**params):
        conns.append(FakeConnection(**params))
        return conns[-1]

    n = pipeline.load_mysql(SUMMARY, pipeline.db_config_from_env(DB_ENV), connect=connect)
    assert n == 2
    conn = conns[0]
    assert conn.params == {"host": "db.example", "port": 3306, "user": "etl",
                           "password": "secret", "database": "airports"}
    assert conn.log[0][1].startswith("CREATE TABLE IF NOT EXISTS `airport_counts`")
    assert conn.log[1] == ("execute", "DELETE FROM `airport_counts`")
    assert conn.log[2] == (
        "executemany",
        "INSERT INTO `airport_counts` (iso_country, country_name, airports) VALUES (%s, %s, %s)",
        [("IS", "Iceland", 8), ("NA", "Namibia", 7)])
    assert conn.log[3:] == ["commit", "close"]


def test_load_mysql_error_rolls_back_and_raises():
    # Input: DELETE fails  ->  rollback (old rows kept), connection closed, DatabaseLoadError
    conns = []

    def connect(**params):
        conns.append(FakeConnection(fail_on="DELETE", **params))
        return conns[-1]

    with pytest.raises(pipeline.DatabaseLoadError):
        pipeline.load_mysql(SUMMARY, pipeline.db_config_from_env(DB_ENV), connect=connect)
    assert conns[0].log[-2:] == ["rollback", "close"]


@pytest.mark.skipif(not os.environ.get("DBHOST"), reason="needs a MySQL server (DBHOST)")
def test_run_on_sample_loads_expected_rows_into_mysql(tmp_path):
    # Input: data/sample/ + real MySQL (docker compose)  ->  table holds the 4 expected rows
    import mysql.connector

    config = pipeline.db_config_from_env()
    stats = pipeline.run(SAMPLE_DIR / "airports.csv", SAMPLE_DIR / "countries.csv",
                         str(tmp_path / "airport_counts.csv"), db_config=config)
    assert stats["db_rows_loaded"] == 4
    params = {k: v for k, v in config.items() if k != "table"}
    with mysql.connector.connect(**params) as db, db.cursor() as cur:
        cur.execute(f"SELECT iso_country, country_name, airports FROM `{config['table']}` "
                    "ORDER BY country_name")
        assert cur.fetchall() == [("IS", "Iceland", 8), ("LU", "Luxembourg", 3),
                                  ("MT", "Malta", 1), ("NA", "Namibia", 7)]
