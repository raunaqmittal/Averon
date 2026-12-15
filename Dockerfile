# =============================================================================
# Averon — Multi-stage Dockerfile (Python 3.13-slim)
# Target: Render Free Web Service (512 MB RAM hard ceiling)
# Peak estimated RAM: ~300 MB (NO PyTorch, NO Docling, NO local ML weights)
# =============================================================================

# ---------------------------------------------------------------------------
# Stage 1: Dependency builder
# ---------------------------------------------------------------------------
FROM python:3.13-slim AS builder

WORKDIR /app

# Install uv (fast Python package manager)
# Pinned (same version as local development) so builds are repeatable
COPY --from=ghcr.io/astral-sh/uv:0.11.6 /uv /bin/uv

# Copy dependency manifest only (cache layer)
COPY pyproject.toml uv.lock* ./

# Install production dependencies into /app/.venv
# --no-dev: exclude dev/test dependency groups
# --no-install-project: source package itself installed in runtime stage
RUN uv sync --frozen --no-dev --no-install-project

# ---------------------------------------------------------------------------
# Stage 2: Runtime
# ---------------------------------------------------------------------------
FROM python:3.13-slim AS runtime

WORKDIR /app

# Non-root user for security (Render recommends this)
RUN useradd --create-home --uid 1000 averon

# Copy virtual environment from builder stage
COPY --from=builder /app/.venv /app/.venv

# Copy application source and scripts
COPY src/ ./src/
COPY scripts/ ./scripts/

# Python path configuration
ENV PATH="/app/.venv/bin:$PATH"
ENV PYTHONPATH="/app/src"
ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

USER averon

EXPOSE 8000

# Single Uvicorn worker on Render Free (0.1 CPU shared)
# Async concurrency handles multiple simultaneous requests.
# Note: uvloop is Linux-only — uvicorn[standard] picks it up automatically
# when available; no need to specify --loop uvloop here.
#
# Render tells the container which port to listen on through $PORT (8000 if unset).
# The shell expands the variable; `exec` makes uvicorn the main process so it
# receives the stop signal directly.
CMD ["sh", "-c", "exec uvicorn averon.api.main:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1 --log-level info"]
