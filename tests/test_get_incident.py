import json

import pytest

from src.get_incident import app as get_incident_app


class FakeTable:
    def __init__(self, item=None, error=None):
        self.item = item
        self.error = error

    def get_item(self, Key):
        if self.error:
            raise self.error

        return {"Item": self.item} if self.item else {}


class FakeDynamoDB:
    def __init__(self, table):
        self.table = table

    def Table(self, table_name):
        assert table_name == "incidents-table"
        return self.table


@pytest.fixture
def configure_environment(monkeypatch):
    monkeypatch.setenv("API_KEY", "test-api-key")
    monkeypatch.setenv("INCIDENTS_TABLE", "incidents-table")


def test_get_incident_successfully_returns_incident(
    monkeypatch,
    configure_environment,
):
    expected_item = {
        "incidentId": "incident-123",
        "title": "Payment API latency",
        "service": "payment-service",
        "status": "completed",
    }

    table = FakeTable(item=expected_item)

    monkeypatch.setattr(
        get_incident_app,
        "dynamodb",
        FakeDynamoDB(table),
    )

    event = {
        "headers": {"x-api-key": "test-api-key"},
        "pathParameters": {"incidentId": "incident-123"},
    }

    result = get_incident_app.handler(event, None)

    assert result["statusCode"] == 200
    assert json.loads(result["body"]) == expected_item


def test_get_incident_rejects_invalid_api_key(
    configure_environment,
):
    event = {
        "headers": {"x-api-key": "wrong-key"},
        "pathParameters": {"incidentId": "incident-123"},
    }

    result = get_incident_app.handler(event, None)

    assert result["statusCode"] == 401
    assert json.loads(result["body"]) == {
        "error": "Unauthorized"
    }


def test_get_incident_rejects_missing_incident_id(
    configure_environment,
):
    event = {
        "headers": {"x-api-key": "test-api-key"},
        "pathParameters": {},
    }

    result = get_incident_app.handler(event, None)

    assert result["statusCode"] == 400
    assert json.loads(result["body"]) == {
        "error": "incidentId is required"
    }


def test_get_incident_returns_404_when_not_found(
    monkeypatch,
    configure_environment,
):
    table = FakeTable(item=None)

    monkeypatch.setattr(
        get_incident_app,
        "dynamodb",
        FakeDynamoDB(table),
    )

    event = {
        "headers": {"x-api-key": "test-api-key"},
        "pathParameters": {"incidentId": "missing-incident"},
    }

    result = get_incident_app.handler(event, None)

    assert result["statusCode"] == 404
    assert json.loads(result["body"]) == {
        "error": "Incident not found"
    }


def test_get_incident_returns_503_when_dynamodb_fails(
    monkeypatch,
    configure_environment,
):
    table = FakeTable(error=Exception("DynamoDB unavailable"))

    monkeypatch.setattr(
        get_incident_app,
        "dynamodb",
        FakeDynamoDB(table),
    )

    event = {
        "headers": {"x-api-key": "test-api-key"},
        "pathParameters": {"incidentId": "incident-123"},
    }

    result = get_incident_app.handler(event, None)

    assert result["statusCode"] == 503
    assert json.loads(result["body"]) == {
        "error": "Unable to retrieve incident. Please retry."
    }
