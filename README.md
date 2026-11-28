# SignalOps AI – Serverless Incident Management & AI Triage

SignalOps AI is an event-driven incident management platform built with AWS serverless services. It accepts incident reports, stores incident data, queues asynchronous processing, and generates AI-assisted triage recommendations.

## Key Features

- Incident intake through an API.
- Raw incident storage in Amazon S3.
- Asynchronous processing using Amazon SQS.
- Incident state and analysis storage in Amazon DynamoDB.
- AWS Lambda functions for submission, retrieval, and triage.
- AI-assisted severity classification, incident summaries, probable causes, and investigation checklists.
- Mock analysis mode for local development and testing.
- Error handling and retry-oriented queue architecture.

## Architecture

1. **Incident submission:** API Gateway routes requests to the Submit Incident Lambda.
2. **Storage:** Incident data is persisted in Amazon S3 and DynamoDB.
3. **Queueing:** An SQS message triggers asynchronous processing.
4. **AI triage:** The Worker Lambda generates incident analysis and recommendations.
5. **Retrieval:** The Get Incident Lambda retrieves incident details and analysis.

## Technology Stack

- Python
- AWS Lambda
- Amazon API Gateway
- Amazon S3
- Amazon SQS
- Amazon DynamoDB
- AWS SAM
- Docker
- Moto (local AWS service simulation)
- Pytest
- OpenAI API integration

## Testing and Validation

The project has passed the following checks:

- **46 automated tests passed**
- AWS SAM template validation passed
- AWS SAM build passed
- Direct Lambda integration checks completed for submission, retrieval, and worker processing

## Local Development

The project was tested locally using AWS SAM, Docker, and Moto.

The local configuration uses simulated AWS credentials and a local Moto endpoint. The worker also supports mock analysis mode to test the processing workflow without requiring a live AI API key.

Run automated tests:

```powershell
python -m pytest -v
```

Validate the SAM template:

```powershell
sam validate --lint
```

Build the application:

```powershell
sam build --region ap-south-1
```

## Known Local Testing Limitation

The direct Lambda integration checks succeeded, but the local API Gateway emulation through `sam local start-api` returned an S3 storage availability error during the final HTTP POST test. This local HTTP integration issue remains unresolved.

The project has not been deployed to AWS.

## Project Goal

The goal of SignalOps AI is to demonstrate how serverless cloud architecture and AI-assisted analysis can help engineering teams organize incidents, understand potential causes, and follow structured investigation steps.

## Architecture Diagram

![SignalOps AI Architecture](docs/architecture.png)

**Note:** The platform provides recommendations for human review; it does not autonomously remediate production incidents.