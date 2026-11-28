
import json
import os
import importlib.util
from pathlib import Path

import boto3
import pytest
from moto import mock_aws


# Explicitly load the submission API instead of worker/app.py.
SUBMIT_APP_PATH = (
    Path(__file__).resolve().parents[1]
    / "src"
    / "submit"
    / "app.py"
)

spec = importlib.util.spec_from_file_location(
    "submit_app_module",
    SUBMIT_APP_PATH,
)

if spec is None or spec.loader is None:
    raise ImportError(
        f"Could not load submission API from {SUBMIT_APP_PATH}"
    )

submit_app = importlib.util.module_from_spec(spec)
spec.loader.exec_module(submit_app)


@pytest.fixture
def aws_environment(monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-south-1")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_SECURITY_TOKEN", "testing")
    monkeypatch.setenv("AWS_SESSION_TOKEN", "testing")

    monkeypatch.setenv("API_KEY", "test-api-key")
    monkeypatch.setenv("RAW_BUCKET", "signalops-test-raw")
    monkeypatch.setenv("INCIDENTS_TABLE", "signalops-test-incidents")

    with mock_aws():
        s3 = boto3.client("s3", region_name="ap-south-1")
        sqs = boto3.client("sqs", region_name="ap-south-1")
        dynamodb = boto3.resource("dynamodb", region_name="ap-south-1")

        s3.create_bucket(
            Bucket="signalops-test-raw",
            CreateBucketConfiguration={
                "LocationConstraint": "ap-south-1"
            },
        )

        queue = sqs.create_queue(
            QueueName="signalops-test-queue"
        )
        monkeypatch.setenv("INCIDENT_QUEUE_URL", queue["QueueUrl"])

        dynamodb.create_table(
            TableName="signalops-test-incidents",
            KeySchema=[
                {
                    "AttributeName": "incidentId",
                    "KeyType": "HASH",
                }
            ],
            AttributeDefinitions=[
                {
                    "AttributeName": "incidentId",
                    "AttributeType": "S",
                }
            ],
            BillingMode="PAY_PER_REQUEST",
        )

        yield s3, sqs, dynamodb


def valid_event():
    return {
        "headers": {
            "x-api-key": "test-api-key"
        },
        "body": json.dumps(
            {
                "title": "Checkout API is failing",
                "service": "checkout-api",
                "environment": "production",
                "description": "Users are receiving HTTP 500 errors.",
                "logs": [
                    "Database connection timeout",
                    "Request failed with status 500",
                ],
            }
        ),
    }


def test_submit_successfully_stores_and_queues_incident(
    aws_environment,
    monkeypatch,
):
    s3, sqs, dynamodb = aws_environment

    monkeypatch.setattr(
        submit_app,
        "get_aws_clients",
        lambda: (s3, sqs, dynamodb),
    )

    result = submit_app.handler(valid_event(), None)

    assert result["statusCode"] == 202

    body = json.loads(result["body"])
    incident_id = body["incidentId"]

    assert body["status"] == "queued"

    stored_object = s3.get_object(
        Bucket="signalops-test-raw",
        Key=f"incidents/{incident_id}/raw.json",
    )

    stored_incident = json.loads(
        stored_object["Body"].read()
    )

    assert stored_incident["incidentId"] == incident_id
    assert stored_incident["title"] == "Checkout API is failing"

    table = dynamodb.Table("signalops-test-incidents")
    database_item = table.get_item(
        Key={"incidentId": incident_id}
    )["Item"]

    assert database_item["status"] == "queued"

    messages = sqs.receive_message(
        QueueUrl=os.environ["INCIDENT_QUEUE_URL"],
        MaxNumberOfMessages=1,
    ).get("Messages", [])

    assert len(messages) == 1

    queued_message = json.loads(messages[0]["Body"])

    assert queued_message["incidentId"] == incident_id
    assert queued_message["s3Key"] == f"incidents/{incident_id}/raw.json"


def test_submit_rejects_invalid_api_key(
    aws_environment,
    monkeypatch,
):
    s3, sqs, dynamodb = aws_environment

    monkeypatch.setattr(
        submit_app,
        "get_aws_clients",
        lambda: (s3, sqs, dynamodb),
    )

    event = valid_event()
    event["headers"]["x-api-key"] = "wrong-key"

    result = submit_app.handler(event, None)

    assert result["statusCode"] == 401
    assert json.loads(result["body"])["error"] == "Unauthorized"


def test_submit_rejects_invalid_json(
    aws_environment,
    monkeypatch,
):
    s3, sqs, dynamodb = aws_environment

    monkeypatch.setattr(
        submit_app,
        "get_aws_clients",
        lambda: (s3, sqs, dynamodb),
    )

    event = valid_event()
    event["body"] = "{invalid-json"

    result = submit_app.handler(event, None)

    assert result["statusCode"] == 400
    assert "valid JSON" in json.loads(result["body"])["error"]


def test_submit_rejects_invalid_incident(
    aws_environment,
    monkeypatch,
):
    s3, sqs, dynamodb = aws_environment

    monkeypatch.setattr(
        submit_app,
        "get_aws_clients",
        lambda: (s3, sqs, dynamodb),
    )

    event = valid_event()
    event["body"] = json.dumps(
        {
            "title": "",
            "service": "checkout-api",
            "environment": "production",
            "description": "Test incident",
        }
    )

    result = submit_app.handler(event, None)

    assert result["statusCode"] == 400


def test_submit_returns_503_when_s3_persistence_fails(
    aws_environment,
    monkeypatch,
):
    s3, sqs, dynamodb = aws_environment

    def fail_put_object(**kwargs):
        raise RuntimeError("Simulated S3 failure")

    monkeypatch.setattr(
        s3,
        "put_object",
        fail_put_object,
    )

    monkeypatch.setattr(
        submit_app,
        "get_aws_clients",
        lambda: (s3, sqs, dynamodb),
    )

    result = submit_app.handler(valid_event(), None)

    assert result["statusCode"] == 503
    assert "could not be persisted" in json.loads(
        result["body"]
    )["error"]


def test_submit_returns_503_when_dynamodb_persistence_fails(
    aws_environment,
    monkeypatch,
):
    s3, sqs, dynamodb = aws_environment

    class FailingTable:
        def put_item(self, **kwargs):
            raise RuntimeError("Simulated DynamoDB failure")

    class FailingDynamoDB:
        def Table(self, table_name):
            return FailingTable()

    monkeypatch.setattr(
        submit_app,
        "get_aws_clients",
        lambda: (s3, sqs, FailingDynamoDB()),
    )

    result = submit_app.handler(valid_event(), None)

    assert result["statusCode"] == 503

    response_body = json.loads(result["body"])
    assert "could not be persisted" in response_body["error"]

    # Verify that the S3 object was deleted after DynamoDB failed.
    objects = s3.list_objects_v2(
        Bucket="signalops-test-raw"
    )

    assert objects.get("KeyCount", 0) == 0


def test_submit_returns_503_when_sqs_enqueue_fails(
    aws_environment,
    monkeypatch,
):
    s3, sqs, dynamodb = aws_environment

    def fail_send_message(**kwargs):
        raise RuntimeError("Simulated SQS failure")

    monkeypatch.setattr(
        sqs,
        "send_message",
        fail_send_message,
    )

    monkeypatch.setattr(
        submit_app,
        "get_aws_clients",
        lambda: (s3, sqs, dynamodb),
    )

    result = submit_app.handler(valid_event(), None)

    assert result["statusCode"] == 503

    assert "could not be queued" in json.loads(
        result["body"]
    )["error"]

    table = dynamodb.Table("signalops-test-incidents")
    items = table.scan()["Items"]

    assert len(items) == 1
    assert items[0]["status"] == "enqueue_failed"
