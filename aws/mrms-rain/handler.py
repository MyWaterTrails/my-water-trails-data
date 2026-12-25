"""AWS Lambda entry point for the MWT rain-now job.

Runs when NOAA announces a new MRMS PrecipRate file (SNS), or on a
schedule. Writes rain-now.json to the output bucket, and skips the work
when the newest radar time has already been written.
"""
import json, os

import boto3

import rain_now

S3 = boto3.client('s3')
BUCKET = os.environ['OUTPUT_BUCKET']
KEY = os.environ.get('OUTPUT_KEY', 'rain-now.json')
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


def current_valid():
    """Radar time already written, or None."""
    try:
        obj = S3.get_object(Bucket=BUCKET, Key=KEY)
        return json.loads(obj['Body'].read()).get('valid')
    except S3.exceptions.NoSuchKey:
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
    S3.put_object(
        Bucket=BUCKET, Key=KEY,
        Body=json.dumps(record, separators=(',', ':')).encode(),
        ContentType='application/json',
        CacheControl='max-age=60',
    )
    return {'written': True, 'valid': record['valid'], 'points': len(record['points'])}
