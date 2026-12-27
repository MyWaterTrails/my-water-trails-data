"""AWS Lambda entry point for the MWT notices job.

Every 10 minutes: reads the Coast Guard, NWS and Federal Register notices with tools/notices/collect.py and writes
notices.json to the MWT live bucket on Cloudflare R2. The last published file is read first, so a source that cannot be
reached keeps its last good list, with the time it was last checked.

When a source has not been read for LATE_MIN minutes the run is reported as failed, after the file is written, so the
alarm can send an email. The R2 address and upload key are read at run time from AWS Systems Manager Parameter Store
(names in R2_PARAMS); none are in this code.
"""
import json, os
from datetime import datetime, timezone

import boto3

import collect

BUCKET = os.environ['OUTPUT_BUCKET']
KEY = os.environ.get('OUTPUT_KEY', 'notices.json')
R2_PARAMS = os.environ.get('R2_PARAMS', '/mwt/r2/')
LATE_MIN = float(os.environ.get('LATE_MIN', '20'))
_R2 = None


def r2():
    """S3-compatible client for Cloudflare R2, built once per container."""
    global _R2
    if _R2 is None:
        names = [R2_PARAMS + n for n in ('endpoint', 'access-key-id', 'secret-access-key')]
        got = boto3.client('ssm').get_parameters(Names=names, WithDecryption=True)
        vals = {p['Name'][len(R2_PARAMS):]: p['Value'] for p in got['Parameters']}
        missing = [n for n in names if n[len(R2_PARAMS):] not in vals]
        if missing:
            raise RuntimeError('missing Parameter Store values: ' + ', '.join(missing))
        _R2 = boto3.client(
            's3', endpoint_url=vals['endpoint'], region_name='auto',
            aws_access_key_id=vals['access-key-id'],
            aws_secret_access_key=vals['secret-access-key'],
            **r2_config())
    return _R2


def r2_config():
    """Send upload checksums only when required: R2 does not accept every
    checksum header that newer AWS libraries add by default."""
    try:
        from botocore.config import Config
        return {'config': Config(request_checksum_calculation='when_required',
                                 response_checksum_validation='when_required')}
    except (ImportError, TypeError):
        return {}


def last_published():
    """The file now in the bucket, or None when there is none yet or it is not readable JSON.
    Any other error stops the run, so a kept list is never replaced by a shorter one."""
    s3 = r2()
    try:
        return json.loads(s3.get_object(Bucket=BUCKET, Key=KEY)['Body'].read())
    except (s3.exceptions.NoSuchKey, ValueError):
        return None


def late(sources, now, limit=None):
    """Sources not read in full for longer than the limit, or never."""
    limit = LATE_MIN if limit is None else limit
    out = []
    for s in sources:
        t = collect.parse(s.get('checked'))
        if t is None or (now - t).total_seconds() / 60 > limit:
            out.append(s['name'])
    return out


def lambda_handler(event, context):
    now = datetime.now(timezone.utc)
    previous = last_published()
    record = collect.collect(previous, now)
    ok = {s['name']: s['ok'] for s in record['sources']}
    for s in record['sources']:
        if not s['ok']:
            print(f"not read: {s['name']}: {s['error']}")
    if not any(ok.values()) and not previous:
        raise RuntimeError('no source could be read and there is no earlier file to keep')
    r2().put_object(
        Bucket=BUCKET, Key=KEY,
        Body=json.dumps(record, ensure_ascii=False, separators=(',', ':')).encode(),
        ContentType='application/json; charset=utf-8',
        CacheControl='max-age=60',
    )
    behind = late(record['sources'], now)
    if behind:
        raise RuntimeError('written, but not checked in time: ' + ', '.join(behind))
    return {'written': True, 'generated': record['generated'], 'notices': len(record['notices']), 'sources': ok}
