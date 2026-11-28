# Portfolio completion checklist

## Before publishing
- Replace generic README wording with a short problem statement and your own screenshots.
- Add an architecture diagram showing API Gateway, submit Lambda, S3, SQS, worker Lambda, OpenAI API, DynamoDB, and CloudWatch.
- Add an example request and redacted example response.
- Add a short demo recording (60–90 seconds).
- Document design decisions: async queue, DLQ, idempotency guard, API-key handling, and why raw payloads are separated from structured analysis.
- Add deployment evidence only after deploying and testing in your own AWS account.

## Suggested demo
1. Submit a checkout latency incident.
2. Show the immediate 202 response and incident ID.
3. Show the SQS-triggered worker execution in CloudWatch.
4. Show the completed severity and investigation checklist from the GET endpoint.
5. Show a rejected request with an invalid API key.
6. Explain retry and DLQ behavior.

## Resume rule
Only list services and implementation details you have personally configured, deployed, and verified. If a feature remains planned or scaffolded, do not present it as completed experience.
