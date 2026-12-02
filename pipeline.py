#!/usr/bin/env python3
"""OurAirports ETL: count open airports per country.

Extract airports.csv and countries.csv, transform them (keep only the wanted
airport types, drop rows without a country code and duplicate airport IDs, join
the country names, count airports per country), and load the counts into a CSV.
Run metrics (records read, rejected, duplicates, written, elapsed time) are saved
as run_metrics.json next to the output CSV.

If the DBHOST environment variable is set, the counts are also loaded into a
MySQL table (DBHOST, DBUSER, DBPASS, DBNAME, optional DBPORT and DBTABLE), the
same variables used in the DS2022 SQL class.

Usage (inside the container, with the folders mounted):
    python pipeline.py
"""

import argparse
import csv
import json
import logging
import os
import re
import sys
import time
from collections import Counter

logger = logging.getLogger(__name__)

OUTPUT_FIELDS = ["iso_country", "country_name", "airports"]
METRICS_FILE = "run_metrics.json"
DEFAULT_TABLE = "airport_counts"


class DatabaseLoadError(Exception):
    """Raised when the MySQL settings are incomplete or the load fails."""
# Default filter: real airports only (no heliports, seaplane bases, balloonports, closed)
AIRPORT_TYPES = ("large_airport", "medium_airport", "small_airport")

# Extract
def extract_airports(path):
    """Read airports.csv and return a list of dictionaries, one per airport.

    The csv module keeps the string "NA" (Namibia's country code) as text.
    """
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def extract_countries(path):
    """Read countries.csv and return a dictionary {country code: country name}."""
    with open(path, newline="", encoding="utf-8") as f:
        return {row["code"]: row["name"] for row in csv.DictReader(f)}

# Transform
def filter_airports(rows, types=AIRPORT_TYPES):
    """Split rows into valid and rejected.

    A row is rejected if its type is not in `types` (this also drops closed
    airports) or if it has no country code.

    Returns:
        tuple: (valid rows, rejected rows)
    """
    valid, rejected = [], []
    for row in rows:
        if row["type"] not in types or not row["iso_country"].strip():
            rejected.append(row)
        else:
            valid.append(row)
    return valid, rejected


def remove_duplicates(rows):
    """Keep only the first row of each airport id."""
    seen = set()
    unique = []
    for row in rows:
        if row["id"] in seen:
            continue
        seen.add(row["id"])
        unique.append(row)
    return unique


def add_country_names(rows, countries):
    """Join each airport to its country name.

    Returns:
        tuple: (rows with a "country_name" field, rows with an unknown country code)
    """
    joined, unmatched = [], []
    for row in rows:
        name = countries.get(row["iso_country"])
        if name is None:
            unmatched.append(row)
        else:
            joined.append({**row, "country_name": name})
    return joined, unmatched


def count_by_country(rows):
    """Count airports per country, sorted by country name."""
    counts = Counter((r["iso_country"], r["country_name"]) for r in rows)
    return [
        {"iso_country": code, "country_name": name, "airports": n}
        for (code, name), n in sorted(counts.items(), key=lambda item: item[0][1])
    ]


def transform(airports, countries, types=AIRPORT_TYPES):
    """Filter, deduplicate, join, and summarize the airports.

    Returns:
        tuple: (summary rows, stats dictionary with read/rejected/duplicates counts)
    """
    valid, invalid = filter_airports(airports, types)
    unique = remove_duplicates(valid)
    joined, unmatched = add_country_names(unique, countries)
    summary = count_by_country(joined)
    stats = {
        "read": len(airports),
        "rejected": len(invalid) + len(unmatched),
        "duplicates": len(valid) - len(unique),
    }
    return summary, stats

# Load
def _make_parent(path):
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)


def load(rows, path):
    """Write the summary rows to a CSV file, creating the folder if needed."""
    _make_parent(path)
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=OUTPUT_FIELDS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def save_metrics(stats, path):
    """Write the run metrics dictionary to a JSON file."""
    _make_parent(path)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(stats, f, indent=2)
        f.write("\n")

def db_config_from_env(env=None):
    """Read the MySQL settings from environment variables.

    Returns None when DBHOST is not set (MySQL loading is then skipped).
    Raises DatabaseLoadError if DBHOST is set but DBUSER or DBNAME is missing.
    """
    env = os.environ if env is None else env
    if not env.get("DBHOST"):
        return None
    missing = [name for name in ("DBUSER", "DBNAME") if not env.get(name)]
    if missing:
        raise DatabaseLoadError("DBHOST is set but missing: " + ", ".join(missing))
    table = env.get("DBTABLE", DEFAULT_TABLE)
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,63}", table):
        raise DatabaseLoadError(f"Invalid table name: {table!r}")
    return {
        "host": env["DBHOST"],
        "port": int(env.get("DBPORT", "3306")),
        "user": env["DBUSER"],
        "password": env.get("DBPASS", ""),
        "database": env["DBNAME"],
        "table": table,
    }


def load_mysql(rows, config, connect=None):
    """Replace the contents of a MySQL table with the summary rows.

    Creates the table if needed, deletes old rows, and inserts the new ones with
    parameterized queries in one transaction. `connect` defaults to
    mysql.connector.connect and can be replaced in tests.

    Returns:
        int: number of rows inserted
    """
    if connect is None:
        import mysql.connector
        connect = mysql.connector.connect
    table = config["table"]  # validated in db_config_from_env
    params = {k: v for k, v in config.items() if k != "table"}
    try:
        db = connect(**params)
        try:
            cursor = db.cursor()
            cursor.execute(
                f"CREATE TABLE IF NOT EXISTS `{table}` ("
                "iso_country CHAR(2) NOT NULL PRIMARY KEY, "
                "country_name VARCHAR(100) NOT NULL, "
                "airports INT NOT NULL)"
            )
            cursor.execute(f"DELETE FROM `{table}`")
            cursor.executemany(
                f"INSERT INTO `{table}` (iso_country, country_name, airports) "
                "VALUES (%s, %s, %s)",
                [(r["iso_country"], r["country_name"], r["airports"]) for r in rows],
            )
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()
    except DatabaseLoadError:
        raise
    except Exception as e:  # mysql.connector.Error and connection failures
        raise DatabaseLoadError(f"MySQL load failed: {e}") from e
    return len(rows)

# Driver
def run(airports_path, countries_path, output_path, types=AIRPORT_TYPES,
        db_config=None):
    """Run extract, transform, and load, then save the run metrics.

    The CSV is always written. If `db_config` is given, the counts are also
    loaded into MySQL. The metrics go to run_metrics.json in the same folder as
    `output_path`. Returns the metrics dictionary.
    """
    start = time.perf_counter()
    airports = extract_airports(airports_path)
    countries = extract_countries(countries_path)
    summary, stats = transform(airports, countries, types)
    load(summary, output_path)
    stats["written"] = len(summary)
    if db_config is not None:
        stats["db_rows_loaded"] = load_mysql(summary, db_config)
    stats["elapsed_seconds"] = round(time.perf_counter() - start, 3)
    save_metrics(stats, os.path.join(os.path.dirname(output_path), METRICS_FILE))
    return stats


def main(argv=None):
    """Command line entry point."""
    parser = argparse.ArgumentParser(description="Count airports per country.")
    parser.add_argument("--input-dir", default="/data",
                        help="folder with airports.csv and countries.csv")
    parser.add_argument("--output", default="/output/airport_counts.csv",
                        help="path of the CSV file to write")
    parser.add_argument("--types", default=",".join(AIRPORT_TYPES),
                        help="comma-separated airport types to count "
                             "(default: %(default)s)")
    args = parser.parse_args(argv)
    types = tuple(t.strip() for t in args.types.split(",") if t.strip())

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        stats = run(
            os.path.join(args.input_dir, "airports.csv"),
            os.path.join(args.input_dir, "countries.csv"),
            args.output,
            types,
            db_config_from_env(),
        )
    except (OSError, KeyError, DatabaseLoadError) as e:
        logger.error("Pipeline failed: %s", e)
        sys.exit(1)
    logger.info(
        "Read %d airports, rejected %d, removed %d duplicates, wrote %d countries "
        "to %s in %.2f s",
        stats["read"], stats["rejected"], stats["duplicates"], stats["written"],
        args.output, stats["elapsed_seconds"],
    )
    if "db_rows_loaded" in stats:
        logger.info("Loaded %d rows into MySQL table %s",
                    stats["db_rows_loaded"], os.environ.get("DBTABLE", DEFAULT_TABLE))


if __name__ == "__main__":
    main()
