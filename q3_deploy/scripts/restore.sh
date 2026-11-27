#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
if [[ $# != 1 ]]; then
    echo 'Usage: bash scripts/restore.sh SNAPSHOT.sqlite3' >&2
    exit 1
fi
running=$(docker compose ps --status running --services)
while IFS= read -r service; do
    case "$service" in
        api|nginx)
            echo 'Stop nginx and api before restoring: docker compose stop nginx api' >&2
            exit 1
            ;;
    esac
done <<< "$running"
docker compose run --rm --no-deps -T api python - "$1" < scripts/restore_db.py
