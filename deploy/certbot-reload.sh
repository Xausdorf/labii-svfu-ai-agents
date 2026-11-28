#!/bin/sh
set -eu
if [ "${RENEWED_LINEAGE:-}" = "/etc/letsencrypt/live/assistant.dimkolya.ru" ]; then
    nginx -t && systemctl reload nginx
fi
