# Data-Project-1-DS-2022

An ETL pipeline that counts open airports per country using the
[OurAirports](https://ourairports.com/data/) data.

## Architecture

```mermaid
flowchart LR
    IN["<b>Sample input</b><br/>airports.csv<br/>countries.csv<br/><i>Host directory: data/sample/</i>"]

    subgraph CONT["One Docker container: airports-etl"]
        direction LR
        E["<b>Extract</b><br/>Read both CSVs"]
        T["<b>Transform</b><br/>Filter invalid rows,<br/>remove duplicates,<br/>join country names,<br/>count per country"]
        L["<b>Load</b><br/>Write CSV +<br/>run metrics JSON;<br/>insert into MySQL<br/>(if DBHOST set)"]
        E -- "Rows" --> T
        T -- "Counts" --> L
    end

    OUT["<b>Saved output</b><br/>output/<br/>airport_counts.csv<br/>run_metrics.json<br/><i>Host directory</i>"]

    DB[("<b>MySQL database</b><br/>table airport_counts<br/><i>compose service mysql:8.4<br/>or class AWS RDS</i>")]

    IN -- "CSV<br/>(copied at build)" --> E
    L -- "CSV + JSON<br/>(mounted /output)" --> OUT
    L -. "SQL INSERT rows<br/>(TCP 3306, optional)" .-> DB

    style CONT fill:#f3f6fa,stroke:#555,stroke-dasharray: 6 4
```

- **Input:** two UTF-8 CSV files from [OurAirports](https://ourairports.com/data/).
  The sample in `data/sample/` is copied into the image when it is built, so a default
  run needs no input mount. To use the full dataset, mount `data/` over `/data`.
- **Container:** one container runs all three stages with `python pipeline.py`. The
  default run uses no external services.
- **Database (optional):** when `DBHOST` is set, `load_mysql()` also writes the counts
  to a MySQL table over the network. MySQL runs as a separate service: a second
  container from `compose.yaml` (data kept in the `mysql-data` volume) or the class
  AWS RDS server.
- **Output:** `load()` writes `/output/airport_counts.csv` and `save_metrics()` writes
  `/output/run_metrics.json` inside the container. `/output` is bind-mounted from the
  host's `output/` folder, so both files persist after the container exits.

| Stage | Function(s) in `pipeline.py` | What it does |
|---|---|---|
| Extract | `extract_airports`, `extract_countries` | Reads `airports.csv` and `countries.csv` (keeps Namibia's code `"NA"` as text) |
| Transform | `filter_airports` | Drops invalid records: types other than large/medium/small airport (heliports, seaplane bases, closed, …) and rows with no country code |
| | `remove_duplicates` | Keeps the first row for each airport `id` |
| | `add_country_names` | Joins each airport to its country name; drops unknown country codes |
| | `count_by_country` | Summarizes: number of airports per country, sorted by name |
| Load | `load` | Writes the summary to a CSV, creating the folder if needed |
| | `save_metrics` | Writes the run metrics (read, rejected, duplicates, written, elapsed time) to `run_metrics.json` beside the CSV |
| | `db_config_from_env`, `load_mysql` | If `DBHOST` is set: creates the MySQL table if needed and replaces its rows in one transaction (parameterized `INSERT`) |

`run()` chains the stages and `main()` is the command-line entry point.

## Quick start: run the published image (no build)

The image is published to the GitHub Container Registry as
[`ghcr.io/tlathinh/airports-etl:1.0.0`](https://github.com/tlathinh/Data-Project-1-DS-2022/pkgs/container/airports-etl)
(public, `linux/amd64` + `linux/arm64`). With only Docker installed:

```bash
docker run --rm -v "$(pwd)/output:/output" ghcr.io/tlathinh/airports-etl:1.0.0                         # pipeline
docker run --rm ghcr.io/tlathinh/airports-etl:1.0.0 python -m pytest -v                                # tests
```

Docker pulls the image on first use. The pipeline writes `output/airport_counts.csv`
and `output/run_metrics.json` on the host, as described below.

## Requirements

Only Docker (with Docker Compose for the optional MySQL part). Everything else is
installed inside the image from `requirements.txt`: `mysql-connector-python` (MySQL
driver, used only when `DBHOST` is set) and `pytest`.

## Build

```bash
docker build -t airports-etl .
```

## Run the pipeline on the sample data

```bash
docker run --rm -v "$(pwd)/output:/output" airports-etl
```

The sample data (`data/sample/`) is bundled in the image at `/data`, so no input
mount is needed. The result is written to `/output/airport_counts.csv` in the
container, which is the **`output/airport_counts.csv`** file on the host (the
`output/` folder is created if it doesn't exist and remains after the container exits).

Expected log line and result (also committed as `examples/airport_counts_sample.csv`):

```
INFO Read 30 airports, rejected 10, removed 1 duplicates, wrote 4 countries to /output/airport_counts.csv
```

```csv
iso_country,country_name,airports
IS,Iceland,8
LU,Luxembourg,3
MT,Malta,1
NA,Namibia,7
```

Run metrics are saved to **`output/run_metrics.json`** (`elapsed_seconds` varies by machine):

```json
{
  "read": 30,
  "rejected": 10,
  "duplicates": 1,
  "written": 4,
  "elapsed_seconds": 0.005
}
```

- `read`: airport rows extracted
- `rejected`: rows dropped as invalid (wrong type, missing country code, or unknown country code)
- `duplicates`: rows removed because their airport `id` was already seen
- `written`: country rows saved to `airport_counts.csv`

## Run the tests

```bash
docker run --rm airports-etl python -m pytest -v
```

pytest prints PASSED/FAILED for each test and exits with status 0 if all pass,
1 if any fail. `tests/test_pipeline.py` has 24 test cases, using hard-coded records
or the files in `data/sample/`. The MySQL unit tests use a fake connection, so no
database is needed; one test that needs a real MySQL server is skipped unless `DBHOST`
is set. To run every test, including that one, against the compose MySQL:

```bash
docker compose run --rm etl python -m pytest -v
```

| Required case | Tests (prefix `test_`) |
|---|---|
| Extraction | `extract_airports_sample_gives_30_records_with_all_fields`, `extract_countries_sample_gives_code_to_name_map` |
| Transformation | `filter_keeps_only_large_medium_small_airports`, `remove_duplicates_keeps_first_row_per_id`, `add_country_names_adds_name_field`, `count_by_country_counts_and_sorts_by_name`, `transform_reports_read_rejected_duplicate_counts`, … |
| Invalid or missing data | `filter_rejects_airport_with_missing_country_code`, `add_country_names_rejects_unknown_country_code`, `extract_missing_file_raises_error`, `main_with_missing_input_folder_exits_with_status_1` |
| Loading | `load_writes_header_and_rows_and_creates_folder`, `save_metrics_writes_json_with_all_counts` |
| Complete pipeline | `run_on_sample_produces_expected_output_file` (must equal `examples/airport_counts_sample.csv`), `run_on_sample_saves_metrics_next_to_output` |
| MySQL load | `db_config_without_dbhost_is_none`, `db_config_reads_env_with_defaults`, `db_config_with_missing_or_invalid_setting_raises`, `load_mysql_creates_table_replaces_rows_and_commits`, `load_mysql_error_rolls_back_and_raises`, `run_on_sample_loads_expected_rows_into_mysql` (real MySQL) |

## Sample data

`data/sample/` holds 30 real rows from `airports.csv` (Iceland, Luxembourg, Malta,
Namibia) and 5 rows from `countries.csv`. It includes rows for every transformation:

- heliports and closed airports → filtered out
- one airport with no country code → filtered out
- one duplicated airport id (`30709`, Arngerðareyri) → removed
- one airport with the unknown country code `ZZ` → dropped by the join
- Denmark is in `countries.csv` but has no airports → not in the output

## Run on the full dataset (optional)

Download `airports.csv` and `countries.csv` from OurAirports into `data/`, then mount
that folder over the bundled sample:

```bash
docker run --rm -v "$(pwd)/data:/data:ro" -v "$(pwd)/output:/output" airports-etl
```

This processes about 86,000 airports into 239 countries.

## Load into MySQL (optional)

In addition to the CSV and JSON files, the pipeline loads the counts into a MySQL
table when the `DBHOST` environment variable is set. Credentials are read only from
environment variables (the same names as the DS2022 SQL class); none are stored in
the code, `compose.yaml` or the image. `.env.example` is the template:

```bash
cp .env.example .env      # then edit .env and set real passwords; .env is git-ignored
```

| Variable | Meaning | Default |
|---|---|---|
| `DBHOST` | MySQL server; if unset, the MySQL step is skipped | — |
| `DBUSER`, `DBPASS` | Account with CREATE, DELETE and INSERT rights | — |
| `DBNAME` | Database (schema) to write to | — |
| `DBPORT` | Port | `3306` |
| `DBTABLE` | Table name | `airport_counts` |
| `MYSQL_ROOT_PASSWORD` | Root password for the local compose MySQL only | — |

Table schema: `iso_country CHAR(2) PRIMARY KEY, country_name VARCHAR(100), airports INT`.
Each run replaces the table's rows; if any SQL step fails, the change is rolled back,
the error is logged, and the exit status is 1.

**Local MySQL with Docker Compose** (no accounts needed). Compose reads `.env` and
passes the `DB*` values to both MySQL and the pipeline; without `.env` it stops with
`required variable DBUSER is missing a value`.

```bash
cp .env.example .env                              # once; keep DBHOST=mysql
docker compose run --rm etl                       # pipeline -> CSV, JSON and MySQL
docker compose exec mysql sh -c \
  'mysql -u"$MYSQL_USER" -p"$MYSQL_PASSWORD" "$MYSQL_DATABASE" -e "SELECT * FROM airport_counts ORDER BY country_name"'
docker compose down -v                            # stop MySQL and delete its data
```

Expected log and table:

```
INFO Read 30 airports, rejected 10, removed 1 duplicates, wrote 4 countries to /output/airport_counts.csv
INFO Loaded 4 rows into MySQL table airport_counts
```

```
iso_country  country_name  airports
IS           Iceland       8
LU           Luxembourg    3
MT           Malta         1
NA           Namibia       7
```

The MySQL data is kept in the `mysql-data` volume between runs until
`docker compose down -v`. The MySQL user and password are set when that volume is
first created, so after changing them in `.env`, run `docker compose down -v` first.

**Class AWS RDS server** (needs a write-capable account, e.g. from Lab 04). In `.env`,
set `DBHOST` to the RDS hostname and `DBUSER`/`DBPASS`/`DBNAME` to your account
(values from Canvas), then pass the file to the container:

```bash
docker run --rm --env-file .env -v "$(pwd)/output:/output" airports-etl
```

## Cloud execution on AWS EC2

The same image runs on an EC2 instance, following DS2022 class 09 (Docker on an EC2
instance): Ubuntu 26.04, `t3.micro` (amd64), key pair `vockey`, role `LabInstanceProfile`,
Docker installed by user data. The image is built on the instance, so it is native
amd64 (no multi-platform build needed).

| Script (in `cloud/`) | Runs on | What it does |
|---|---|---|
| `launch_ec2.sh` | your computer | Launches the instance with `user_data_docker.sh` and prints its IP and the terminate command |
| `user_data_docker.sh` | EC2, first boot | Installs Docker and lets `ubuntu` run it without sudo |
| `deploy.sh <ip>` | your computer | Copies the project (no `.git`, `.env`, outputs or full dataset) over SSH, runs `ec2_run.sh`, copies the evidence back |
| `ec2_run.sh` | EC2 | Builds the image, runs the pipeline with `output/` mounted, checks the saved files, runs the tests, and logs everything |

Steps (start the Learner Lab and paste its AWS CLI credentials into `~/.aws/credentials` first):

```bash
bash cloud/launch_ec2.sh                     # prints Instance ID and Public IP
bash cloud/deploy.sh <public-ip>             # pipeline + tests on EC2, evidence copied back
aws ec2 terminate-instances --region us-east-1 --instance-ids <instance-id>
```

### Evidence

`deploy.sh` saves the evidence in [`evidence/ec2/`](evidence/ec2/):

- `run_log.txt`: the full log of the EC2 run, including the instance ID, type,
  availability zone, AMI and architecture from the instance metadata service; the
  Docker version; the image build; the pipeline log line; a check that the container
  is gone and the output files are still on the instance's disk, with their contents
  and SHA-256 hashes; a check that the CSV matches `examples/airport_counts_sample.csv`;
  and the `pytest -v` results.
- `output/airport_counts.csv`, `output/run_metrics.json`: the files the container saved
  on the instance, copied back with `scp`.

Recorded run (2026-12-01, 22:30 UTC):

| | |
|---|---|
| Instance | `i-03af1518270aed838`, `t3.micro`, `us-east-1b`, AMI `ami-0b6d9d3d33ba97d99` (Ubuntu 26.04 LTS, x86_64) |
| Docker | 29.10.1; image built on the instance as `linux/amd64` |
| Pipeline | `INFO Read 30 airports, rejected 10, removed 1 duplicates, wrote 4 countries to /output/airport_counts.csv`, exit status 0 |
| Saved output | `output/airport_counts.csv` and `output/run_metrics.json` on the instance's disk after the container was removed; CSV identical to `examples/airport_counts_sample.csv` |
| SHA-256 | `airport_counts.csv` `48e46ab5…6c11ec`, `run_metrics.json` `5f81bbf0…ac9b56` (same on EC2 and in `evidence/ec2/output/`) |
| Tests | 23 passed, 1 skipped (real-MySQL test, no `DBHOST`), exit status 0 |

The instance was terminated after the run.

## Publish to the GitHub Container Registry

Following Lab 09, Step 5. The tag is the image version (`ARG VERSION` and the
`org.opencontainers.image.version` label in the `Dockerfile`); a pushed tag is never
reused, so every change gets a new version such as `1.0.1`. The
`org.opencontainers.image.source` label links the package to this repository.

```bash
read -s CR_PAT      # classic token with the write:packages scope
echo "$CR_PAT" | docker login ghcr.io -u tlathinh --password-stdin

# Build for EC2/Intel (amd64) and Apple Silicon (arm64) and push in one step
docker buildx build --platform linux/amd64,linux/arm64 \
  --build-arg VERSION=1.0.0 -t ghcr.io/tlathinh/airports-etl:1.0.0 --push .

# Record the registry state (name, digest, platforms)
docker buildx imagetools inspect ghcr.io/tlathinh/airports-etl:1.0.0 | tee evidence/ghcr/image.txt
docker logout ghcr.io
```

[`evidence/ghcr/image.txt`](evidence/ghcr/image.txt) records the pushed image:
`ghcr.io/tlathinh/airports-etl:1.0.0`, digest
`sha256:d02c6b566dd09df50d5908db5b799f08bc5fcd855e5724daa82b385eb7708e0d`, platforms
`linux/amd64` and `linux/arm64`. The package is public, so the
[quick start](#quick-start-run-the-published-image-no-build) commands work without
`docker login`.

[`evidence/ghcr/run_from_registry.txt`](evidence/ghcr/run_from_registry.txt) shows a
clean check: with no local copy of the image, no registry credentials and an empty
folder, `docker pull` fetched the digest above, the pipeline run wrote
`output/airport_counts.csv` (identical to the example) and `run_metrics.json`, and the
tests gave 23 passed, 1 skipped.

## Options

```
python pipeline.py [--input-dir DIR] [--output FILE] [--types T1,T2,...]
```

For example, to count only large airports:

```bash
docker run --rm -v "$(pwd)/output:/output" airports-etl \
  python pipeline.py --input-dir /data --output /output/large.csv --types large_airport
```
