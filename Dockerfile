# RepoAgent — Python 3.12 (tree-sitter-languages requires 3.12, not 3.13)
FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    POETRY_VERSION=2.1.1 \
    POETRY_VIRTUALENVS_CREATE=false \
    POETRY_NO_INTERACTION=1 \
    EDUCOSYS_CONFIG=/app/docker/config.yaml \
    EDUCOSYS_WORKDIR=/workspace \
    REPO_AGENT_MODE=web \
    REPO_AGENT_UI=true \
    REPO_AGENT_PORT=8000

RUN apt-get update \
    && apt-get install -y --no-install-recommends build-essential git ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

RUN pip install --no-cache-dir "poetry==${POETRY_VERSION}"

COPY pyproject.toml poetry.lock ./
COPY educosys_claude ./educosys_claude
COPY docker ./docker

RUN poetry install --only main --no-ansi \
    && chmod +x /app/docker/entrypoint.sh

RUN useradd --create-home --uid 1000 agent \
    && mkdir -p /workspace \
    && chown -R agent:agent /workspace /app

USER agent
WORKDIR /workspace

EXPOSE 8000

# Default: web UI on :8000 (set REPO_AGENT_MODE=cli for terminal REPL)
ENTRYPOINT ["/app/docker/entrypoint.sh"]