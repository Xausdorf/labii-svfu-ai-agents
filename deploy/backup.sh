#!/bin/sh
set -eu
umask 077
dir=/var/backups/teaching-assistant
name="$dir/teaching-assistant-$(date -u +%Y%m%dT%H%M%SZ).dump"
tmp=$(mktemp "$dir/.dump.XXXXXXXX")
trap 'rm -f "$tmp"' EXIT
docker compose -f /srv/teaching-assistant/compose.yaml exec -T -u postgres db \
    pg_dump --format=custom --dbname=teaching_assistant > "$tmp"
docker compose -f /srv/teaching-assistant/compose.yaml exec -T -u postgres db \
    pg_restore --list < "$tmp" > /dev/null
mv "$tmp" "$name"
find "$dir" -maxdepth 1 -type f -name 'teaching-assistant-*.dump' -mtime +7 -delete
