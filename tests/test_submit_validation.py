
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / "src" / "submit"))
from app import validate_incident


def valid_payload():
    return {
        "title": "Checkout latency spike",
        "service": "checkout-api",
        "environment": "production",
        "description": "Latency increased after deployment.",
        "logs": ["timeout calling inventory"],
    }


def test_valid_incident_passes():
    assert validate_incident(valid_payload()) is None


def test_non_object_payload_is_rejected():
    assert "JSON object" in validate_incident(["invalid"])


def test_missing_required_field_is_rejected():
    payload = valid_payload()
    payload.pop("service")
    assert "Missing required fields" in validate_incident(payload)


@pytest.mark.parametrize("field", [
    "title", "service", "environment", "description"
])
def test_blank_required_field_is_rejected(field):
    payload = valid_payload()
    payload[field] = "   "
    assert "non-empty string" in validate_incident(payload)


def test_invalid_environment_is_rejected():
    payload = valid_payload()
    payload["environment"] = "prod"
    assert "Environment" in validate_incident(payload)


def test_oversized_title_is_rejected():
    payload = valid_payload()
    payload["title"] = "A" * 161
    assert "exceeds" in validate_incident(payload)


def test_oversized_description_is_rejected():
    payload = valid_payload()
    payload["description"] = "A" * 5001
    assert "exceeds" in validate_incident(payload)


def test_oversized_log_array_is_rejected():
    payload = valid_payload()
    payload["logs"] = ["line"] * 51
    assert "at most 50" in validate_incident(payload)


def test_logs_must_be_a_list():
    payload = valid_payload()
    payload["logs"] = "not a list"
    assert "array" in validate_incident(payload)


def test_non_string_log_entry_is_rejected():
    payload = valid_payload()
    payload["logs"] = ["valid log", 123]
    assert "Each log entry" in validate_incident(payload)


def test_oversized_log_entry_is_rejected():
    payload = valid_payload()
    payload["logs"] = ["A" * 2001]
    assert "Each log entry" in validate_incident(payload)
