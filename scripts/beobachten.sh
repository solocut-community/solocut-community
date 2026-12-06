#!/usr/bin/env sh
cd "$(dirname "$0")/.." && python3 scripts/werkzeug.py beobachten "$@"
