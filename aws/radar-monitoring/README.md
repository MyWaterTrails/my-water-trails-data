# Radar operational monitoring

Deployed in AWS us-east-2 on December 26, 2026. The two CloudFormation stacks are:

- `mwt-mrms-rain`: original radar Lambda and `mwt-mrms-rain-errors` alarm. Its `ErrorAlarm` now sends alerts to the SNS topic `mwt-operations-alerts`.
- `mwt-radar-monitoring`: independent `mwt-radar-freshness-check` Lambda, running every five minutes, reads the publicly served Cloudflare R2 `mwt-live/rain-now.json` file. Source of the deployed stack: `template.json`.

The health checker reads the **radar's `valid` timestamp** and the HTTP **Last-Modified** timestamp, and verifies that the file contains launch points. It publishes `MWT/Radar` metrics to CloudWatch. Alarms monitor: radar data older than 15 minutes, published object older than 15 minutes, or checker execution failures. Both freshness alarms also treat missing check metrics as a problem.

Alerts route through AWS SNS `mwt-operations-alerts`, with an email subscription for the project's alert address. The recipient **must confirm the SNS subscription email** before delivery. Confirm receipt using a controlled test. There is no app-facing change; the app must still label stale radar data independently.

The initial live Lambda invocation returned healthy radar and public object ages. An initial alarm can show ALARM or INSUFFICIENT_DATA immediately after provisioning until scheduled datapoints have accumulated. The AWS stack is already deployed, but this branch is **for reviewed source control reconciliation**, not a new automatic deployment.

## Operations checklist
1. Confirmed: SNS email subscription for the project's alert address, verified via AWS ListSubscriptionsByTopic.
2. Confirm the new schedule runs and check CloudWatch log groups and metrics.
3. Verify all four alarms return to OK during ordinary operation.
4. Confirmed: non-disruptive SNS test message was accepted by AWS and user reported receiving it. A genuine CloudWatch alarm transition has not yet been simulated.
5. Keep the topic ARN and stack template aligned with AWS deployments.
6. Record thresholds and any future changes in MWT's infrastructure records.

Limitation: the public object Last-Modified check relies on the R2 public endpoint sending that HTTP header. If the header is absent, the corresponding write-age metric is not emitted, and its missing-data alarm will fire. Verify this behavior from actual Lambda runs.

## Email delivery verification — December 26, 2026 ET
The user confirmed receipt of the controlled SNS test message titled `MWT monitoring test - no action required`. This verifies email subscription and SNS email delivery, not the complete CloudWatch alarm-trigger path. No live radar pipeline was disrupted. The pull request remains pending review and merge.
