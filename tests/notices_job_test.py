"""Checks for the 10-minute notices job (aws/notices). No network: made-up feeds and a fake R2 bucket.
The names and phone numbers here are invented.

Run: python3 tests/notices_job_test.py
"""
import io, json, os, sys, types
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', 'tools', 'notices'))
sys.path.insert(0, os.path.join(HERE, '..', 'aws', 'notices'))
os.environ['OUTPUT_BUCKET'] = 'test-bucket'
sys.modules['boto3'] = types.SimpleNamespace(client=None)
import collect as C
import handler as H

FAILS = []
def check(name, ok, got=None):
    print(('PASS ' if ok else 'FAIL ') + name + ('' if ok else f'  got: {got}'))
    if not ok: FAILS.append(name)

UTC = timezone.utc
T0 = datetime(2026, 12, 31, 20, 0, tzinfo=UTC)  # 3 PM in New York
ZONE = ('SAFETY/HUDSON RIVER/MARINE EVENT/SEC SNY BNM 0901-26', 'A FIREWORKS SAFETY ZONE WILL BE ENFORCED ON DECEMBER 31, 2026, FROM 6:00 PM UNTIL 7:00 PM. '
        'VESSELS MAY NOT ENTER THE SAFETY ZONE. CANCEL AT//010600Z JAN 27// BT')
LIGHT = ('SAFETY/EAST RIVER/ATON/SEC SNY BNM 0902-26', '2. Aid name: TEST LIGHT 3. LLNR: 27330 4. Narrative: Reported by PAT EXAMPLE 212-555-0142 5. TEST LIGHT (LLNR 27330) is reported extinguished. BT')

def feed(items):
    return ('<rss><channel>' + ''.join(f'<item><title>{C.html.escape(t)}</title><description>{C.html.escape(x)}</description><link>https://example.test/{i}</link>'
            f'<pubDate>Thu, 31 Dec 2026 12:00:00 +0000</pubDate></item>' for i, (t, x) in enumerate(items)) + '</channel></rss>').encode()

ALERT = {'features': [{'properties': {'id': 'g1', 'event': 'Gale Warning', 'severity': 'Severe', 'ends': '2026-12-31T21:00:00+00:00', 'affectedZones': []}}]}
RULE = {'results': [{'title': 'Safety Zone; Test River', 'dates': 'This rule is effective through 5 p.m. on May 27, 2027.', 'document_number': 'T-1', 'effective_on': '2026-01-01'},
                    {'title': 'Safety Zone; Every Year', 'dates': 'Effective May 1, 2020.', 'document_number': 'T-2', 'html_url': 'https://example.test/r'}]}
WEB = {}
def web(**kw):
    """What each source answers: bytes, or an exception to raise."""
    WEB.clear(); WEB.update(dict(nws=json.dumps(ALERT).encode(), ny=feed([ZONE, LIGHT]), lis=feed([('CANCEL BNM 0001-26', 'x')]), fr=json.dumps(RULE).encode()), **kw)
def get(url, timeout=20):
    v = WEB['nws' if 'weather.gov' in url else 'ny' if '_379' in url else 'lis' if '_378' in url else 'fr']
    if isinstance(v, Exception): raise v
    return v
C.get = get
ids = lambda r: sorted(n['id'] for n in r['notices'])
src = lambda r, k: next(s for s in r['sources'] if k in s['name'])

# --- 1. Everything answers
web(); a = C.collect(None, T0)
check('all sources read', all(s['ok'] for s in a['sources']) and ids(a) == ['bnm:0901-26', 'bnm:0902-26', 'fr:T-1', 'nws:g1'], (a['sources'], ids(a)))
check('each source says when it was checked', all(s['checked'] == '2026-12-31T20:00:00Z' for s in a['sources']), a['sources'])
check('standing rules kept apart', len(a['standing_rules']) == 1)

# --- 2. The Coast Guard feed fails: its last good list stays, with its real age
web(ny=OSError('timed out')); b = C.collect(a, T0 + timedelta(minutes=10))
check('failed feed: its notices stay', ids(b) == ids(a), ids(b))
check('failed feed: marked not read, old check time kept', src(b, 'USCG')['ok'] is False and src(b, 'USCG')['checked'] == '2026-12-31T20:00:00Z' and src(b, 'USCG')['count'] == 2, src(b, 'USCG'))
check('failed feed: the others carry the new time', src(b, 'NWS')['checked'] == '2026-12-31T20:10:00Z')
c = C.collect(b, T0 + timedelta(minutes=20))
check('failed twice: the check time does not move', src(c, 'USCG')['checked'] == '2026-12-31T20:00:00Z', src(c, 'USCG'))
lv = lambda r: {n['id']: n['level'] for n in r['notices']}.get('bnm:0901-26', 'gone')
check('kept zone: advisory before its hours', lv(c) == 'advisory', lv(c))
check('kept zone: warning during its hours', lv(C.collect(c, datetime(2026, 12, 31, 23, 30, tzinfo=UTC))) == 'urgent')
check('kept zone: gone when its hours end', lv(C.collect(c, datetime(2027, 1, 1, 0, 1, tzinfo=UTC))) == 'gone')
web(); d = C.collect(c, T0 + timedelta(minutes=30))
check('feed back: fresh again', src(d, 'USCG')['ok'] and src(d, 'USCG')['checked'] == '2026-12-31T20:30:00Z')

# --- 3. Other ways a source goes wrong
web(ny=feed([])); r = C.collect(a, T0 + timedelta(minutes=10))
check('an empty Coast Guard feed is a fault, not "no notices"', not src(r, 'USCG')['ok'] and ids(r) == ids(a), r['sources'])
web(ny=b'<html>Request blocked</html>'); r = C.collect(a, T0 + timedelta(minutes=10))
check('a block page instead of the feed: list kept', not src(r, 'USCG')['ok'] and ids(r) == ids(a))
web(lis=OSError('timed out')); r = C.collect(a, T0 + timedelta(minutes=10))
check('one of the two sectors fails: the whole Coast Guard list is kept', not src(r, 'USCG')['ok'] and ids(r) == ids(a))
web(nws=json.dumps({'features': []}).encode()); r = C.collect(a, T0 + timedelta(minutes=10))
check('no weather alerts is a real answer: the old one goes', src(r, 'NWS')['ok'] and 'nws:g1' not in ids(r), ids(r))
web(nws=OSError('x')); r = C.collect(a, T0 + timedelta(minutes=70))
check('a kept weather alert goes when it ends', 'nws:g1' not in ids(r), ids(r))
web(fr=OSError('x')); r = C.collect(a, T0 + timedelta(minutes=10))
check('Federal Register fails: its rules stay', 'fr:T-1' in ids(r) and len(r['standing_rules']) == 1)
web(ny=OSError('x')); r = C.collect(None, T0)
check('never read: no check time is claimed', src(r, 'USCG')['checked'] is None and src(r, 'USCG')['count'] == 0, src(r, 'USCG'))
old = json.loads(json.dumps(a)); [s.pop('checked') for s in old['sources']]
check('a file from the GitHub job, without check times: its own time is used', src(C.collect(old, T0 + timedelta(minutes=10)), 'USCG')['checked'] == a['generated'])

# --- 4. People stay out of the file
for words, want in [
    ('4. Narrative: Reported by PAT EXAMPLE 212-555-0142 5. TEST LIGHT is out.', '4. Narrative: Reported. 5. TEST LIGHT is out.'),
    ('NARRATIVE: DISCREPANCY REPORTED BY CAPT PAT EXAMPLE 908-555-0142/ NOT VERIFIED 6. BUOY', 'NARRATIVE: Report not verified. 6. BUOY'),
    ('4. NARRATIVE: REPORT NOT VERIFIED / HARBOR MASTER: PAT EXAMPLE, 5. BUOY 5 IS REPORTED MISSING.', '4. NARRATIVE: Report not verified. 5. BUOY 5 IS REPORTED MISSING.'),
    ('NARRATIVE: PAT EXAMPLE REPORTED AIDS SHOWING IMPROPER CHARACTERISTICS (UNVERIFIED).', 'NARRATIVE: Report not verified: improper characteristics.'),
    ('5. NARRATIVE: CG ANT EXAMPLE DISESTABLISHED TEST RIVER LB 95 (38385), TEST RIVER 104 (38415) 6. BNM', '5. NARRATIVE: CG ANT EXAMPLE DISESTABLISHED TEST RIVER LB 95 (38385), TEST RIVER 104 (38415) 6. BNM'),
    ('REPORT NOT VERIFIED R/S TUG EXAMPLE 718-555-0142 6. BNM', 'REPORT NOT VERIFIED Reported 6. BNM'),
    ('CAUTION. 8. POC: BM1 PAT EXAMPLE (845) 555-0142 9. HUDSON RIVER', 'CAUTION. 8. 9. HUDSON RIVER'),
    ('Reported by Pat Not Verified', 'Reported Not Verified'),
    ('CONTACT VTS NEW YORK ON VHF CHANNEL 14.', 'CONTACT VTS NEW YORK ON VHF CHANNEL 14.'),
    ('POSITION 40-36.117N 074-00.800W (LLNR 37663.3) BNM SEC NY 0614-26', 'POSITION 40-36.117N 074-00.800W (LLNR 37663.3) BNM SEC NY 0614-26')]:
    check('people: ' + want[:48], C.without_people(words) == want, C.without_people(words))
check('the published file holds no reporter', not any(w in json.dumps(a).upper() for w in ('PAT EXAMPLE', '555-0142')))

# --- 5. The job itself, with a fake bucket
class NoSuchKey(Exception): pass
class Bucket:
    exceptions = types.SimpleNamespace(NoSuchKey=NoSuchKey)
    def __init__(self, body=None, broken=False): self.body, self.broken, self.puts = body, broken, []
    def get_object(self, Bucket, Key):
        if self.broken: raise OSError('R2 down')
        if self.body is None: raise NoSuchKey()
        return {'Body': io.BytesIO(self.body)}
    def put_object(self, **kw): self.puts.append(kw); self.body = kw['Body']
def run(bucket):
    H._R2 = bucket
    try: return H.lambda_handler({}, None)
    except Exception as e: return e

web(); k = Bucket(); out = run(k)
check('first run writes the file', out.get('written') is True and len(k.puts) == 1 and k.puts[0]['Key'] == 'notices.json' and k.puts[0]['CacheControl'] == 'max-age=60', out)
check('the result names each source', out['sources'].get('USCG Broadcast Notices to Mariners') is True, out)
def aged(minutes):
    f = json.loads(k.body); t = C.iso(datetime.now(UTC) - timedelta(minutes=minutes))
    for s in f['sources']: s['checked'] = t
    return Bucket(json.dumps(f).encode())
web(ny=OSError('x'))
q = aged(10); out = run(q); check('one missed check: written, no alarm', isinstance(out, dict) and len(q.puts) == 1, out)
q = aged(40); out = run(q); check('late for 40 minutes: still written, then reported as failed', isinstance(out, RuntimeError) and 'USCG' in str(out) and len(q.puts) == 1, out)
web(nws=OSError('x'), ny=OSError('x'), fr=OSError('x'))
q = Bucket(); out = run(q); check('nothing read and nothing to keep: no empty file is written', isinstance(out, RuntimeError) and not q.puts, out)
q = aged(10); n = len(json.loads(q.body)['notices']); out = run(q)
check('nothing read, but a file to keep: the list stays', len(q.puts) == 1 and 'bnm:0902-26' in ids(json.loads(q.body)), out)
web(); q = Bucket(broken=True); out = run(q)
check('the bucket cannot be read: nothing is overwritten', isinstance(out, OSError) and not q.puts, out)
q = Bucket(b'not json'); out = run(q); check('a damaged file is replaced', isinstance(out, dict) and len(q.puts) == 1, out)

# --- 6. The same code run again later uses the time of each run, not of the first
web(); C.collect(None, T0); r = C.collect(None, datetime(2026, 12, 31, 23, 30, tzinfo=UTC))
check('a warm container reads the clock every run', lv(r) == 'urgent' and r['generated'] == '2026-12-31T23:30:00Z', (lv(r), r['generated']))

print('\nall checks passed' if not FAILS else f'\n{len(FAILS)} failed')
sys.exit(1 if FAILS else 0)
