
import importlib.util
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import boto3
import pytest
from moto import mock_aws


# Load the worker module explicitly to avoid confusion with src/submit/app.py.
WORKER_PATH = Path(__file__).parents[1] / "src" / "worker" / "app.py"

SPEC = importlib.util.spec_from_file_location(
    "worker_app",
    WORKER_PATH,
)

if SPEC is None or SPEC.loader is None:
    raise ImportError(f"Could not load worker from {WORKER_PATH}")

worker_app = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(worker_app)


@pytest.fixture
def aws_resources(monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-south-1")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("INCIDENTS_TABLE", "SignalOpsIncidents")
    monkeypatch.setenv("RAW_BUCKET", "signalops-raw-test")
    monkeypatch.setenv("PROCESSING_LEASE_SECONDS", "300")

    with mock_aws():
        s3 = boto3.client("s3", region_name="ap-south-1")
        dynamodb = boto3.resource(
            "dynamodb",
            region_name="ap-south-1",
        )

        s3.create_bucket(
            Bucket="signalops-raw-test",
            CreateBucketConfiguration={
                "LocationConstraint": "ap-south-1"
            },
        )

        table = dynamodb.create_table(
            TableName="SignalOpsIncidents",
            KeySchema=[
                {"AttributeName": "incidentId", "KeyType": "HASH"}
            ],
            AttributeDefinitions=[
                {"AttributeName": "incidentId", "AttributeType": "S"}
            ],
            BillingMode="PAY_PER_REQUEST",
        )

        table.wait_until_exists()

        yield s3, table


def seed_incident(s3, table, status="queued"):
    incident = {
        "title": "Payment API returning errors",
        "service": "payment-api",
        "environment": "production",
        "description": "The payment endpoint is returning HTTP 500 errors.",
        "logs": ["Database connection timeout"],
    }

    s3.put_object(
        Bucket="signalops-raw-test",
        Key="incidents/test-incident/raw.json",
        Body=json.dumps(incident),
    )

    table.put_item(
        Item={
            "incidentId": "test-incident",
            "status": status,
        }
    )

    event = {
        "Records": [
            {
                "messageId": "message-1",
                "body": json.dumps({
                    "incidentId": "test-incident",
                    "s3Key": "incidents/test-incident/raw.json",
                }),
            }
        ]
    }

    return event


def successful_analysis():
    return {
        "severity": "high",
        "summary": "Payment API is experiencing errors.",
        "category": "availability",
        "customer_impact": "Customers may be unable to make payments.",
        "probable_causes": ["Database connection timeout"],
        "investigation_steps": ["Check database connectivity"],
    }


def test_worker_successfully_completes_incident(
    aws_resources,
    monkeypatch,
):
    s3, table = aws_resources
    event = seed_incident(s3, table)

    expected_analysis = successful_analysis()

    monkeypatch.setattr(
        worker_app,
        "analyze_incident",
        lambda incident: expected_analysis,
    )

    result = worker_app.handler(event, None)

    saved = table.get_item(
        Key={"incidentId": "test-incident"}
    )["Item"]

    assert result == {"batchItemFailures": []}
    assert saved["status"] == "completed"
    assert saved["severity"] == "high"
    assert saved["analysis"] == expected_analysis
    assert "completedAt" in saved

    # The processing claim should be removed after completion.
    assert "processingToken" not in saved
    assert "processingStartedAt" not in saved


def test_worker_skips_already_completed_incident(
    aws_resources,
    monkeypatch,
):
    s3, table = aws_resources
    event = seed_incident(s3, table, status="completed")

    def unexpected_analysis(incident):
        raise AssertionError(
            "Completed incident should not be analyzed"
        )

    monkeypatch.setattr(
        worker_app,
        "analyze_incident",
        unexpected_analysis,
    )

    result = worker_app.handler(event, None)

    saved = table.get_item(
        Key={"incidentId": "test-incident"}
    )["Item"]

    assert result == {"batchItemFailures": []}
    assert saved["status"] == "completed"


def test_worker_skips_incident_claimed_by_another_worker(
    aws_resources,
    monkeypatch,
):
    s3, table = aws_resources
    event = seed_incident(s3, table, status="processing")

    table.update_item(
        Key={"incidentId": "test-incident"},
        UpdateExpression=(
            "SET processingStartedAt = :started_at, "
            "processingToken = :token"
        ),
        ExpressionAttributeValues={
            ":started_at": datetime.now(
                timezone.utc
            ).isoformat(),
            ":token": "another-workers-token",
        },
    )

    def unexpected_analysis(incident):
        raise AssertionError(
            "Incident is already being processed"
        )

    monkeypatch.setattr(
        worker_app,
        "analyze_incident",
        unexpected_analysis,
    )

    result = worker_app.handler(event, None)

    saved = table.get_item(
        Key={"incidentId": "test-incident"}
    )["Item"]

    assert result == {"batchItemFailures": []}
    assert saved["status"] == "processing"
    assert saved["processingToken"] == "another-workers-token"


def test_worker_reclaims_incident_after_lease_expires(
    aws_resources,
    monkeypatch,
):
    s3, table = aws_resources
    event = seed_incident(s3, table, status="processing")

    expired_time = (
        datetime.now(timezone.utc) - timedelta(minutes=10)
    ).isoformat()

    table.update_item(
        Key={"incidentId": "test-incident"},
        UpdateExpression=(
            "SET processingStartedAt = :started_at, "
            "processingToken = :token"
        ),
        ExpressionAttributeValues={
            ":started_at": expired_time,
            ":token": "expired-workers-token",
        },
    )

    expected_analysis = successful_analysis()

    monkeypatch.setattr(
        worker_app,
        "analyze_incident",
        lambda incident: expected_analysis,
    )

    result = worker_app.handler(event, None)

    saved = table.get_item(
        Key={"incidentId": "test-incident"}
    )["Item"]

    assert result == {"batchItemFailures": []}
    assert saved["status"] == "completed"
    assert saved["analysis"] == expected_analysis
    assert "completedAt" in saved


def test_worker_returns_failed_message_for_analysis_error(
    aws_resources,
    monkeypatch,
):
    s3, table = aws_resources
    event = seed_incident(s3, table)

    def failed_analysis(incident):
        raise RuntimeError("Simulated AI service failure")

    monkeypatch.setattr(
        worker_app,
        "analyze_incident",
        failed_analysis,
    )

    result = worker_app.handler(event, None)

    assert result == {
        "batchItemFailures": [
            {"itemIdentifier": "message-1"}
        ]
    }

    saved = table.get_item(
        Key={"incidentId": "test-incident"}
    )["Item"]

    # Failed analysis must release the claim for an SQS retry.
    assert saved["status"] == "failed"
    assert "processingToken" not in saved
    assert "processingStartedAt" not in saved


def test_worker_returns_failed_message_for_invalid_json(
    aws_resources,
):
    _, _ = aws_resources

    event = {
        "Records": [
            {
                "messageId": "message-invalid",
                "body": "{invalid-json",
            }
        ]
    }

    result = worker_app.handler(event, None)

    assert result == {
        "batchItemFailures": [
            {"itemIdentifier": "message-invalid"}
        ]
    }
