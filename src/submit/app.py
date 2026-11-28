
import json
import logging
import os
import uuid
from datetime import datetime, timezone

import boto3
from botocore.exceptions import ClientError

logger = logging.getLogger()
logger.setLevel(os.getenv("LOG_LEVEL", "INFO"))


REQUIRED_FIELDS = {
    "title",
    "service",
    "environment",
    "description",
}

ALLOWED_ENVIRONMENTS = {
    "development",
    "staging",
    "production",
}


def get_aws_clients():
    """Create AWS clients using AWS or a configured local endpoint."""
    endpoint_url = os.getenv("LOCAL_AWS_ENDPOINT_URL")

    client_config = (
        {"endpoint_url": endpoint_url}
        if endpoint_url
        else {}
    )

    s3 = boto3.client("s3", **client_config)
    sqs = boto3.client("sqs", **client_config)
    dynamodb = boto3.resource("dynamodb", **client_config)

    # Safe diagnostics: never log actual credentials.
    logger.info(
        "AWS environment: endpoint=%s region=%s "
        "access_key_is_testing=%s secret_key_present=%s",
        endpoint_url,
        os.getenv("AWS_DEFAULT_REGION") or os.getenv("AWS_REGION"),
        os.getenv("AWS_ACCESS_KEY_ID") == "testing",
        bool(os.getenv("AWS_SECRET_ACCESS_KEY")),
    )

    logger.info(
        "Actual boto3 client endpoints: S3=%s SQS=%s DynamoDB=%s",
        s3.meta.endpoint_url,
        sqs.meta.endpoint_url,
        dynamodb.meta.client.meta.endpoint_url,
    )

    return s3, sqs, dynamodb


def response(status_code: int, body: dict) -> dict:
    return {
        "statusCode": status_code,
        "headers": {
            "Content-Type": "application/json",
        },
        "body": json.dumps(body),
    }


def validate_incident(payload: dict) -> str | None:
    if not isinstance(payload, dict):
        return "Request body must be a JSON object."

    missing = REQUIRED_FIELDS - payload.keys()

    if missing:
        return (
            f"Missing required fields: "
            f"{', '.join(sorted(missing))}."
        )

    for field in (
        "title",
        "service",
        "environment",
        "description",
    ):
        if (
            not isinstance(payload.get(field), str)
            or not payload[field].strip()
        ):
            return (
                f"Field '{field}' must be "
                "a non-empty string."
            )

    if payload["environment"] not in ALLOWED_ENVIRONMENTS:
        return (
            "Environment must be development, staging, or production."
        )

    if (
        len(payload["title"]) > 160
        or len(payload["description"]) > 5000
    ):
        return "Title or description exceeds the allowed length."

    logs = payload.get("logs", [])

    if not isinstance(logs, list) or len(logs) > 50:
        return "Logs must be an array containing at most 50 entries."

    if any(
        not isinstance(line, str) or len(line) > 2000
        for line in logs
    ):
        return (
            "Each log entry must be a string "
            "of at most 2000 characters."
        )

    return None


def log_aws_error(operation: str, incident_id: str, exc: Exception):
    """Log useful AWS error details without exposing credentials."""
    if isinstance(exc, ClientError):
        error = exc.response.get("Error", {})
        logger.exception(
            "%s failed incidentId=%s aws_error_code=%s "
            "aws_error_message=%s",
            operation,
            incident_id,
            error.get("Code"),
            error.get("Message"),
        )
    else:
        logger.exception(
            "%s failed incidentId=%s error_type=%s",
            operation,
            incident_id,
            type(exc).__name__,
        )


def handler(event, context):
    # Step 1: Authenticate the request.
    headers = {
        key.lower(): value
        for key, value in (event.get("headers") or {}).items()
        if isinstance(key, str)
    }

    expected_key = os.environ.get("API_KEY", "")
    supplied_key = headers.get("x-api-key", "")

    if not expected_key or supplied_key != expected_key:
        return response(401, {"error": "Unauthorized"})

    # Step 2: Parse and validate the request.
    try:
        payload = json.loads(event.get("body") or "{}")
    except (json.JSONDecodeError, TypeError):
        return response(
            400,
            {"error": "Request body must contain valid JSON."},
        )

    error = validate_incident(payload)

    if error:
        return response(400, {"error": error})

    # Step 3: Check required infrastructure configuration.
    required_environment_variables = (
        "RAW_BUCKET",
        "INCIDENT_QUEUE_URL",
        "INCIDENTS_TABLE",
    )

    missing_variables = [
        name
        for name in required_environment_variables
        if not os.environ.get(name)
    ]

    if missing_variables:
        logger.error(
            "Missing required environment variables: %s",
            ", ".join(missing_variables),
        )
        return response(
            500,
            {"error": "Service configuration is incomplete."},
        )

    bucket = os.environ["RAW_BUCKET"]
    queue_url = os.environ["INCIDENT_QUEUE_URL"]
    table_name = os.environ["INCIDENTS_TABLE"]

    # Important diagnostic: shows the actual runtime configuration.
    logger.info(
        "Submit configuration: bucket=%r queue_url=%r table=%r",
        bucket,
        queue_url,
        table_name,
    )

    incident_id = str(uuid.uuid4())
    created_at = datetime.now(timezone.utc).isoformat()

    record = {
        **payload,
        "incidentId": incident_id,
        "createdAt": created_at,
        "status": "queued",
    }

    object_key = f"incidents/{incident_id}/raw.json"

    # Step 4: Create AWS clients.
    try:
        s3, sqs, dynamodb = get_aws_clients()
        table = dynamodb.Table(table_name)

    except Exception as exc:
        log_aws_error(
            "AWS client initialization",
            incident_id,
            exc,
        )
        return response(
            503,
            {"error": "Service infrastructure is unavailable."},
        )

    # Step 5: Verify that the configured S3 bucket exists.
    try:
        s3.head_bucket(Bucket=bucket)

        logger.info(
            "S3 bucket verification successful bucket=%r",
            bucket,
        )

    except Exception as exc:
        log_aws_error(
            "S3 bucket verification",
            incident_id,
            exc,
        )
        return response(
            503,
            {"error": "Incident storage is unavailable."},
        )

    # Step 6: Persist the original incident in S3.
    try:
        s3.put_object(
            Bucket=bucket,
            Key=object_key,
            Body=json.dumps(record).encode("utf-8"),
            ContentType="application/json",
            ServerSideEncryption="AES256",
        )

        logger.info(
            "S3 persistence successful incidentId=%s bucket=%r key=%s",
            incident_id,
            bucket,
            object_key,
        )

    except Exception as exc:
        log_aws_error(
            "S3 persistence",
            incident_id,
            exc,
        )
        return response(
            503,
            {
                "error": (
                    "Incident could not be persisted. Please retry."
                )
            },
        )

    # Step 7: Persist incident metadata in DynamoDB.
    try:
        table.put_item(
            Item={
                "incidentId": incident_id,
                "title": payload["title"],
                "service": payload["service"],
                "environment": payload["environment"],
                "createdAt": created_at,
                "status": "queued",
            }
        )

        logger.info(
            "DynamoDB persistence successful incidentId=%s",
            incident_id,
        )

    except Exception as exc:
        log_aws_error(
            "DynamoDB persistence",
            incident_id,
            exc,
        )

        # Compensating action: remove the S3 object
        # because the DynamoDB record was not created.
        try:
            s3.delete_object(
                Bucket=bucket,
                Key=object_key,
            )

            logger.info(
                "Rolled back S3 object incidentId=%s",
                incident_id,
            )

        except Exception as rollback_exc:
            log_aws_error(
                "S3 rollback",
                incident_id,
                rollback_exc,
            )

        return response(
            503,
            {
                "error": (
                    "Incident could not be persisted. Please retry."
                )
            },
        )

    # Step 8: Enqueue the incident for asynchronous processing.
    try:
        sqs.send_message(
            QueueUrl=queue_url,
            MessageBody=json.dumps({
                "incidentId": incident_id,
                "s3Key": object_key,
            }),
        )

        logger.info(
            "SQS enqueue successful incidentId=%s",
            incident_id,
        )

    except Exception as exc:
        log_aws_error(
            "SQS enqueue",
            incident_id,
            exc,
        )

        try:
            table.update_item(
                Key={
                    "incidentId": incident_id,
                },
                UpdateExpression="SET #status = :failed",
                ExpressionAttributeNames={
                    "#status": "status",
                },
                ExpressionAttributeValues={
                    ":failed": "enqueue_failed",
                },
            )

        except Exception as update_exc:
            log_aws_error(
                "DynamoDB enqueue status update",
                incident_id,
                update_exc,
            )

        return response(
            503,
            {
                "error": (
                    "Incident was stored but could not be queued."
                )
            },
        )

    # Step 9: Return successful response.
    logger.info(
        "Incident accepted incidentId=%s service=%s",
        incident_id,
        payload["service"],
    )

    return response(
        202,
        {
            "incidentId": incident_id,
            "status": "queued",
            "message": (
                "Incident accepted for asynchronous analysis."
            ),
        },
    )
