#!/usr/bin/env bash
# Build the notices code package: the handler, the collector it shares with
# the GitHub job, and the time zone data Lambda may not carry.
# Usage: aws/notices/build_package.sh OUTPUT.zip
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
out="$(realpath -m "$1")"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
python3 -m pip install --quiet --target "$work" --only-binary=:all: 'tzdata==2026.6'
cp "$here/handler.py" "$here/../../tools/notices/collect.py" "$here/../../tools/notices/words.txt" "$work/"
rm -f "$out"
(cd "$work" && find . -name '__pycache__' -prune -exec rm -rf {} + && zip -qr9 "$out" .)
echo "wrote $out ($(du -h "$out" | cut -f1))"
