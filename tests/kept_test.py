"""Past notices (tools/kept/keep.py): what is kept, for how long, and what is never kept. No network. Usage: python tests/kept_test.py"""
import json, pathlib, re, sys, tempfile
from datetime import date, timedelta
R = pathlib.Path(__file__).resolve().parent.parent; sys.path.insert(0, str(R / 'tools' / 'kept'))
import keep as K
FAILS = []
def check(name, ok, got=None):
    print(('PASS ' if ok else 'FAIL ') + name + ('' if ok else f'  (got {got!r})'))
    if not ok: FAILS.append(name)

N = lambda i, text='BUOY 5 IS MISSING.', **o: {'id': i, 'source': 'USCG', 'summary': 'x', 'kind': 'aid-to-navigation', 'title': 'Buoy 5', 'type': 'Aid to navigation', 'text': text, 'checks': [], 'aids': ['Buoy 5'], 'url': 'https://content.govdelivery.com/accounts/USDHSCG/bulletins/4300000', **o}
d = date(2027, 1, 10); l = K.keep({}, {'notices': [N('bnm:1'), N('nws:2'), N('fr:3')]}, d)
check('Coast Guard notices and rules are kept, NWS alerts are not', [n['id'] for n in l] == ['bnm:1', 'fr:3'], l)
r = K.keep({}, {'notices': [N('bnm:9', bounds=[[39.8, -73.9], [40.3, -73.2]], daily=['16:00', '04:00'])]}, d)[0]; check('the limits and the repeated hours of a notice that has them', r['bounds'] and r['daily'], r)
check('only the fields the app reads, with the days it was seen', set(l[0]) == {*K.FIELDS, 'first_seen', 'last_seen'} - {'bounds', 'daily'} and l[0]['first_seen'] == '2027-01-10', l[0])
kept = {n['id']: n for n in l}; l = K.keep(dict(kept), {'notices': [N('bnm:1', 'BUOY 5 IS OFF STATION.')]}, d + timedelta(days=2))
check('newer words take the place of older ones, and the first day stays', (l[0]['text'], l[0]['first_seen'], l[0]['last_seen']) == ('BUOY 5 IS OFF STATION.', '2027-01-10', '2027-01-12'), l[0])
check('one that has left the list is still kept', [n['id'] for n in l] == ['bnm:1', 'fr:3'])
l = K.keep(dict(kept), {'notices': []}, d + timedelta(days=401)); check('and leaves after 400 days', l == [], l)
for name, words in [('a phone number', 'CALL 212-555-0100'), ('a phone number with brackets', 'CALL (212) 555-0100'), ('an email address', 'WRITE PAT@EXAMPLE.COM')]:
    n = K.keep({}, {'notices': [N('bnm:1', words)]}, d)[0]; check(f'{name}: kept without its words', n['text'] == '' and n['left_out'] and '555' not in json.dumps(n) and '@' not in json.dumps(n), n)
n = K.keep({}, {'notices': [N('bnm:1', 'CHIEF PATEXAMPLE SAW BUOY 5 OUT', checks=['maybe_name'])]}, d)[0]; check('a word that may be a name: kept without its words, for review', n['text'] == '' and n['left_out'] and 'PATEX' not in json.dumps(n), n)
seed = json.loads((R / 'tools/kept/seed.json').read_text())['notices']; blob = json.dumps([{**n, 'url': ''} for n in seed])
check('the starting list: no phone number or email address, no notice twice', not re.search(r'@|\b\d{3}[-. )]+\d{3}[-. ]\d{4}\b', blob) and len({n['id'] for n in seed}) == len(seed) > 170, len(seed))
with tempfile.TemporaryDirectory() as t:
    p, s = pathlib.Path(t) / 'n.json', pathlib.Path(t) / 'kept' / 'past-notices.json'; p.write_text(json.dumps({'notices': [N('bnm:9999-26')]})); K.main(p, s); a = json.loads(s.read_text())['notices']
    check('the first run starts from the starting list', len(a) == len(seed) + 1, len(a))
    s.write_text('{"notices": []}'); broken = False
    try: K.main(p, s)
    except SystemExit: broken = True
    check('an empty kept file stops the run, and nothing is written over it', broken and s.read_text() == '{"notices": []}')
print('\nall checks passed' if not FAILS else f'\n{len(FAILS)} failed'); sys.exit(1 if FAILS else 0)
