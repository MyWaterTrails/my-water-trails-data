"""AWS Lambda: starts the hourly rain and harbor current jobs on GitHub as soon as NOAA has something newer.

GitHub starts scheduled jobs hours late, but starts a job at once when asked to. Every 10 minutes this compares the
newest NOAA run with the one published, and asks GitHub to run the job only when NOAA's is newer. The jobs themselves
stay on GitHub, unchanged, and their own schedules stay as a backup.

The run is reported as failed, so the alarm can send an email, when a check or a start fails or when a published file is
older than its limit. The GitHub token is read at run time from AWS Systems Manager Parameter Store (TOKEN_PARAM).
Standard library and boto3 only.
"""
import json, os, re, urllib.error, urllib.request
from datetime import datetime, timedelta, timezone

import boto3

REPO = os.environ.get('REPO', 'MyWaterTrails/my-water-trails-data')
TOKEN_PARAM = os.environ.get('TOKEN_PARAM', '/mwt/github/job-timer-token')
RAW = f'https://raw.githubusercontent.com/{REPO}'
NBM = 'https://noaa-nbm-grib2-pds.s3.amazonaws.com'
S111 = 'https://noaa-s111-pds.s3.amazonaws.com'
UA = {'User-Agent': f'MyWaterTrails job timer (github.com/{REPO})'}


def fetch(url, method='GET', body=None, headers=None):
    req = urllib.request.Request(url, data=body, method=method, headers={**UA, **(headers or {})})
    with urllib.request.urlopen(req, timeout=15) as r:
        return r.read()


def there(url):
    try:
        fetch(url, 'HEAD')
        return True
    except urllib.error.HTTPError as e:
        if e.code in (403, 404):  # S3 answers either for a file that is not there yet
            return False
        raise


def rain_newest(now):
    """The newest complete NBM run: the same test the job uses, its last needed hour is published."""
    for back in range(0, 8):
        c = (now - timedelta(hours=back)).strftime('%Y%m%d%H')
        if there(f'{NBM}/blend.{c[:8]}/{c[8:]}/core/blend.t{c[8:]}z.core.f036.co.grib2.idx'):
            return datetime.strptime(c, '%Y%m%d%H').replace(tzinfo=timezone.utc)
    return None


def rain_published():
    return datetime.fromisoformat(json.loads(fetch(f'{RAW}/nbm-data/nbm.json'))['run'].replace('Z', '+00:00'))


def model_time(key):
    m = re.search(r'NYOFS_(\d{8})T(\d{2})Z', key)
    return datetime.strptime(m[1] + m[2], '%Y%m%d%H').replace(tzinfo=timezone.utc) if m else None


def currents_newest(now):
    """The newest NYOFS surface current file: the same list the job reads."""
    for back in range(0, 3):
        d = now - timedelta(days=back)
        txt = fetch(f'{S111}/?list-type=2&prefix=ed1.0.1/model_forecast_guidance/nyofs/{d:%Y/%m/%d}/&max-keys=1000').decode()
        keys = [k for k in re.findall(r'<Key>([^<]+)</Key>', txt) if '/dcf2/regional/' in k and k.endswith('.h5')]
        if keys:
            return model_time(sorted(keys)[-1])
    return None


def currents_published():
    return model_time(json.loads(fetch(f'{RAW}/model-data/meta.json'))['key'])


# job: (workflow, newest at NOAA, published, hours after which the published run counts as late)
# NBM runs every hour and is out 40 to 95 minutes later; NYOFS runs every 6 hours.
JOBS = {
    'hourly rain': ('nbm-data.yml', rain_newest, rain_published, 4),
    'harbor currents': ('model-data.yml', currents_newest, currents_published, 9),
}


def token():
    return boto3.client('ssm').get_parameter(Name=TOKEN_PARAM, WithDecryption=True)['Parameter']['Value'].strip()


def start(workflow):
    """Ask GitHub to run the workflow on main now."""
    fetch(f'https://api.github.com/repos/{REPO}/actions/workflows/{workflow}/dispatches', 'POST', json.dumps({'ref': 'main'}).encode(),
          {'Authorization': 'Bearer ' + token(), 'Accept': 'application/vnd.github+json', 'Content-Type': 'application/json', 'X-GitHub-Api-Version': '2022-11-28'})


def lambda_handler(event, context):
    now = datetime.now(timezone.utc)
    report, wrong = {}, []
    for name, (workflow, newest, published, limit) in JOBS.items():  # one job's trouble never stops the other
        try:
            try:
                have = published()
            except (urllib.error.HTTPError, ValueError, KeyError):
                have = None  # nothing usable is published: start the job
            there_is = newest(now)
            started = bool(there_is and (have is None or there_is > have))
            if started:
                start(workflow)
            report[name] = {'published': have and have.isoformat(), 'newest': there_is and there_is.isoformat(), 'started': started}
            if have is None or (now - have).total_seconds() > limit * 3600:
                wrong.append(f'{name}: published run is {"missing" if have is None else have.isoformat()}, limit {limit} h')
        except urllib.error.HTTPError as e:
            hint = ' (the GitHub token is missing a permission or has expired)' if 'api.github.com' in (e.url or '') and e.code in (401, 403, 404) else ''
            wrong.append(f'{name}: HTTP {e.code} from {(e.url or "").split("?")[0]}{hint}')
        except Exception as e:
            wrong.append(f'{name}: {type(e).__name__}: {e}'[:200])
    print(json.dumps(report))
    if wrong:
        raise RuntimeError('; '.join(wrong))
    return report
