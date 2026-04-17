# syntax=docker/dockerfile:1

FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Install uv (official method)
RUN apt-get update && apt-get install -y build-essential curl \
    && curl -Ls https://astral.sh/uv/install.sh | sh \
    && rm -rf /var/lib/apt/lists/*

ENV PATH="/root/.local/bin:$PATH"

# ---- dependencies layer ----
FROM base AS deps

COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev

# ---- runtime ----
FROM base AS runtime

COPY --from=deps /app /app
COPY . .

# default (can be overridden by compose)
CMD ["uv", "run", "python", "-m", "uvicorn", "app.main:app", "--host=0.0.0.0", "--port=8000"]