
import json
import logging
import os

import boto3

logger = logging.getLogger()
logger.setLevel(os.getenv("LOG_LEVEL", "INFO"))


# Support both real AWS and a local AWS-compatible endpoint (Moto).
endpoint_url = os.getenv("LOCAL_AWS_ENDPOINT_URL")

dynamodb = boto3.resource(
    "dynamodb",
    **(
        {"endpoint_url": endpoint_url}
        if endpoint_url
        else {}
    ),
)


def response(status_code: int, body: dict) -> dict:
    return {
        "statusCode": status_code,
        "headers": {"Content-Type": "application/json"},
        "body": json.dumps(body, default=str),
    }


def handler(event, context):
    headers = {
        key.lower(): value
        for key, value in (event.get("headers") or {}).items()
    }

    expected_key = os.environ.get("API_KEY", "")
    supplied_key = headers.get("x-api-key", "")

    if not expected_key or supplied_key != expected_key:
        return response(401, {"error": "Unauthorized"})

    incident_id = (
        (event.get("pathParameters") or {}).get("incidentId")
    )

    if not incident_id:
        return response(
            400,
            {"error": "incidentId is required"},
        )

    try:
        table = dynamodb.Table(os.environ["INCIDENTS_TABLE"])

        result = table.get_item(
            Key={"incidentId": incident_id}
        )

        item = result.get("Item")

    except Exception:
        logger.exception(
            "Failed to retrieve incident incidentId=%s",
            incident_id,
        )

        return response(
            503,
            {"error": "Unable to retrieve incident. Please retry."},
        )

    if not item:
        return response(
            404,
            {"error": "Incident not found"},
        )

    return response(200, item)

