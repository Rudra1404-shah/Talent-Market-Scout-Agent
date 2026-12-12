"""FastAPI routes with the offline fakes. TestClient runs background tasks before returning."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from scout.web.app import create_app
from scout.web.runs import RunManager


@pytest.fixture
def client(fake_llm, jobs):
    with TestClient(create_app(RunManager())) as c:
        yield c


def test_index_renders(client):
    r = client.get("/")
    assert r.status_code == 200 and "Scout the market" in r.text


def test_missing_fields_rejected(client):
    r = client.post("/runs", data={"role": "", "location": "Bangalore"})
    assert r.status_code == 400 and "both a role and a location" in r.text


def test_clear_request_renders_brief(client):
    r = client.post("/runs", data={"role": "Data Analyst", "location": "Bangalore"})
    assert r.status_code == 200          # followed the redirect to the finished run
    assert "Hiring outlook" in r.text and "Competitive" in r.text
    run_id = str(r.url).rstrip("/").rsplit("/", 1)[-1]
    assert client.get(f"/api/runs/{run_id}").json()["status"] == "done"
    assert client.get(f"/runs/{run_id}/brief.json").json()["role"] == "Data Analyst"
    assert client.get(f"/runs/{run_id}/brief.md").text.startswith("# Talent market brief")


def test_ambiguous_request_pauses_then_resumes(client, fake_llm):
    fake_llm.ambiguous = True
    r = client.post("/runs", data={"role": "Engineer", "location": "Texas"})
    assert "A few questions before I search" in r.text
    run_id = str(r.url).rstrip("/").rsplit("/", 1)[-1]
    status = client.get(f"/api/runs/{run_id}").json()
    assert status["status"] == "paused" and len(status["questions"]) == 2

    r = client.post(f"/runs/{run_id}/answers", data={"answer_0": "Software", "answer_1": "Austin"})
    assert "Hiring outlook" in r.text
    assert "Software" in r.text and "Austin" in r.text      # answers shown in run notes

    # A second submit for the same pause is ignored, not re-run.
    again = client.post(f"/runs/{run_id}/answers", data={"answer_0": "x"})
    assert again.status_code == 200


def test_unknown_run_is_404(client):
    assert client.get("/runs/nope").status_code == 404
    assert client.get("/api/runs/nope").status_code == 404


def test_graph_exception_shows_error_page(client, jobs, monkeypatch):
    from scout import nodes
    monkeypatch.setattr(nodes, "compute", lambda state: 1 / 0)
    # compute is bound at graph build time, so build a fresh manager after patching
    client.app.state.manager = RunManager()
    r = client.post("/runs", data={"role": "Data Analyst", "location": "Bangalore"})
    assert r.status_code == 500 and "ZeroDivisionError" in r.text
