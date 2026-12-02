FROM python:3.12-slim

# Image version: bump for every new push to GHCR (never reuse a pushed tag)
ARG VERSION=1.0.0
LABEL org.opencontainers.image.title="airports-etl" \
      org.opencontainers.image.description="ETL pipeline: count open airports per country from OurAirports CSVs" \
      org.opencontainers.image.source="https://github.com/tlathinh/Data-Project-1-DS-2022" \
      org.opencontainers.image.version="${VERSION}" \
      org.opencontainers.image.licenses="MIT"

WORKDIR /app

# Install dependencies first so this layer is cached between code changes
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY pipeline.py pytest.ini ./
COPY tests/ tests/
COPY examples/ examples/
# Bundled sample data, so the image runs without any host files
COPY data/sample/ /data/

# /data: input (override by mounting a folder with airports.csv + countries.csv)
# /output: results (mount a host folder here so they persist)
VOLUME ["/output"]

CMD ["python", "pipeline.py", "--input-dir", "/data", "--output", "/output/airport_counts.csv"]
