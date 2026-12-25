"""AWS Lambda entry point for the MWT rain-now job.

Runs when NOAA announces a new MRMS PrecipRate file (SNS), or on a
schedule. Writes rain-now.json to the MWT live bucket on Cloudflare R2,
and skips the work when the newest radar time has already been written.

The R2 address and upload key are read at run time from AWS Systems
Manager Parameter Store (names in R2_PARAMS); none are in this code.
"""
import json, os

import boto3

import rain_now

BUCKET = os.environ['OUTPUT_BUCKET']
KEY = os.environ.get('OUTPUT_KEY', 'rain-now.json')
R2_PARAMS = os.environ.get('R2_PARAMS', '/mwt/r2/')
_R2 = None
HERE = os.path.dirname(os.path.abspath(__file__))
POINTS = None  # {id: [lat, lon]}, built into the package from src/data/places.json


def stamp_from_event(event):
    """Radar time from an SNS notice of a new PrecipRate file, else None."""
    for rec in event.get('Records', []):
        msg = rec.get('Sns', {}).get('Message')
        if not msg:
            continue
        try:
            body = json.loads(msg)
        except ValueError:
            continue
        for r in body.get('Records', []):
            key = r.get('s3', {}).get('object', {}).get('key', '')
            if f"/{rain_now.PRODUCTS['rate']}/" in key and key.endswith('.grib2.gz'):
                return rain_now.stamp_of(key)
    return None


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


def current_valid():
    """Radar time already written, or None."""
    s3 = r2()
    try:
        obj = s3.get_object(Bucket=BUCKET, Key=KEY)
        return json.loads(obj['Body'].read()).get('valid')
    except s3.exceptions.NoSuchKey:
        return None


def lambda_handler(event, context):
    stamp = stamp_from_event(event) or rain_now.latest_stamp()
    have = current_valid()
    if have and have >= rain_now.iso(stamp):
        return {'skipped': True, 'valid': rain_now.iso(stamp), 'have': have}
    global POINTS
    if POINTS is None:
        with open(os.path.join(HERE, 'points.json')) as f:
            POINTS = json.load(f)
    record = rain_now.rain_now(POINTS, stamp)
    r2().put_object(
        Bucket=BUCKET, Key=KEY,
        Body=json.dumps(record, separators=(',', ':')).encode(),
        ContentType='application/json',
        CacheControl='max-age=60',
    )
    return {'written': True, 'valid': record['valid'], 'points': len(record['points'])}
