
import sys
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / "src" / "worker"))

import analysis
from analysis import ALLOWED_SEVERITIES, analyze_incident


@pytest.fixture
def incident():
    return {
        "title": "Checkout latency spike",
        "service": "checkout-api",
        "environment": "production",
        "description": "Latency increased after deployment.",
        "logs": ["timeout calling inventory"],
    }


def mock_openai_response(monkeypatch, response_content):
    mock_client = MagicMock()

    mock_client.chat.completions.create.return_value = SimpleNamespace(
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(content=response_content)
            )
        ]
    )

    monkeypatch.setattr(
        analysis,
        "OpenAI",
        lambda **kwargs: mock_client,
    )

    monkeypatch.setenv("OPENAI_API_KEY", "test-api-key")

    return mock_client


def test_supported_severity_values():
    assert ALLOWED_SEVERITIES == {
        "low", "medium", "high", "critical"
    }


@pytest.mark.parametrize(
    "severity",
    ["low", "medium", "high", "critical"],
)
def test_supported_severity_is_preserved(
    monkeypatch, incident, severity
):
    response = {
        "summary": "Checkout latency increased.",
        "severity": severity,
        "category": "performance",
        "probable_causes": ["Recent deployment"],
        "investigation_steps": ["Check application logs"],
        "customer_impact": "Checkout requests may be delayed.",
    }

    mock_openai_response(monkeypatch, json.dumps(response))

    result = analyze_incident(incident)

    assert result["severity"] == severity


def test_unsupported_severity_defaults_to_medium(
    monkeypatch, incident
):
    response = {
        "summary": "Latency issue",
        "severity": "urgent",
        "category": "performance",
        "probable_causes": [],
        "investigation_steps": [],
        "customer_impact": "Unknown",
    }

    mock_openai_response(monkeypatch, json.dumps(response))

    result = analyze_incident(incident)

    assert result["severity"] == "medium"


def test_missing_string_fields_are_normalized(
    monkeypatch, incident
):
    response = {
        "severity": "high",
        "probable_causes": [],
        "investigation_steps": [],
    }

    mock_openai_response(monkeypatch, json.dumps(response))

    result = analyze_incident(incident)

    assert result["summary"] == "Not provided by the analysis."
    assert result["category"] == "Not provided by the analysis."
    assert result["customer_impact"] == "Not provided by the analysis."


def test_invalid_array_fields_are_normalized(
    monkeypatch, incident
):
    response = {
        "summary": "Latency issue",
        "severity": "high",
        "category": "performance",
        "probable_causes": "not a list",
        "investigation_steps": None,
        "customer_impact": "Some customers affected.",
    }

    mock_openai_response(monkeypatch, json.dumps(response))

    result = analyze_incident(incident)

    assert result["probable_causes"] == []
    assert result["investigation_steps"] == []


def test_analysis_arrays_are_limited_to_eight_items(
    monkeypatch, incident
):
    response = {
        "summary": "Latency issue",
        "severity": "high",
        "category": "performance",
        "probable_causes": [f"Cause {i}" for i in range(12)],
        "investigation_steps": [f"Step {i}" for i in range(12)],
        "customer_impact": "Some customers affected.",
    }

    mock_openai_response(monkeypatch, json.dumps(response))

    result = analyze_incident(incident)

    assert len(result["probable_causes"]) == 8
    assert len(result["investigation_steps"]) == 8


def test_analysis_array_items_are_limited_to_500_characters(
    monkeypatch, incident
):
    response = {
        "summary": "Latency issue",
        "severity": "high",
        "category": "performance",
        "probable_causes": ["A" * 600],
        "investigation_steps": ["B" * 600],
        "customer_impact": "Some customers affected.",
    }

    mock_openai_response(monkeypatch, json.dumps(response))

    result = analyze_incident(incident)

    assert len(result["probable_causes"][0]) == 500
    assert len(result["investigation_steps"][0]) == 500


def test_openai_is_called_with_json_response_format(
    monkeypatch, incident
):
    mock_client = mock_openai_response(
        monkeypatch,
        json.dumps({
            "summary": "Latency issue",
            "severity": "high",
            "category": "performance",
            "probable_causes": [],
            "investigation_steps": [],
            "customer_impact": "Unknown",
        }),
    )

    analyze_incident(incident)

    call_kwargs = mock_client.chat.completions.create.call_args.kwargs

    assert call_kwargs["response_format"] == {
        "type": "json_object"
    }
    assert call_kwargs["model"] == "gpt-4o-mini"


def test_empty_openai_response_raises_error(monkeypatch, incident):
    mock_openai_response(monkeypatch, "")

    with pytest.raises(ValueError, match="empty analysis response"):
        analyze_incident(incident)


def test_malformed_openai_json_raises_error(monkeypatch, incident):
    mock_openai_response(monkeypatch, "{invalid-json")

    with pytest.raises(ValueError, match="invalid JSON"):
        analyze_incident(incident)


def test_non_object_openai_response_raises_error(monkeypatch, incident):
    mock_openai_response(monkeypatch, json.dumps(["unexpected", "array"]))

    with pytest.raises(ValueError, match="JSON object"):
        analyze_incident(incident)
