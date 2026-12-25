"""Rain now: read NOAA MRMS radar rain rate at each MWT launch.

MRMS (Multi-Radar Multi-Sensor, NOAA/NSSL) publishes a national radar
rain-rate grid every 2 minutes on a 0.01 degree grid (about 1 km), in
GRIB2 files packed as PNG images. This module decodes one file with the
Python standard library plus Pillow and samples the nearest grid cell
at each launch. It reports measured-by-radar estimates only: no
forecasting, no smoothing, no thresholds or verdicts.

MRMS codes (NSSL GRIB2 tables): -1 = no radar coverage, -3 = missing.
"""
import gzip, io, json, struct, urllib.parse, urllib.request, xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone

from PIL import Image

BUCKET_URL = 'https://noaa-mrms-pds.s3.amazonaws.com'
PRODUCTS = {
    'rate': 'PrecipRate_00.00',          # mm/hr, radar estimated rain rate
    'flag': 'PrecipFlag_00.00',          # precipitation type code
    'rqi': 'RadarQualityIndex_00.00',    # 0 to 1, radar data quality
}
MM_PER_IN = 25.4


def http_get(url, timeout=30):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return r.read()


def latest_key(product, day):
    """Newest file key for one product on one UTC day (YYYYMMDD), or None."""
    keys, token = [], None
    while True:
        q = f'list-type=2&prefix=CONUS/{product}/{day}/'
        if token: q += '&continuation-token=' + urllib.parse.quote(token)
        root = ET.fromstring(http_get(f'{BUCKET_URL}/?{q}'))
        ns = {'s': root.tag.split('}')[0].strip('{')}
        keys += [k.text for k in root.findall('s:Contents/s:Key', ns)]
        t = root.find('s:NextContinuationToken', ns)
        if t is None: break
        token = t.text
    keys = [k for k in keys if k.endswith('.grib2.gz')]
    return max(keys) if keys else None


def stamp_of(key):
    """'..._20261224-144600.grib2.gz' -> '20261224-144600'."""
    return key.rsplit('_', 1)[1].split('.')[0]


def key_for(product, stamp):
    return f'CONUS/{product}/{stamp[:8]}/MRMS_{product}_{stamp}.grib2.gz'


def fetch(key):
    return gzip.decompress(http_get(f'{BUCKET_URL}/{key}', timeout=60))


class Grid:
    """One GRIB2 field on a regular lat/lon grid, PNG packed (template 5.41)."""

    def __init__(self, data):
        if data[:4] != b'GRIB' or data[7] != 2:
            raise ValueError('not a GRIB2 message')
        secs, i = {}, 16
        while i < len(data) - 4 and data[i:i + 4] != b'7777':
            length, num = struct.unpack('>IB', data[i:i + 5])
            secs[num] = data[i:i + length]
            i += length
        s3, s5, s6, s7 = secs[3], secs[5], secs[6], secs[7]
        if struct.unpack('>H', s3[12:14])[0] != 0:
            raise ValueError('grid is not regular lat/lon')
        self.ni, self.nj = struct.unpack('>II', s3[30:38])
        la1, lo1 = struct.unpack('>ii', s3[46:54])
        di, dj = struct.unpack('>II', s3[63:71])
        self.la1, self.lo1 = la1 / 1e6, lo1 / 1e6 - 360
        self.di, self.dj = di / 1e6, dj / 1e6
        if struct.unpack('>H', s5[9:11])[0] != 41:
            raise ValueError('data is not PNG packed')
        self.ref = struct.unpack('>f', s5[11:15])[0]
        e = struct.unpack('>H', s5[15:17])[0]
        d = struct.unpack('>H', s5[17:19])[0]
        # GRIB2 scale factors are sign-and-magnitude, not two's complement
        self.e = -(e & 0x7FFF) if e & 0x8000 else e
        self.d = -(d & 0x7FFF) if d & 0x8000 else d
        if s6[5] != 255:
            raise ValueError('bitmaps are not supported')
        img = Image.open(io.BytesIO(s7[5:]))
        if img.size != (self.ni, self.nj):
            raise ValueError('image size does not match grid')
        self.img = img

    def cell(self, lat, lon):
        r = int(round((self.la1 - lat) / self.dj))
        c = int(round((lon - self.lo1) / self.di))
        if not (0 <= r < self.nj and 0 <= c < self.ni):
            raise ValueError('point outside grid')
        return r, c

    def value(self, lat, lon):
        r, c = self.cell(lat, lon)
        x = self.img.getpixel((c, r))
        return (self.ref + x * 2.0 ** self.e) / 10.0 ** self.d


def coded(v):
    """None for MRMS missing or no-coverage codes, else the value."""
    return None if v is None or v <= -0.5 else v


def latest_stamp():
    """Radar time of the newest PrecipRate file, as YYYYMMDD-HHMMSS."""
    now = datetime.now(timezone.utc)
    key = latest_key(PRODUCTS['rate'], now.strftime('%Y%m%d'))
    if key is None:  # just after midnight UTC the new day's folder is empty
        key = latest_key(PRODUCTS['rate'], (now - timedelta(days=1)).strftime('%Y%m%d'))
    if key is None:
        raise RuntimeError('no MRMS PrecipRate files found')
    return stamp_of(key)


def iso(stamp):
    return datetime.strptime(stamp, '%Y%m%d-%H%M%S').strftime('%Y-%m-%dT%H:%M:%SZ')


def rain_now(points, stamp=None, getter=fetch):
    """Build the rain-now record for the newest radar time (or a given one).

    points: {id: [lat, lon]}. Returns a dict ready to write as JSON.
    """
    if stamp is None:
        stamp = latest_stamp()
    grids, problems = {}, []
    for name, prod in PRODUCTS.items():
        try:
            grids[name] = Grid(getter(key_for(prod, stamp)))
        except Exception as ex:  # the rate is required; flag and quality are extra
            if name == 'rate':
                raise
            problems.append(f'{name}: {ex}')
    out = {}
    for pid, (lat, lon) in points.items():
        mm = coded(grids['rate'].value(lat, lon))
        rec = {
            'rate_in_hr': None if mm is None else round(mm / MM_PER_IN, 2),
            'rate_mm_hr': None if mm is None else round(mm, 1),
        }
        if mm is None:
            rec['note'] = 'no radar value'
        if 'flag' in grids:
            f = coded(grids['flag'].value(lat, lon))
            rec['flag'] = None if f is None else int(round(f))
        if 'rqi' in grids:
            q = coded(grids['rqi'].value(lat, lon))
            rec['rqi'] = None if q is None else round(q, 2)
        out[pid] = rec
    return {
        'source': 'NOAA MRMS (NSSL) via NOAA Open Data Dissemination',
        'kind': 'radar estimate',
        'product': 'PrecipRate',
        'valid': iso(stamp),
        'generated': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
        'grid_deg': grids['rate'].di,
        'notes': problems,
        'points': out,
    }


if __name__ == '__main__':
    import sys
    pts = json.load(open(sys.argv[1]))
    print(json.dumps(rain_now(pts, sys.argv[2] if len(sys.argv) > 2 else None), indent=1))
