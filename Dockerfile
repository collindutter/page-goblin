# ========================
#  Builder Stage
# ========================
FROM debian:13-slim AS base
RUN groupadd --system --gid 1000 appgroup \
    && useradd --system --uid 1000 --gid appgroup appuser

# Chinese, Japanese and Korean letters for the Wrapped share pictures, which Pillow draws on the
# server (core/services/wrapped_share.py). Only bold sans is used, so the other faces go.
RUN apt-get update && \
    apt-get install -y --no-install-recommends fonts-noto-cjk && \
    find /usr/share/fonts \( -name 'NotoSerifCJK*' -o -name 'NotoSansMonoCJK*' \) -delete && \
    if [ -e /usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc ]; then \
    rm -f /usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc; fi && \
    apt-get clean && rm -rf /var/lib/apt/lists/*

FROM base AS builder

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
RUN ./.venv/bin/python src/manage.py collectstatic --noinput

# Copy entrypoint script and make it executable
COPY entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh

FROM builder AS development
USER appuser
ENTRYPOINT ["/entrypoint.sh"]

FROM builder AS runtime-assets
RUN rm -rf node_modules

# ========================
#  Final Stage
# ========================
FROM base

ENV APP_DIR=/app
WORKDIR $APP_DIR

# Install runtime dependencies. libfribidi0 lets Pillow lay out right-to-left text (Arabic,
# Hebrew) in the Wrapped share pictures (core/services/wrapped_share.py).
RUN apt-get update && \
    apt-get install -y --no-install-recommends \
    ca-certificates procps curl libfribidi0 && \
    apt-get clean && rm -rf /var/lib/apt/lists/*

# Git commit SHA for version tracking (passed at build time)
ARG GIT_COMMIT_SHA=unknown
ENV GIT_COMMIT_SHA=$GIT_COMMIT_SHA

# Same environment variables needed at runtime
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

SHELL ["/bin/bash", "-o", "pipefail", "-c"]
COPY --from=runtime-assets --chown=appuser:appgroup /app /app
COPY --from=runtime-assets /entrypoint.sh /entrypoint.sh

# Create django static and media directories
RUN mkdir -p /app/staticfiles /app/media
RUN chown -R appuser:appgroup /app/staticfiles /app/media

# Switch to non-root user
USER appuser

ENTRYPOINT ["/entrypoint.sh"]

# Start production ASGI server
CMD ["sh", "-c", "cd src && ../.venv/bin/granian --interface asgi --host 0.0.0.0 --port 8000 page_goblin.asgi:application"]
