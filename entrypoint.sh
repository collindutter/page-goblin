#!/bin/bash
entrypset -e

echo "Migrating database..."
./.venv/bin/python src/manage.py migrate --noinput

echo "Compiling css..."
./node_modules/.bin/tailwindcss -i src/static/src/input.css -o ./src/static/src/output.css
if [ "$DJANGO_DEBUG" == "False" ]; then
    echo "Compressing static files..."
    ./.venv/bin/python src/manage.py compress
fi
echo "Collecting static files..."
./.venv/bin/python src/manage.py collectstatic --noinput

exec "$@"
