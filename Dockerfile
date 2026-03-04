# ========================
#  Builder Stage
# ========================
FROM debian:13-slim AS builder

ENV APP_DIR=/app
WORKDIR $APP_DIR

# Install system dependencies
RUN apt-get update && \
    apt-get install -y --no-install-recommends curl git ca-certificates procps && \
    apt-get clean && rm -rf /var/lib/apt/lists/*

# Common environment setup
SHELL ["/bin/bash", "-o", "pipefail", "-c"]

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

# Install Node.js
RUN curl -fsSL https://deb.nodesource.com/setup_23.x -o nodesource_setup.sh && \
    bash nodesource_setup.sh && \
    apt-get install -y --no-install-recommends nodejs npm && \
    rm nodesource_setup.sh

# Install UV
ENV UV_INSTALL_DIR="/usr/local/bin/" \
    UV_CACHE_DIR="/uv/cache/uv"
ADD https://astral.sh/uv/install.sh /tmp/uv-installer.sh
RUN sh /tmp/uv-installer.sh && rm /tmp/uv-installer.sh

# Additional environment variables for UV + Python
ENV PATH="/root/.local/bin:$APP_DIR/.venv/bin:$PATH" \
    UV_PYTHON_INSTALL_DIR="$APP_DIR/python" \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

RUN uv python install 3.14

# Copy node dependencies and install them
COPY package.json package-lock.json ./
RUN npm ci

# Copy python dependencies and install them
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev

# Copy the rest of the source code
COPY . $APP_DIR

# Compile static assets at build time
RUN ./node_modules/.bin/tailwindcss -i src/css/input.css -o ./src/static/src/output.css --minify
RUN ./.venv/bin/python src/manage.py compress --force
RUN ./.venv/bin/python src/manage.py collectstatic --noinput

# Remove node_modules (no longer needed at runtime)
RUN rm -rf node_modules

# Copy entrypoint script and make it executable
COPY entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh

# ========================
#  Final Stage
# ========================
FROM debian:13-slim

ENV APP_DIR=/app
WORKDIR $APP_DIR

# Create the 'appuser' user
RUN groupadd --system --gid 1000 appgroup \
    && useradd --system --uid 1000 --gid appgroup appuser

# Install runtime dependencies
RUN apt-get update && \
    apt-get install -y --no-install-recommends \
    ca-certificates procps curl && \
    apt-get clean && rm -rf /var/lib/apt/lists/*

# Git commit SHA for version tracking (passed at build time)
ARG GIT_COMMIT_SHA=unknown
ENV GIT_COMMIT_SHA=$GIT_COMMIT_SHA

# Same environment variables needed at runtime
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

SHELL ["/bin/bash", "-o", "pipefail", "-c"]
COPY --from=builder --chown=appuser:appuser /app /app
COPY --from=builder /entrypoint.sh /entrypoint.sh

# Create django static and media directories
RUN mkdir -p /app/staticfiles /app/media
RUN chown -R appuser:appgroup /app/staticfiles /app/media

# Switch to non-root user
USER appuser

ENTRYPOINT ["/entrypoint.sh"]

# Start production ASGI server
CMD ["sh", "-c", "cd src && ../.venv/bin/granian --interface asginl --host 0.0.0.0 --port 8000 page_goblin.asgi:application"]
