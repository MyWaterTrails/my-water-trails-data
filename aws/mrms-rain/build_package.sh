#!/usr/bin/env bash
# Build the rain-now code package: the job code, the launch points taken
# from the app's places list, and Pillow for Lambda (Python 3.12, x86_64).
# Usage: aws/mrms-rain/build_package.sh OUTPUT.zip PLACES.json
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
out="$(realpath -m "$1")"
places="$(realpath "$2")"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
python3 -m pip install --quiet --target "$work" --only-binary=:all: \
  --platform manylinux_2_28_x86_64 --python-version 3.12 --implementation cp \
  'pillow==13.0.0'
cp "$here/rain_now.py" "$here/handler.py" "$work/"
python3 -I - "$places" "$work/points.json" <<'PY'
import json, sys
places = json.load(open(sys.argv[1]))
pts = {p['id']: [p['lat'], p['lon']] for p in places}
json.dump(pts, open(sys.argv[2], 'w'), separators=(',', ':'))
print(f'{len(pts)} launch points')
PY
rm -f "$out"
(cd "$work" && find . -name '__pycache__' -prune -exec rm -rf {} + && zip -qr9 "$out" .)
echo "wrote $out ($(du -h "$out" | cut -f1))"
