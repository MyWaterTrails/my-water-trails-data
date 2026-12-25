"""Checks for the rain-now job (aws/mrms-rain). No network: builds small
GRIB2 files in memory, PNG packed like NOAA MRMS, and a fake S3.

Run: python3 tests/mrms_rain_test.py
"""
import io, json, os, struct, sys, types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', 'aws', 'mrms-rain'))
from PIL import Image
import rain_now as R

FAILS = []
def check(name, ok):
    print(('PASS ' if ok else 'FAIL ') + name)
    if not ok: FAILS.append(name)


def grib(values, la1=41.0, lo1=-75.0, step=0.01, ref=-30.0, e=0, d=1):
    """A GRIB2 message with a regular lat/lon grid and PNG packing (template 5.41)."""
    nj, ni = len(values), len(values[0])
    raw = [[int(round((v * 10 ** d - ref) / 2 ** e)) for v in row] for row in values]
    img = Image.new('I;16B', (ni, nj))
    img.putdata([x for row in raw for x in row])
    buf = io.BytesIO(); img.save(buf, 'PNG'); png = buf.getvalue()
    s3 = bytearray(72)
    struct.pack_into('>IB', s3, 0, 72, 3)
    struct.pack_into('>H', s3, 12, 0)
    struct.pack_into('>II', s3, 30, ni, nj)
    struct.pack_into('>ii', s3, 46, int(la1 * 1e6), int((lo1 + 360) * 1e6))
    struct.pack_into('>II', s3, 63, int(step * 1e6), int(step * 1e6))
    sm = lambda v: (0x8000 | -v) if v < 0 else v
    s5 = struct.pack('>IBIHfHHBB', 21, 5, ni * nj, 41, ref, sm(e), sm(d), 16, 0)
    s6 = struct.pack('>IBB', 6, 6, 255)
    s7 = struct.pack('>IB', 5 + len(png), 7) + png
    s1 = struct.pack('>IB', 21, 1) + bytes(16)
    body = s1 + bytes(s3) + s5 + s6 + s7
    total = 16 + len(body) + 4
    return b'GRIB' + bytes(2) + bytes([0, 2]) + struct.pack('>Q', total) + body + b'7777'


# 1. Decoding: values, scale factors and the nearest cell
vals = [[0.0, 2.5, 10.0], [25.4, -3.0, -1.0]]
g = R.Grid(grib(vals))
check('decodes the grid size', (g.ni, g.nj) == (3, 2))
check('reads values in mm/hr', abs(g.value(41.0, -74.99) - 2.5) < 1e-9 and abs(g.value(40.99, -75.0) - 25.4) < 1e-9)
check('nearest cell rounds to the closest point', abs(g.value(41.004, -74.9849) - 10.0) < 1e-9)
check('MRMS -3 and -1 codes read as no value', R.coded(g.value(40.99, -74.99)) is None and R.coded(g.value(40.99, -74.98)) is None)
check('zero rain stays zero, not no value', R.coded(g.value(41.0, -75.0)) == 0.0)
check('negative scale factors decode', abs(R.Grid(grib([[1.25]], d=2)).value(41.0, -75.0) - 1.25) < 1e-9)
try:
    g.value(10.0, -75.0); check('a point outside the grid is refused', False)
except ValueError:
    check('a point outside the grid is refused', True)
try:
    R.Grid(b'not grib'); check('a file that is not GRIB2 is refused', False)
except ValueError:
    check('a file that is not GRIB2 is refused', True)

# 2. The record: units, rounding, missing extras
files = {
    R.key_for(R.PRODUCTS['rate'], '20261224-144600'): grib([[25.4, 6.6], [0.0, -3.0]]),
    R.key_for(R.PRODUCTS['flag'], '20261224-144600'): grib([[1.0, 1.0], [0.0, -3.0]]),
}
def getter(key):
    if key not in files: raise OSError('404')
    return files[key]
pts = {'a': [41.0, -75.0], 'b': [41.0, -74.99], 'c': [40.99, -75.0], 'd': [40.99, -74.99]}
rec = R.rain_now(pts, '20261224-144600', getter)
p = rec['points']
check('valid time is the radar time in UTC', rec['valid'] == '2026-12-24T14:46:00Z')
check('25.4 mm/hr reads as 1.0 in/hr', p['a']['rate_in_hr'] == 1.0 and p['a']['rate_mm_hr'] == 25.4)
check('inches per hour keep 2 decimals, no more', p['b']['rate_in_hr'] == 0.26)
check('dry cell reads 0, with no note', p['c']['rate_in_hr'] == 0.0 and 'note' not in p['c'])
check('missing cell has no value and says so', p['d']['rate_in_hr'] is None and p['d']['note'] == 'no radar value')
check('precipitation type is a whole number', p['a']['flag'] == 1 and p['d']['flag'] is None)
check('a missing quality file is noted, not fatal', 'rqi' not in p['a'] and any(n.startswith('rqi') for n in rec['notes']))
check('says it is a radar estimate from NOAA MRMS', rec['kind'] == 'radar estimate' and 'MRMS' in rec['source'])
try:
    R.rain_now(pts, '20261224-150000', getter); check('a missing rate file is an error', False)
except OSError:
    check('a missing rate file is an error', True)

# 3. The Lambda handler, with a fake R2 and a fake Parameter Store
store = {}
class NoSuchKey(Exception): pass
class FakeS3:
    exceptions = types.SimpleNamespace(NoSuchKey=NoSuchKey)
    def get_object(self, Bucket, Key):
        if (Bucket, Key) not in store: raise NoSuchKey()
        return {'Body': io.BytesIO(store[(Bucket, Key)])}
    def put_object(self, Bucket, Key, Body, **kw):
        store[(Bucket, Key)] = Body; store['meta'] = kw
made = []
class FakeSSM:
    def get_parameters(self, Names, WithDecryption):
        assert WithDecryption
        return {'Parameters': [{'Name': n, 'Value': 'test'} for n in Names]}
def fake_client(name, **kw):
    made.append((name, kw))
    return FakeSSM() if name == 'ssm' else FakeS3()
sys.modules['boto3'] = types.SimpleNamespace(client=fake_client)
os.environ['OUTPUT_BUCKET'] = 'mwt-rain-now-test'
import handler as H
H.POINTS = pts
real_rain_now = R.rain_now
H.rain_now.rain_now = lambda points, stamp=None, getter=getter: real_rain_now(points, stamp, getter)
H.rain_now.latest_stamp = lambda: '20261224-144600'
sns = {'Records': [{'Sns': {'Message': json.dumps({'Records': [{'s3': {'object': {'key': R.key_for(R.PRODUCTS['rate'], '20261224-144600')}}}]})}}]}
check('reads the radar time from a NOAA notice', H.stamp_from_event(sns) == '20261224-144600')
other = {'Records': [{'Sns': {'Message': json.dumps({'Records': [{'s3': {'object': {'key': 'CONUS/Reflectivity_00.50/20261224/x_20261224-144600.grib2.gz'}}}]})}}]}
check('ignores notices for other products', H.stamp_from_event(other) is None)
check('ignores a notice that is not JSON', H.stamp_from_event({'Records': [{'Sns': {'Message': 'hello'}}]}) is None)
r1 = H.lambda_handler(sns, None)
check('first run writes rain-now.json', r1.get('written') and json.loads(store[('mwt-rain-now-test', 'rain-now.json')])['valid'] == '2026-12-24T14:46:00Z')
check('written as JSON with a 60 second cache', store['meta'] == {'ContentType': 'application/json', 'CacheControl': 'max-age=60'})
r2 = H.lambda_handler({}, None)
check('a repeat run for the same radar time is skipped', r2.get('skipped') is True)
s3s = [kw for name, kw in made if name == 's3']
check('the R2 client is built once, from Parameter Store values', len(s3s) == 1 and s3s[0].get('region_name') == 'auto' and s3s[0].get('endpoint_url') == 'test')
H._R2 = None
FakeSSM.get_parameters = lambda self, Names, WithDecryption: {'Parameters': []}
try:
    H.lambda_handler({}, None); check('missing Parameter Store values are an error', False)
except RuntimeError as e:
    check('missing Parameter Store values are an error', 'endpoint' in str(e))

print('\nall checks passed' if not FAILS else f'\n{len(FAILS)} failed')
sys.exit(1 if FAILS else 0)
