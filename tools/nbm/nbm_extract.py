"""Hourly rain at each MWT launch from the NOAA National Blend of Models (NBM, CONUS, 2.5 km).

For the next 36 hours, per launch: the expected rain in each hour (NBM QPF01, inches) and the
chance of at least 0.01 in in that hour (NBM 1 h APCP probability >0.254 mm, percent). NBM runs
every hour and gives 1 hour steps through 36 hours; NWS forecasters start from it. Only the two
fields needed are downloaded, by byte range, using each file's .idx index.

Writes out/nbm.json. Usage:
  python tools/nbm/nbm_extract.py [--places PATH] [--skip-run YYYY-MM-DDTHH:00Z] [--cycle YYYYMMDDHH]
--places: the app's launch list (default src/data/places.json).
--skip-run: stop without writing anything when the newest run is this one (already published).
"""
import argparse, json, os, sys, urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import numpy as np
import pygrib

BUCKET = 'https://noaa-nbm-grib2-pds.s3.amazonaws.com'
HOURS = 36
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, '..', '..')


def get(url, rng=None, tries=3):
    for i in range(tries):
        try:
            rq = urllib.request.Request(url, headers={'Range': f'bytes={rng[0]}-{rng[1]}'} if rng else {})
            with urllib.request.urlopen(rq, timeout=60) as r:
                return r.read()
        except Exception:
            if i == tries - 1:
                raise


def file_url(cyc, fh):
    return f'{BUCKET}/blend.{cyc[:8]}/{cyc[8:]}/core/blend.t{cyc[8:]}z.core.f{fh:03d}.co.grib2'


def exists(url):
    try:
        get(url, (0, 0))
        return True
    except Exception:
        return False


def newest_cycle(now):
    """Newest run whose last needed hour is published."""
    for back in range(0, 8):
        c = (now - timedelta(hours=back)).strftime('%Y%m%d%H')
        if exists(file_url(c, HOURS) + '.idx'):
            return c
    raise RuntimeError('no complete NBM run in the last 8 hours')


def messages(cyc, fh):
    """Raw GRIB2 bytes for the 1 h expected amount and the 1 h chance at forecast hour fh."""
    url = file_url(cyc, fh)
    lines = get(url + '.idx').decode().splitlines()
    want = {'amt': None, 'pop': None}
    for i, line in enumerate(lines):
        p = line.split(':')
        if len(p) < 7 or p[3] != 'APCP' or not p[5].startswith(f'{fh - 1}-{fh} hour acc'):
            continue
        key = 'amt' if p[6] == '' else 'pop' if p[6] == 'prob >0.254' else None
        if key and want[key] is None:
            end = int(lines[i + 1].split(':')[1]) - 1 if i + 1 < len(lines) else ''
            want[key] = (int(p[1]), end)
    if want['amt'] is None:
        raise RuntimeError(f'f{fh:03d}: hourly amount not in the index')
    return {k: get(url, r) if r else None for k, r in want.items()}


def decode(raw):
    path = f'/tmp/nbm_{os.getpid()}_{id(raw)}.grib2'
    with open(path, 'wb') as f:
        f.write(raw)
    try:
        g = pygrib.open(path).message(1)
        return g, np.ma.filled(g.values.astype(float), np.nan)
    finally:
        os.remove(path)


def run_label(cyc):
    return f'{cyc[:4]}-{cyc[4:6]}-{cyc[6:8]}T{cyc[8:]}:00Z'


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--places', default=os.path.join(ROOT, 'src', 'data', 'places.json'))
    ap.add_argument('--skip-run', default='')
    ap.add_argument('--cycle', default='')
    a = ap.parse_args()
    cyc = a.cycle or newest_cycle(datetime.now(timezone.utc))
    if a.skip_run and run_label(cyc) <= a.skip_run:
        print(f'run {run_label(cyc)} is already published; nothing to do')
        return
    places = json.load(open(a.places))
    with ThreadPoolExecutor(8) as ex:
        raw = list(ex.map(lambda fh: messages(cyc, fh), range(1, HOURS + 1)))
    g0, _ = decode(raw[0]['amt'])
    lat, lon = g0.latlons()
    lon = np.where(lon > 180, lon - 360, lon)
    cells = {}
    for p in places:  # nearest 2.5 km cell
        d = (lat - p['lat']) ** 2 + ((lon - p['lon']) * np.cos(np.radians(p['lat']))) ** 2
        cells[p['id']] = np.unravel_index(np.argmin(d), d.shape)
    times, amt, pop = [], {k: [] for k in cells}, {k: [] for k in cells}
    for fh, m in enumerate(raw, start=1):
        g, a = decode(m['amt'])
        pv = decode(m['pop'])[1] if m['pop'] else None
        # pygrib's validDate for an accumulation is the start of the hour; the amount covers start to start + 1 h
        assert g['endStep'] - g['startStep'] == 1, 'not a 1 hour amount'
        times.append(g.validDate.replace(tzinfo=timezone.utc).strftime('%Y-%m-%dT%H:%MZ'))
        for k, ij in cells.items():
            v = a[ij]
            amt[k].append(None if np.isnan(v) or v < 0 else round(float(v) / 25.4, 2))
            q = None if pv is None else pv[ij]
            pop[k].append(None if q is None or np.isnan(q) else int(round(float(q))))
    out = {
        'source': 'NOAA National Blend of Models (NBM) CONUS, via NOAA Open Data Dissemination',
        'kind': 'forecast',
        'run': run_label(cyc),
        'generated': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%MZ'),
        'fields': {'qpf': 'expected rain in the hour, inches', 'pop': 'chance of at least 0.01 in in the hour, percent'},
        'hours': times,
        'points': {k: {'qpf': amt[k], 'pop': pop[k]} for k in cells},
    }
    os.makedirs(os.path.join(ROOT, 'out'), exist_ok=True)
    with open(os.path.join(ROOT, 'out', 'nbm.json'), 'w') as f:
        json.dump(out, f, separators=(',', ':'))
    print(f"run {out['run']}: {len(cells)} launches, {len(times)} hours, {times[0]} to {times[-1]}")


if __name__ == '__main__':
    main()
