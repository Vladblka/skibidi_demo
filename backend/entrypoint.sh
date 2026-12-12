#!/bin/sh
set -e

if [ "${RUN_MIGRATIONS:-1}" = "1" ]; then
    echo "[entrypoint] Running migrations..."
    python manage.py migrate --noinput
fi

if [ "${RUN_SEED:-1}" = "1" ]; then
    echo "[entrypoint] Seeding demo users and companies..."
    python manage.py seed_demo
    echo "[entrypoint] Seeding demo events..."
    if [ "${SEED_DEMO_EVENTS:-1}" = "1" ]; then
        python manage.py seed_demo_events || echo "[entrypoint] seed_demo_events skipped"
    else
        echo "[entrypoint] seed_demo_events disabled by SEED_DEMO_EVENTS=0"
    fi
fi

# === ГЛАВНОЕ: проброс command из docker-compose ===
if [ "$#" -gt 0 ]; then
    echo "[entrypoint] Running custom command: $*"
    exec "$@"
fi

echo "[entrypoint] Starting server..."
if [ "$DJANGO_DEV" = "true" ]; then
    exec python manage.py runserver 0.0.0.0:8000
else
    exec gunicorn config.wsgi:application \
        --bind 0.0.0.0:8000 --workers 2 --timeout 120
fi