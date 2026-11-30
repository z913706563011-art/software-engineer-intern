#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
if [[ $# != 2 ]]; then
    echo 'Usage: bash scripts/migrate.sh OLD.sqlite3 NEW.sqlite3 | --capture FINAL-v1.sqlite3' >&2
    exit 1
fi
running=$(docker compose ps --status running --services)
while IFS= read -r service; do
    case "$service" in
        api|nginx)
            echo 'Stop nginx and api before migrating snapshots' >&2
            exit 1
            ;;
    esac
done <<< "$running"
docker compose run --rm --no-deps -T api python - "$1" "$2" < scripts/migrate_db.py
