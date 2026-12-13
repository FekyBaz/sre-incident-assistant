from pathlib import Path

from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)
LOG = Path("demo/n_plus_one_regression/incident.log").read_text()


def _request(**overrides):
    payload = {
        "incident": {
            "title": "API latency regression after deployment",
            "description": "Latency increased after the latest deployment.",
            "severity": "high",
        },
        "log_content": LOG,
    }
    payload.update(overrides)
    return payload


def test_correlation_endpoint_works_with_no_model_and_no_repository():
    response = client.post("/api/v1/correlations", json=_request())
    assert response.status_code == 200
    body = response.json()
    assert body["card"].startswith("INCIDENT CARD")
    assert body["result"]["mode"] == "deterministic"
    assert body["result"]["onset"].startswith("2026-10-04T10:05")
    assert body["findings"]


def test_correlation_endpoint_reports_missing_change_history_honestly():
    response = client.post("/api/v1/correlations", json=_request())
    limitations = response.json()["result"]["limitations"]
    assert any("No change history" in item for item in limitations)


def test_model_endpoint_says_it_is_unavailable_instead_of_failing_obscurely():
    response = client.post("/api/v1/investigations", json=_request())
    assert response.status_code == 503
    assert "correlations" in response.json()["detail"]
