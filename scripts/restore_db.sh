#!/usr/bin/env bash
# Restore a backup made by scripts/backup_db.sh.
#
#   scripts/restore_db.sh BACKUP.sql.gz                  # TEST: load it into a scratch database
#   scripts/restore_db.sh BACKUP.sql.gz --replace --yes  # REAL: replace the live database
#
# Test mode (the default) never touches the live database: it loads the backup
# into a scratch database, prints row counts, and drops the scratch database.
# Run it once on the server so you KNOW the backups can be restored.
#
# Replace mode is for disaster recovery. It first proves the backup loads into
# the scratch database (a backup with invalid SQL is refused with the live
# database and the services untouched), then saves a safety dump of the
# current database (pre-restore-*.sql.gz next to the backups), stops the bot and
# admin panel, drops and recreates the database, loads the backup, and starts
# the services again. If the safety dump fails nothing is changed. If loading
# fails after the live database was dropped, it rolls back from the safety dump
# and restarts the services (exit 1); if that fails too it says so (exit 3) and
# names the file to restore by hand.
#
# Settings (environment):
#   DB_NAME          live database name (default peligrosa)
#   PSQL_COMMAND     psql without -d (default: docker compose exec -T db psql -U peligrosa)
#   DUMP_COMMAND     prints a dump of the live database (default: docker compose exec -T db pg_dump -U peligrosa peligrosa)
#   STOP_COMMAND     (default: docker compose stop bot admin)
#   START_COMMAND    (default: docker compose start bot admin)
#   SAFETY_DIR       where the pre-restore dump goes (default: the backup's folder)
set -euo pipefail

usage() { sed -n '2,/^set -euo/p' "$0" | grep '^#' | sed 's/^# \{0,1\}//'; exit 2; }

BACKUP=""; REPLACE=0; YES=0
for arg in "$@"; do
  case "$arg" in
    --replace) REPLACE=1 ;;
    --yes) YES=1 ;;
    -h|--help) usage ;;
    -*) echo "Unknown option: $arg" >&2; usage ;;
    *) [ -z "$BACKUP" ] && BACKUP="$arg" || { echo "Only one backup file." >&2; usage; } ;;
  esac
done
[ -n "$BACKUP" ] || usage

DB_NAME="${DB_NAME:-peligrosa}"
PSQL_COMMAND="${PSQL_COMMAND:-docker compose exec -T db psql -U peligrosa}"
DUMP_COMMAND="${DUMP_COMMAND:-docker compose exec -T db pg_dump -U peligrosa $DB_NAME}"
STOP_COMMAND="${STOP_COMMAND:-docker compose stop bot admin}"
START_COMMAND="${START_COMMAND:-docker compose start bot admin}"
SCRATCH="${DB_NAME}_restore_check"

case "$DB_NAME" in *[!A-Za-z0-9_]*|'') echo "DB_NAME may only contain letters, digits and _." >&2; exit 2 ;; esac

[ -f "$BACKUP" ] || { echo "No such backup file: $BACKUP" >&2; exit 2; }
gzip -t "$BACKUP" 2>/dev/null || { echo "The backup is not a valid gzip file (damaged?): $BACKUP" >&2; exit 1; }
[ -n "$(gzip -dc "$BACKUP" | head -c 1)" ] || { echo "The backup is empty: $BACKUP" >&2; exit 1; }

# shellcheck disable=SC2086  # the command variables are meant to be split into words
psql_db()  { $PSQL_COMMAND -v ON_ERROR_STOP=1 -q -d "$1" "${@:2}"; }

load_into() {  # database name [file]; the whole dump goes in as one transaction
  gzip -dc "${2:-$BACKUP}" | psql_db "$1" --single-transaction -o /dev/null
}

recreate() {   # drop (disconnecting everyone) and create an empty database
  psql_db postgres -c "DROP DATABASE IF EXISTS \"$1\" WITH (FORCE)"
  psql_db postgres -c "CREATE DATABASE \"$1\""
}

counts() {     # row counts of the tables that matter, from database $1
  for table in users conversations messages star_payments credit_transactions characters; do
    n="$(psql_db "$1" -At -c "SELECT count(*) FROM $table" 2>/dev/null || echo "missing")"
    printf '  %-22s %s\n' "$table" "$n"
  done
}

safety=""
cleanup() {  # runs on every exit: no scratch database and no half-written dump is left behind
  psql_db postgres -c "DROP DATABASE IF EXISTS \"$SCRATCH\" WITH (FORCE)" >/dev/null 2>&1 || true
  [ -z "$safety" ] || rm -f "$safety.part"
}
trap cleanup EXIT

verify_in_scratch() {  # the whole backup must load into a scratch database, or we stop here
  recreate "$SCRATCH"
  load_into "$SCRATCH" || { echo "The backup does not load (invalid SQL?). Nothing was changed." >&2; exit 1; }
  echo "Restored. Row counts:"
  counts "$SCRATCH"
  users="$(psql_db "$SCRATCH" -At -c 'SELECT count(*) FROM users')"
  [ -n "$users" ] || { echo "The restored database has no users table. Nothing was changed." >&2; exit 1; }
  psql_db postgres -c "DROP DATABASE IF EXISTS \"$SCRATCH\" WITH (FORCE)"
}

if [ "$REPLACE" -eq 0 ]; then
  echo "TEST restore of $BACKUP into scratch database $SCRATCH (the live database is untouched)."
  verify_in_scratch
  echo "RESTORE TEST PASSED: this backup can be restored."
  exit 0
fi

# ---- replace mode
if [ "$YES" -ne 1 ]; then
  echo "--replace deletes the live database '$DB_NAME' and loads the backup instead." >&2
  echo "Add --yes to confirm." >&2
  exit 2
fi

echo "Checking that the backup really loads (into scratch database $SCRATCH) before touching the live one..."
verify_in_scratch
echo "The backup loads. Replacing the live database."

safety_dir="${SAFETY_DIR:-$(dirname "$BACKUP")}"
umask 077
mkdir -p "$safety_dir"
safety="$safety_dir/pre-restore-$(date -u +%Y%m%dT%H%M%SZ).sql.gz"
echo "Saving a safety dump of the current database: $safety"
# shellcheck disable=SC2086
$DUMP_COMMAND | gzip -c > "$safety.part"
gzip -t "$safety.part"
[ -n "$(gzip -dc "$safety.part" | head -c 1)" ] || { rm -f "$safety.part"; echo "The safety dump is empty: nothing was changed." >&2; exit 1; }
mv "$safety.part" "$safety"

echo "Stopping the bot and admin panel..."
# shellcheck disable=SC2086
$STOP_COMMAND

recreate "$DB_NAME"
if ! load_into "$DB_NAME"; then
  echo "LOADING THE BACKUP FAILED. Rolling back to the safety dump $safety ..." >&2
  # Chained with && on purpose: inside an "if" the shell would ignore a failed step.
  if recreate "$DB_NAME" && load_into "$DB_NAME" "$safety"; then
    echo "Rollback done: the database is back exactly as it was before this restore." >&2
    echo "Starting the bot and admin panel again..." >&2
    # shellcheck disable=SC2086
    $START_COMMAND
    echo "RESTORE FAILED, ROLLED BACK. Nothing was lost. Check the backup file: $BACKUP" >&2
    exit 1
  fi
  echo "ROLLBACK FAILED TOO. The database may be empty and the bot and admin panel are STOPPED." >&2
  echo "Your data is safe in the safety dump: $safety" >&2
  echo "Restore it by hand:  scripts/restore_db.sh $safety --replace --yes" >&2
  exit 3
fi

echo "Restored. Row counts:"
counts "$DB_NAME"
echo "Starting the bot and admin panel..."
# shellcheck disable=SC2086
$START_COMMAND

cat <<MSG
Done. Two things to do now:
  1. Users who deleted their chats/data AFTER this backup was taken must not come back:
     python -m scripts.reapply_deletions deleted_users.txt  (see docs/DEPLOYMENT.md, section Backups)
  2. Check the bot: docker compose exec bot python -m scripts.smoke_test
MSG
