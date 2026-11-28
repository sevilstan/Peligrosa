#!/usr/bin/env bash
# Copy the newest database backup off this server with rclone, then delete old
# copies there.
#
#   scripts/offsite_backup.sh [backup_dir]
#
# Run it right after scripts/backup_db.sh, e.g. from cron:
#   0 3 * * * cd /srv/peligrosa && scripts/backup_db.sh /srv/backups && OFFSITE_REMOTE=r2crypt:peligrosa-backups scripts/offsite_backup.sh /srv/backups >> /var/log/peligrosa-backup.log 2>&1
#
# Settings (environment):
#   OFFSITE_REMOTE       rclone destination, REQUIRED, e.g. r2crypt:peligrosa-backups
#   BACKUP_DIR           where backup_db.sh writes (default ./backups; the argument wins)
#   OFFSITE_KEEP_DAYS    delete remote backups older than this (default 30)
#   RCLONE_COMMAND       default: rclone
#
# Backups contain users' chats. Use an rclone "crypt" remote so they are
# encrypted before they leave this machine (see docs/DEPLOYMENT.md).
#
# Safe by design: the upload is checked (same size at the destination) BEFORE
# anything old is deleted there, so a failed upload never costs you a copy.
# Only files named peligrosa-*.sql.gz are ever deleted.
set -euo pipefail

BACKUP_DIR="${1:-${BACKUP_DIR:-./backups}}"
KEEP_DAYS="${OFFSITE_KEEP_DAYS:-30}"
RCLONE="${RCLONE_COMMAND:-rclone}"
REMOTE="${OFFSITE_REMOTE:-}"

[ -n "$REMOTE" ] || { echo "OFFSITE_REMOTE is not set (example: r2crypt:peligrosa-backups)." >&2; exit 2; }
case "$KEEP_DAYS" in
  ''|*[!0-9]*) echo "OFFSITE_KEEP_DAYS must be a whole number." >&2; exit 2 ;;
esac
[ "$KEEP_DAYS" -ge 1 ] || { echo "OFFSITE_KEEP_DAYS must be at least 1." >&2; exit 2; }
[ -d "$BACKUP_DIR" ] || { echo "No such backup folder: $BACKUP_DIR" >&2; exit 2; }

# Names carry a UTC timestamp, so the last one alphabetically is the newest.
newest="$(find "$BACKUP_DIR" -maxdepth 1 -type f -name 'peligrosa-*.sql.gz' | sort | tail -n 1)"
[ -n "$newest" ] || { echo "No backup found in $BACKUP_DIR: nothing was uploaded or deleted." >&2; exit 1; }

gzip -t "$newest" || { echo "The newest backup is damaged: $newest. Nothing was uploaded or deleted." >&2; exit 1; }
[ -s "$newest" ] || { echo "The newest backup is empty: $newest." >&2; exit 1; }

name="$(basename "$newest")"
size="$(wc -c < "$newest" | tr -d ' ')"

# shellcheck disable=SC2086  # RCLONE is meant to be split into words
$RCLONE copyto "$newest" "$REMOTE/$name"

# shellcheck disable=SC2086
remote_size="$($RCLONE lsf --format s --files-only --include "$name" "$REMOTE" | head -n 1 | tr -d '[:space:]')"
if [ "$remote_size" != "$size" ]; then
  echo "Upload check failed for $name (local $size bytes, remote '${remote_size:-missing}'). Nothing was deleted." >&2
  exit 1
fi

# shellcheck disable=SC2086
$RCLONE delete "$REMOTE" --min-age "${KEEP_DAYS}d" --include 'peligrosa-*.sql.gz'

echo "Off-site copy verified: $REMOTE/$name ($size bytes)"
