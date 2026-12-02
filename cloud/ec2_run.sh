#!/usr/bin/env bash
# Runs ON the EC2 instance, from the project folder. Builds the image, runs the
# pipeline and the tests, and records evidence in evidence/:
#   evidence/run_log.txt   instance details, build, pipeline log, outputs, tests
#   evidence/output/       copies of the saved output files
# Set WITH_MYSQL=1 (and provide .env) to also run the MySQL load with compose.
set -uo pipefail
cd "$(dirname "$0")/.."

rm -rf evidence && mkdir -p evidence/output
exec > >(tee evidence/run_log.txt) 2>&1

section() { printf '\n===== %s =====\n' "$*"; }
TOKEN=$(curl -sf -m 2 -X PUT http://169.254.169.254/latest/api/token \
  -H "X-aws-ec2-metadata-token-ttl-seconds: 300" || true)
imds() {
  [ -n "$TOKEN" ] || { echo "n/a (not on EC2)"; return; }
  curl -sf -m 2 -H "X-aws-ec2-metadata-token: $TOKEN" \
    "http://169.254.169.254/latest/meta-data/$1" || echo unknown
}
sha() { if command -v sha256sum >/dev/null; then sha256sum "$@"; else shasum -a 256 "$@"; fi; }

section "Environment"
echo "UTC time:        $(date -u +%Y-%m-%dT%H:%M:%SZ)"
echo "Hostname:        $(hostname)"
echo "Instance ID:     $(imds instance-id)"
echo "Instance type:   $(imds instance-type)"
echo "Availability AZ: $(imds placement/availability-zone)"
echo "Public hostname: $(imds public-hostname)"
echo "AMI:             $(imds ami-id)"
echo "OS:              $(. /etc/os-release 2>/dev/null && echo "$PRETTY_NAME" || uname -s)"
echo "Architecture:    $(uname -m)"
docker version --format 'Docker:          client {{.Client.Version}}, server {{.Server.Version}}'

section "Build: docker build -t airports-etl ."
docker build -t airports-etl . && BUILD=0 || BUILD=$?
docker image inspect airports-etl --format 'Image {{.Id}}  {{.Os}}/{{.Architecture}}  created {{.Created}}'

section "Pipeline: docker run --rm -v \"\$PWD/output:/output\" airports-etl"
rm -rf output && mkdir output
docker run --rm -v "$PWD/output:/output" airports-etl && PIPE=0 || PIPE=$?
echo "exit status: $PIPE"

section "Saved output on the instance's disk (container already removed)"
docker ps -a --filter ancestor=airports-etl --format '{{.ID}}' | grep -q . \
  && echo "WARNING: container still present" || echo "No airports-etl containers left"
ls -l output
for f in output/*; do echo "--- $f"; cat "$f"; done
sha output/*
if diff -q output/airport_counts.csv examples/airport_counts_sample.csv >/dev/null; then
  echo "output/airport_counts.csv matches examples/airport_counts_sample.csv"
else
  echo "MISMATCH with examples/airport_counts_sample.csv"; PIPE=1
fi
cp output/* evidence/output/

section "Tests: docker run --rm airports-etl python -m pytest -v"
docker run --rm airports-etl python -m pytest -v && TESTS=0 || TESTS=$?
echo "exit status: $TESTS"

MYSQL=skipped
if [ "${WITH_MYSQL:-0}" = 1 ]; then
  section "MySQL: docker compose run --rm etl"
  if docker compose run --rm etl \
     && docker compose exec -T mysql sh -c \
       'mysql -u"$MYSQL_USER" -p"$MYSQL_PASSWORD" "$MYSQL_DATABASE" -e "SELECT * FROM airport_counts ORDER BY country_name" 2>/dev/null' \
     && docker compose run --rm etl python -m pytest -v; then MYSQL=0; else MYSQL=1; fi
  docker compose down -v
fi

section "Summary"
echo "build=$BUILD pipeline=$PIPE tests=$TESTS mysql=$MYSQL"
echo "Finished:        $(date -u +%Y-%m-%dT%H:%M:%SZ)"
[ "$BUILD$PIPE$TESTS" = 000 ] && [ "$MYSQL" != 1 ]
