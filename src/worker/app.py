
import json
import logging
import os
import uuid
from datetime import datetime, timedelta, timezone

import boto3
from botocore.exceptions import ClientError

from analysis import analyze_incident


logger = logging.getLogger()
logger.setLevel(os.getenv("LOG_LEVEL", "INFO"))


def get_aws_clients():
    """Create AWS clients using AWS or a configured local endpoint."""
    endpoint_url = os.getenv("LOCAL_AWS_ENDPOINT_URL")

    client_config = (
        {"endpoint_url": endpoint_url}
        if endpoint_url
        else {}
    )

    s3 = boto3.client("s3", **client_config)
    dynamodb = boto3.resource("dynamodb", **client_config)

    return s3, dynamodb


def is_conditional_check_failed(error):
    """Check whether a DynamoDB condition prevented an update."""
    return (
        isinstance(error, ClientError)
        and error.response.get("Error", {}).get("Code")
        == "ConditionalCheckFailedException"
    )


def claim_incident(table, incident_id, claim_token):
    """
    Atomically claim an incident for processing.

    An incident can be claimed when:
    - It has no status.
    - It is queued.
    - It is failed and ready for retry.
    - It is processing but its lease has expired.
    """
    now = datetime.now(timezone.utc)

    lease_seconds = max(
        1,
        int(os.getenv("PROCESSING_LEASE_SECONDS", "300")),
    )

    started_at = now.isoformat()
    lease_expiry = (
        now - timedelta(seconds=lease_seconds)
    ).isoformat()

    table.update_item(
        Key={"incidentId": incident_id},
        UpdateExpression=(
            "SET #status = :processing, "
            "processingStartedAt = :started_at, "
            "processingToken = :claim_token"
        ),
        ConditionExpression=(
            "attribute_not_exists(#status) "
            "OR #status = :queued "
            "OR #status = :failed "
            "OR ("
            "#status = :processing "
            "AND ("
            "attribute_not_exists(processingStartedAt) "
            "OR processingStartedAt < :lease_expiry"
            ")"
            ")"
        ),
        ExpressionAttributeNames={
            "#status": "status",
        },
        ExpressionAttributeValues={
            ":processing": "processing",
            ":queued": "queued",
            ":failed": "failed",
            ":started_at": started_at,
            ":lease_expiry": lease_expiry,
            ":claim_token": claim_token,
        },
    )

    return started_at


def mark_incident_failed(table, incident_id, claim_token):
    """
    Mark the incident failed only if this worker still owns its claim.
    """
    table.update_item(
        Key={"incidentId": incident_id},
        UpdateExpression=(
            "SET #status = :failed "
            "REMOVE processingStartedAt, processingToken"
        ),
        ConditionExpression=(
            "#status = :processing "
            "AND processingToken = :claim_token"
        ),
        ExpressionAttributeNames={
            "#status": "status",
        },
        ExpressionAttributeValues={
            ":failed": "failed",
            ":processing": "processing",
            ":claim_token": claim_token,
        },
    )


def handler(event, context):
    s3, dynamodb = get_aws_clients()

    table = dynamodb.Table(os.environ["INCIDENTS_TABLE"])
    batch_failures = []

    for record in event.get("Records", []):
        message_id = record["messageId"]
        incident_id = None
        claim_token = None

        try:
            # Parse the SQS message.
            message = json.loads(record["body"])
            incident_id = message["incidentId"]

            # Generate a unique token for this worker's claim.
            claim_token = uuid.uuid4().hex

            # Atomically claim the incident.
            try:
                claim_incident(
                    table,
                    incident_id,
                    claim_token,
                )

            except ClientError as exc:
                if is_conditional_check_failed(exc):
                    logger.info(
                        "Skipping incident already claimed or completed "
                        "incidentId=%s",
                        incident_id,
                    )
                    continue

                raise

            # Retrieve the original incident from S3.
            raw = s3.get_object(
                Bucket=os.environ["RAW_BUCKET"],
                Key=message["s3Key"],
            )

            incident = json.loads(raw["Body"].read())

            # Perform AI-powered incident analysis.
            analysis = analyze_incident(incident)

            completed_at = datetime.now(
                timezone.utc
            ).isoformat()

            # Persist the result only if this worker still owns the claim.
            try:
                table.update_item(
                    Key={"incidentId": incident_id},
                    UpdateExpression=(
                        "SET #status = :completed, "
                        "analysis = :analysis, "
                        "severity = :severity, "
                        "completedAt = :completed_at "
                        "REMOVE processingStartedAt, processingToken"
                    ),
                    ConditionExpression=(
                        "#status = :processing "
                        "AND processingToken = :claim_token "
                        "AND attribute_not_exists(completedAt)"
                    ),
                    ExpressionAttributeNames={
                        "#status": "status",
                    },
                    ExpressionAttributeValues={
                        ":completed": "completed",
                        ":processing": "processing",
                        ":analysis": analysis,
                        ":severity": analysis["severity"],
                        ":completed_at": completed_at,
                        ":claim_token": claim_token,
                    },
                )

            except ClientError as exc:
                if is_conditional_check_failed(exc):
                    logger.info(
                        "Worker no longer owns incident claim; "
                        "completion skipped incidentId=%s",
                        incident_id,
                    )
                    continue

                raise

            logger.info(
                "Incident triaged incidentId=%s severity=%s",
                incident_id,
                analysis["severity"],
            )

        except Exception:
            logger.exception(
                "Incident processing failed messageId=%s",
                message_id,
            )

            # Release the claim by marking the incident failed.
            # The SQS retry can then claim it again immediately.
            if incident_id and claim_token:
                try:
                    mark_incident_failed(
                        table,
                        incident_id,
                        claim_token,
                    )

                except ClientError as exc:
                    if is_conditional_check_failed(exc):
                        logger.info(
                            "Could not mark incident failed because "
                            "the worker no longer owns its claim "
                            "incidentId=%s",
                            incident_id,
                        )
                    else:
                        logger.exception(
                            "Failed to update incident status "
                            "incidentId=%s",
                            incident_id,
                        )

                except Exception:
                    logger.exception(
                        "Unexpected error while marking incident failed "
                        "incidentId=%s",
                        incident_id,
                    )

            batch_failures.append({
                "itemIdentifier": message_id
            })

    return {"batchItemFailures": batch_failures}

