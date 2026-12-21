#!/bin/sh
set -eu

alembic upgrade head
exec uvicorn tg_grok_mcp.app:app --host 0.0.0.0 --port 8000 --proxy-headers --forwarded-allow-ips='*'
