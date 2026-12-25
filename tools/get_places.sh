#!/usr/bin/env bash
# Fetch the app's launch list (src/data/places.json) from the my-water-trails repository.
# Usage: tools/get_places.sh OUTPUT.json. Uses main; until the app is merged there, the import/app branch.
set -euo pipefail
base=https://raw.githubusercontent.com/MyWaterTrails/my-water-trails
for ref in main import/app; do
  if curl -sfL "$base/$ref/src/data/places.json" -o "$1"; then
    python3 -I -c "import json,sys; p=json.load(open(sys.argv[1])); assert isinstance(p, list) and len(p) > 0 and all('id' in x and 'lat' in x and 'lon' in x for x in p); print(f'{len(p)} launches from $ref')" "$1"
    exit 0
  fi
done
echo "places.json not found in my-water-trails" >&2; exit 1
