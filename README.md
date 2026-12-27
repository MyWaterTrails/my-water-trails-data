# My Water Trails data

Scheduled jobs that prepare public NOAA and NWS data for the My Water Trails app. Each job publishes its file to its own
branch (one commit, no history); the app reads those files. No keys or private data are kept here.

| Job | Workflow | Schedule | Publishes |
| --- | --- | --- | --- |
| Harbor currents, NOAA NYOFS model surface currents | `model-data.yml` | 4 times a day | `model-data/nyofs.json` |
| Notices: NWS marine alerts, USCG notices, Federal Register Coast Guard zones | `notices.yml` | hourly | `notices-data/notices.json` |
| Hourly rain, NOAA National Blend of Models (hourly amount and chance per launch, 36 hours) | `nbm-data.yml` | checks every 10 minutes | `nbm-data/nbm.json` |
| Rain now, NOAA MRMS radar rain rate per launch (AWS Lambda, us-east-2) | deploy workflow added once the `aws` environment is set up | every 2 minutes in AWS | see `aws/mrms-rain/README.md` |
| Job timer: starts the rain and current jobs when NOAA has a newer run (AWS Lambda, us-east-2) | `deploy-job-timer.yml` | every 10 minutes in AWS | nothing itself, see `aws/job-timer/README.md` |

The launch list comes from the app repository (`src/data/places.json` in `my-water-trails`), via `tools/get_places.sh`.

Deploys to AWS use GitHub's short-lived sign-in (OIDC) with the role in the repository variable `AWS_DEPLOY_ROLE_ARN`,
and wait for the required reviewer on the `aws` environment.

Data: NOAA and NWS public data. Not for navigation.

## How notice times are read

`starts` and `ends` are the hours a Coast Guard notice says it is in force. `message_ends` is when the Coast Guard retires
the message; it is never used as the end of the event. When the hours cannot be read with confidence, `starts` and `ends`
are empty, `time_confirmed` is false, `checks` says why, and the notice stays in the file with its original text.
`checks` can also hold points for a person to look at. Checks: `python3 tests/notices_test.py`.

## How changes are made

`main` holds the jobs. Each change is made on one short-lived branch, reviewed, merged into `main`, then deleted.
