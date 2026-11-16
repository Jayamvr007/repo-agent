#!/bin/sh
set -e
WORKDIR="${EDUCOSYS_WORKDIR:-/workspace}"
if [ ! -d "$WORKDIR" ]; then
  echo "ERROR: workspace directory missing: $WORKDIR (mount a volume at /workspace)" >&2
  exit 1
fi
cd "$WORKDIR"

if [ "${REPO_AGENT_MODE:-web}" = "web" ]; then
  export REPO_AGENT_UI=true
  exec uvicorn educosys_claude.web.server:app \
    --host "${REPO_AGENT_HOST:-0.0.0.0}" \
    --port "${REPO_AGENT_PORT:-8000}"
fi

exec repo-agent