#!/usr/bin/env bash
# Start the decision-model examples.
#
#   ./start.sh                 listing moderation scenario (default)
#   ./start.sh claim           delivery-claim scenario (two screenshots, assets)
#   ./start.sh -q              verdict line only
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
    echo "       create it with: cp .env.example .env  (paste your sk-sp-... key)" >&2
    exit 1
fi

case ${1:-} in
    decision)
        shift
        exec python3 decision.py "$@"
        ;;
    claim)
        shift
        exec python3 scenarios/delivery_claim.py "$@"
        ;;
esac

exec python3 scenarios/listing_moderation.py "$@"