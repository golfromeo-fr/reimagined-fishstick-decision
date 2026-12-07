#!/usr/bin/env bash
# Start the decision-model examples.
#
#   ./start.sh                 guided moderation scenario (the walkthrough)
#   ./start.sh -q              same scenario, verdict line only
#   ./start.sh decision ...    run decision.py directly (e.g. --demo, --dry-run)
#
# The API key is read from .env next to this script.
set -euo pipefail

cd "$(dirname "$0")"

if ! command -v python3 >/dev/null 2>&1; then
    echo "error: python3 not found on PATH" >&2
    exit 1
fi

if [[ ! -f .env ]]; then
    echo "error: .env not found next to start.sh" >&2
    echo "       create it with: TOKEN_PLAN_API_KEY=sk-sp-..." >&2
    exit 1
fi

if [[ $# -gt 0 && $1 == "decision" ]]; then
    shift
    exec python3 decision.py "$@"
fi

exec python3 scenarios/listing_moderation.py "$@"