#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="${PROJECT_DIR:-/opt/openucc}"
ENV_FILE="${ENV_FILE:-$PROJECT_DIR/deploy/.env.prod}"
COMPOSE_FILE="${COMPOSE_FILE:-$PROJECT_DIR/deploy/compose.prod.yml}"
PID_FILE="${PID_FILE:-/var/run/openucc-backfill.pid}"
BACKFILL_LOG="${BACKFILL_LOG:-/var/log/openucc/backfill-initial-20260306T204322Z.log}"

if [[ ! -f "$ENV_FILE" ]]; then
  echo "missing env file: $ENV_FILE" >&2
  exit 1
fi

compose() {
  docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" "$@"
}

printf 'timestamp=%s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)"

if [[ -f "$PID_FILE" ]]; then
  pid="$(cat "$PID_FILE")"
  if ps -p "$pid" >/dev/null 2>&1; then
    printf 'process='
    ps -p "$pid" -o pid=,etime=,%cpu=,%mem=,cmd=
  else
    printf 'process=stopped pid=%s\n' "$pid"
  fi
else
  echo "process=no-pid-file"
fi

if [[ -f "$BACKFILL_LOG" ]]; then
  stat -c 'backfill_log=size=%s modified=%y path=%n' "$BACKFILL_LOG"
  echo "state_markers:"
  grep -n 'backfilling ' "$BACKFILL_LOG" || true
else
  printf 'backfill_log=missing path=%s\n' "$BACKFILL_LOG"
fi

echo "running_scrape:"
compose exec -T db psql -U openucc -d openucc -At -F '|' -c "
SELECT COALESCE(
  (
    SELECT jurisdiction || '|' || status || '|' || records_fetched || '|' || records_created || '|' || records_updated || '|' || records_failed || '|' || started_at
    FROM scrape_runs
    WHERE status = 'running'
    ORDER BY started_at DESC
    LIMIT 1
  ),
  'none'
);
"

echo "recent_scrape_runs:"
compose exec -T db psql -U openucc -d openucc -At -F '|' -c "
SELECT id, jurisdiction, status, records_fetched, records_created, records_updated, records_failed, started_at, COALESCE(completed_at::text, '')
FROM scrape_runs
ORDER BY id DESC
LIMIT 6;
"

echo "cohort_counts:"
compose exec -T db psql -U openucc -d openucc -At -F '|' -c "
WITH cohort(code, ord) AS (
  VALUES
    ('OR', 1),
    ('CT', 2),
    ('NE', 3),
    ('WI', 4),
    ('NM', 5),
    ('CO', 6)
),
filing_counts AS (
  SELECT jurisdiction, COUNT(*) AS filing_count
  FROM ucc_filings
  WHERE jurisdiction IN ('OR', 'CT', 'NE', 'WI', 'NM', 'CO')
  GROUP BY jurisdiction
)
SELECT
  cohort.code,
  COALESCE(filing_counts.filing_count, 0),
  COALESCE(jurisdictions.total_filings, 0),
  COALESCE(jurisdictions.last_successful_scrape::text, '')
FROM cohort
LEFT JOIN filing_counts ON filing_counts.jurisdiction = cohort.code
LEFT JOIN jurisdictions ON jurisdictions.code = cohort.code
ORDER BY cohort.ord;
"
