#!/usr/bin/env bash
# Run on your computer: copy the project to the EC2 instance, run the pipeline
# and tests there (cloud/ec2_run.sh), and copy the evidence back to evidence/ec2/.
#   bash cloud/deploy.sh <public-ip> [--with-mysql]
set -euo pipefail
IP=${1:?usage: bash cloud/deploy.sh <public-ip> [--with-mysql]}
WITH_MYSQL=0; [ "${2:-}" = "--with-mysql" ] && WITH_MYSQL=1
KEY=${KEY:-$HOME/.ssh/labsuser.pem}
cd "$(dirname "$0")/.."
SSH_OPTS=(-i "$KEY" -o StrictHostKeyChecking=accept-new)

echo "Waiting for cloud-init (Docker install) on $IP ..."
ssh "${SSH_OPTS[@]}" "ubuntu@$IP" 'cloud-init status --wait >/dev/null'
# New login, so the docker group added by user data applies
ssh "${SSH_OPTS[@]}" "ubuntu@$IP" 'docker info --format "Docker {{.ServerVersion}} ready"'

echo "Copying project (without .git, outputs, secrets or the full dataset) ..."
COPYFILE_DISABLE=1 tar -czf - --exclude=./.git --exclude=./output --exclude=./evidence \
  --exclude=./.env --exclude=./data/airports.csv --exclude=./data/countries.csv \
  --exclude=./data/airport_counts_by_country.csv --exclude=./data/eda.ipynb \
  --exclude='*/__pycache__' --exclude=./.pytest_cache . \
  | ssh "${SSH_OPTS[@]}" "ubuntu@$IP" 'rm -rf ~/airports-etl && mkdir ~/airports-etl && tar -xzf - -C ~/airports-etl'
if [ "$WITH_MYSQL" = 1 ]; then
  [ -f .env ] || { echo ".env missing: cp .env.example .env"; exit 1; }
  scp "${SSH_OPTS[@]}" -q .env "ubuntu@$IP:airports-etl/.env"
fi

echo "Running pipeline and tests on EC2 ..."
set +e
ssh "${SSH_OPTS[@]}" "ubuntu@$IP" "cd ~/airports-etl && WITH_MYSQL=$WITH_MYSQL bash cloud/ec2_run.sh"
STATUS=$?
set -e

rm -rf evidence/ec2 && mkdir -p evidence/ec2
scp "${SSH_OPTS[@]}" -q -r "ubuntu@$IP:airports-etl/evidence/." evidence/ec2/
echo "Evidence saved to evidence/ec2/ (exit status $STATUS)"
exit $STATUS
