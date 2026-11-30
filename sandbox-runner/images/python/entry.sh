#!/bin/sh
# Unpack the job's files from stdin into the tmpfs work directory, then run one fixed command.
set -eu
cd /work
tar -x -f - -C /work --no-same-owner --no-same-permissions --no-overwrite-dir
mode="$1"
shift
case "$mode" in
  lint) exec ruff check --no-cache --output-format json --exit-zero . ;;
  test) exec python -m pytest -q -p no:cacheprovider --color=no "$@" ;;
  execute) exec python -I "$@" ;;
  *) echo "unknown mode" >&2; exit 64 ;;
esac
