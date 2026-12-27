"""Checks for the job timer (aws/job-timer). No network: made-up NOAA, GitHub and AWS answers.

Run: python3 tests/job_timer_test.py
"""
import io, json, os, sys, types, urllib.error
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', 'aws', 'job-timer'))
class Ssm:
    def get_parameter(self, Name, WithDecryption): return {'Parameter': {'Value': 'test-token'}}
sys.modules['boto3'] = types.SimpleNamespace(client=lambda n: Ssm())
import timer as T

FAILS = []
def check(name, ok, got=None):
    print(('PASS ' if ok else 'FAIL ') + name + ('' if ok else f'  got: {got}'))
    if not ok: FAILS.append(name)

NOW = datetime.now(timezone.utc)
H0 = NOW.replace(minute=0, second=0, microsecond=0)
ago = lambda h: H0 - timedelta(hours=h)
KEY = lambda t: f'ed1.0.1/model_forecast_guidance/nyofs/{t:%Y/%m/%d/%H}/dcf2/regional/111US00_NYOFS_{t:%Y%m%dT%H}Z.h5'
W = {}
def err(url, code): return urllib.error.HTTPError(url, code, 'x', {}, io.BytesIO())
def fetch(url, method='GET', body=None, headers=None):
    if url.startswith('https://api.github.com/'):
        if W.get('github'): raise err(url, W['github'])
        W['started'].append((url.split('/workflows/')[1].split('/')[0], json.loads(body), method, headers['Authorization'])); return b''
    if url.startswith(T.NBM):
        for t in W['nbm']:
            if f'blend.{t:%Y%m%d}/{t:%H}/' in url: return b''
        raise err(url, 404)
    if url.startswith(T.S111):
        if W.get('s111_down'): raise OSError('timed out')
        return ''.join(f'<Key>{KEY(t)}</Key>' for t in W['nyofs'] if f'{t:%Y/%m/%d}' in url).encode()
    if 'nbm-data' in url:
        if W['have_nbm'] is None: raise err(url, 404)
        return json.dumps({'run': f"{W['have_nbm']:%Y-%m-%dT%H}:00Z"}).encode()
    if 'model-data' in url: return json.dumps({'key': KEY(W['have_nyofs'])}).encode()
    raise AssertionError(url)
T.fetch = fetch
def run(**kw):
    W.clear(); W.update(dict(nbm=[ago(2), ago(3)], have_nbm=ago(2), nyofs=[ago(5), ago(11)], have_nyofs=ago(5), started=[]), **kw)
    try: return T.lambda_handler({}, None)
    except Exception as e: return e

r = run(); check('nothing newer: no job is started', W['started'] == [] and r['hourly rain']['started'] is False and r['harbor currents']['started'] is False, r)
r = run(nbm=[ago(1), ago(2)]); check('newer rain run: only the rain job is started, on main', [s[:3] for s in W['started']] == [('nbm-data.yml', {'ref': 'main'}, 'POST')], W['started'])
check('the token goes only in the request to GitHub', W['started'][0][3] == 'Bearer test-token' and 'test-token' not in json.dumps(r))
r = run(have_nyofs=ago(11)); check('newer current run: only the currents job is started', [s[0] for s in W['started']] == ['model-data.yml'], W['started'])
r = run(nbm=[ago(1)], have_nbm=ago(5)); check('rain 5 hours old: started, and reported as late', [s[0] for s in W['started']] == ['nbm-data.yml'] and isinstance(r, RuntimeError) and 'hourly rain' in str(r), r)
r = run(have_nbm=None); check('nothing published: started, and reported', [s[0] for s in W['started']] == ['nbm-data.yml'] and isinstance(r, RuntimeError), r)
r = run(nbm=[]); check('NOAA has no complete run yet: nothing is started', W['started'] == [] and isinstance(r, dict), r)
r = run(nbm=[ago(1)], github=401); check('expired token: said in plain words, without the token', isinstance(r, RuntimeError) and 'token is missing a permission or has expired' in str(r) and 'test-token' not in str(r), r)
r = run(s111_down=True, nbm=[ago(1)]); check('one source down: the other job still starts, and it is reported', [s[0] for s in W['started']] == ['nbm-data.yml'] and isinstance(r, RuntimeError) and 'harbor currents' in str(r), r)

print('\nall checks passed' if not FAILS else f'\n{len(FAILS)} failed')
sys.exit(1 if FAILS else 0)
