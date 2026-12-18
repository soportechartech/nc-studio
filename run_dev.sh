#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
if [ -f ".venv/bin/uvicorn" ]; then
  exec .venv/bin/uvicorn app.main:app --host "${NC_HOST:-0.0.0.0}" --port "${NC_PORT:-8085}" --reload
else
  exec uvicorn app.main:app --host "${NC_HOST:-0.0.0.0}" --port "${NC_PORT:-8085}"
fi
