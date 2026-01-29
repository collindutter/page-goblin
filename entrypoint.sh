#!/bin/bash
set -e

echo "Migrating database..."
./.venv/bin/python src/manage.py migrate --noinput

# Create superuser if environment variables are set
if [ -n "$DJANGO_SUPERUSER_PASSWORD" ]; then
    echo "Creating superuser..."
    ./.venv/bin/python src/manage.py createsuperuser --noinput || echo "Superuser already exists or could not be created"
fi

echo "Compiling css..."
./node_modules/.bin/tailwindcss -i src/css/input.css -o ./src/static/src/output.css --minify
echo "Compressing static files..."
./.venv/bin/python src/manage.py compress --force
echo "Collecting static files..."
./.venv/bin/python src/manage.py collectstatic --noinput

exec "$@"
