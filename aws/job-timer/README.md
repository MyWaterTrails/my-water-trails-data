# Job timer

Starts the hourly rain job (`nbm-data.yml`) and the harbor current job (`model-data.yml`) on GitHub as soon as NOAA has a
newer run. GitHub starts scheduled jobs hours late: on December 25 and 26, 2026 the rain job, set to every 10 minutes,
ran 3.5 to 8 hours apart. A job that is asked for starts at once.

Every 10 minutes, `timer.py` compares NOAA's newest run with the published one and starts a job only when NOAA's is newer.
The jobs stay on GitHub, unchanged. Their own schedules stay as a backup.

| Published file | NOAA runs | Email when the published run is older than |
| --- | --- | --- |
| `nbm-data/nbm.json` | every hour, out 40 to 95 minutes later | 4 hours |
| `model-data/nyofs.json` | every 6 hours | 9 hours |

| Alarm | Meaning |
| --- | --- |
| `mwt-job-timer-late` | For 30 minutes: a check or a start failed, or a published run is past its limit |
| `mwt-job-timer-stopped` | No run for 30 minutes |

Both use the existing SNS topic `mwt-operations-alerts`.

## Before the first deploy

1. In GitHub, make a fine-grained access token for `my-water-trails-data` only, with one permission: Actions, read and
   write. Note its end date: the timer stops working that day, and the alarm says so.
2. In AWS Systems Manager Parameter Store (us-east-2), save it as `/mwt/github/job-timer-token`, type SecureString.
   Never put it in this repository.
3. The deploy role must be allowed to create the stack `mwt-job-timer` and the roles `mwt-job-timer` and
   `mwt-job-timer-schedule`.

Checks: `python3 tests/job_timer_test.py`. To undo: delete the stack `mwt-job-timer` and the token. The jobs go back to
GitHub's own schedule.
