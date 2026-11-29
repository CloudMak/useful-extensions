#!/bin/sh
# Daily pg_dump into /backups, keeping the newest $BACKUP_KEEP files.
# Runs as a long-lived container: checks every 10 minutes whether today's dump exists
# and makes it once the local hour reaches $BACKUP_HOUR (or immediately if the folder is empty).
set -u
KEEP="${BACKUP_KEEP:-14}"
HOUR="${BACKUP_HOUR:-3}"
DIR=/backups

dump() {
  name="quiztrainer_$(date +%Y-%m-%d_%H%M).dump"
  echo "$(date '+%F %T') creating $name"
  if pg_dump --format=custom --no-owner --file="$DIR/$name.tmp"; then
    mv "$DIR/$name.tmp" "$DIR/$name"
    # Keep only the newest $KEEP dumps.
    ls -1t "$DIR"/quiztrainer_*.dump 2>/dev/null | tail -n +"$((KEEP + 1))" | while read -r old; do
      echo "$(date '+%F %T') removing $old"
      rm -f "$old"
    done
  else
    echo "$(date '+%F %T') pg_dump FAILED" >&2
    rm -f "$DIR/$name.tmp"
  fi
}

mkdir -p "$DIR"
if ! ls "$DIR"/quiztrainer_*.dump >/dev/null 2>&1; then
  dump
fi

while true; do
  today=$(date +%Y-%m-%d)
  now_hour=$(date +%H | sed 's/^0//')
  if [ "${now_hour:-0}" -ge "$HOUR" ] && ! ls "$DIR"/quiztrainer_"$today"_*.dump >/dev/null 2>&1; then
    dump
  fi
  sleep 600
done
