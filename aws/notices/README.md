# Notices every 10 minutes

Reads the same notices as the GitHub job (`tools/notices/collect.py`) every 10 minutes and writes `notices.json` to the
MWT live bucket on Cloudflare R2 (`mwt-live`). GitHub starts scheduled jobs late: the hourly notices job ran 4 to 8 hours
apart on December 25 and 26, 2026.

| File | What it is |
| --- | --- |
| `../../tools/notices/collect.py` | Reads and cleans the notices; shared with the GitHub job |
| `handler.py` | AWS Lambda entry point: reads the last file, collects, writes, reports a late source |
| `template.yaml` | AWS setup for stack `mwt-notices` (us-east-2) |
| `build_package.sh` | Builds the code package |
| `../../tests/notices_job_test.py` | Checks, with no network |
| `../../.github/workflows/deploy-notices.yml` | Deploy, gated by the `aws` environment's required reviewer |

## When a source cannot be read

- Its last good list stays in the file, less the notices that have ended since.
- `sources[].ok` is false and `sources[].checked` keeps the time of the last full read. Age = now minus `checked`.
  `generated` is only when the file was written, so it does not show that a source was read.
- An empty Coast Guard feed counts as a fault. The feed lists past notices too, so it is never empty.
- After 20 minutes without a read the run is reported as failed, and the second one in a row sends an email.

| Alarm | Meaning |
| --- | --- |
| `mwt-notices-late` | Two failed runs in a row, or a source not read for more than 20 minutes |
| `mwt-notices-stopped` | No run for 30 minutes |

Both use the existing SNS topic `mwt-operations-alerts`.

## Before the first deploy

- The R2 values are the ones the rain job already uses (`/mwt/r2/`, see `../mrms-rain/README.md`).
- The deploy role must be allowed to create the stack `mwt-notices` and the roles `mwt-notices` and `mwt-notices-schedule`.
- Not yet tested: whether the Coast Guard's feed (GovDelivery) answers requests from AWS. The last step of the deploy
  runs the job once and fails if it does not.

The app reads this file first (`src/data/uscg.js` in my-water-trails). When it is missing or more than an hour old, the app
uses the newer of this file and the GitHub copy. The GitHub job keeps running and publishes to `notices-data` as before.

To undo: delete the stack `mwt-notices`. The app then uses the GitHub copy.
