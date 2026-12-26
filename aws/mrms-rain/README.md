# Rain now (NOAA MRMS radar)

Reads the NOAA MRMS radar rain rate (PrecipRate, every 2 minutes, about
1 km grid) at each MWT launch and writes one small file, `rain-now.json`,
to the MWT live bucket on Cloudflare R2 (`mwt-live`), where the app reads it.
It reports the radar estimate only: no forecast, no smoothing, no
thresholds and no verdicts. The app labels it as a radar estimate and
shows its age.

| File | What it is |
| --- | --- |
| `rain_now.py` | Finds the newest file, decodes it (GRIB2, PNG packed) and samples each launch |
| `handler.py` | AWS Lambda entry point; skips a radar time it has already written |
| `template.yaml` | AWS setup for stack `mwt-mrms-rain` (us-east-2) |
| `build_package.sh` | Builds the code package; launch points come from the app's `src/data/places.json` |
| `../../tests/mrms_rain_test.py` | Checks, with no network |
| `../../.github/workflows/deploy-mrms-rain.yml` | Deploy, gated by the `aws` environment's required reviewer |

## Output

```json
{
  "source": "NOAA MRMS (NSSL) via NOAA Open Data Dissemination",
  "kind": "radar estimate",
  "product": "PrecipRate",
  "valid": "2026-12-24T17:30:00Z",
  "generated": "2026-12-24T17:33:43Z",
  "grid_deg": 0.01,
  "notes": [],
  "points": {
    "sebago-canoe-club": {"rate_in_hr": 0.26, "rate_mm_hr": 6.6, "flag": 1, "rqi": 1.0}
  }
}
```

- `valid`: the radar time (UTC). Age = now minus `valid`.
- `rate_in_hr` / `rate_mm_hr`: radar rain rate; `null` with `note` when MRMS has no value there.
- `flag`: MRMS precipitation type code. `rqi`: radar quality, 0 to 1.

## Where the file goes

The job runs in AWS, next to NOAA's radar files, and writes to Cloudflare
R2. It reads three values from AWS Systems Manager Parameter Store
(us-east-2) at run time; none are in this repository:

| Name | Type | Value |
| --- | --- | --- |
| `/mwt/r2/endpoint` | String | The R2 S3 API address for the account |
| `/mwt/r2/access-key-id` | SecureString | Access key of an R2 token limited to `mwt-live`, Object Read & Write |
| `/mwt/r2/secret-access-key` | SecureString | Secret of that token |

## How it runs

- `Trigger=schedule` (default): every 2 minutes, by EventBridge Scheduler in
  us-east-2. The job skips a radar time it has already written.
- `Trigger=sns`: NOAA's public topic `NewMRMSObject` announces each new file;
  a filter passes only `CONUS/PrecipRate_00.00/`. The topic is in us-east-1,
  which the account's current AWS plan blocks, so this is not used for now.

Data: NOAA MRMS on the NOAA Open Data Dissemination program (bucket
`noaa-mrms-pds`), public, no key. MRMS codes: -1 no coverage, -3 missing.
