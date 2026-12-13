"""FastAPI routes with the offline fakes. TestClient runs background tasks before returning."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from scout.web.app import create_app
from scout.web.runs import RunManager


@pytest.fixture
def client(fake_llm, jobs, tmp_path):
    with TestClient(create_app(RunManager(db_path=tmp_path / "scout.db"))) as c:
        yield c


def _approve(client, r):
    """Submit the plan-approval form unchanged, as a user who agrees with the plan would."""
    run_id = str(r.url).rstrip("/").rsplit("/", 1)[-1]
    assert "Check the search plan" in r.text
    plan = client.app.state.manager.pending(run_id)["plan"]
    form = {**plan, "title_variants": ", ".join(plan["title_variants"])}
    form.pop("title_only")
    if plan["title_only"]:
        form["title_only"] = "on"
    return client.post(f"/runs/{run_id}/plan", data=form)


def test_index_renders(client):
    r = client.get("/")
    assert r.status_code == 200 and "Scout the market" in r.text


def test_missing_fields_rejected(client):
    r = client.post("/runs", data={"role": "", "location": "Bangalore"})
    assert r.status_code == 400 and "both a role and a location" in r.text


def test_clear_request_renders_brief(client):
    r = _approve(client, client.post("/runs", data={"role": "Data Analyst", "location": "Bangalore"}))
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

    r = _approve(client, client.post(f"/runs/{run_id}/answers", data={"answer_0": "Software", "answer_1": "Austin"}))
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
    client.app.state.manager = RunManager(db_path=":memory:")
    r = _approve(client, client.post("/runs", data={"role": "Data Analyst", "location": "Bangalore"}))
    assert r.status_code == 500 and "ZeroDivisionError" in r.text


def test_stages_mark_done_active_and_hide_untaken_branches():
    from scout.web.runs import Run
    run = Run(id="x", request={}, steps=["intake", "assess_clarity", "clarify", "assess_clarity", "plan_search"])
    states = {s["label"]: s["state"] for s in run.stages}
    assert states["Received your answers"] == "done"            # clarify branch taken: shown
    assert "Too few postings: broadened the search" not in states  # broaden not taken: hidden
    assert states["You approved the search plan"] == "active"       # the next node to run
    run.status = "done"
    assert "active" not in {s["state"] for s in run.stages}


def test_history_is_per_browser_and_survives_restart(fake_llm, jobs, tmp_path):
    db = tmp_path / "scout.db"
    with TestClient(create_app(RunManager(db_path=db))) as alice, TestClient(create_app(alice.app.state.manager)) as bob:
        r = _approve(alice, alice.post("/runs", data={"role": "Data Analyst", "location": "Bangalore"}))
        run_id = str(r.url).rstrip("/").rsplit("/", 1)[-1]
        assert alice.cookies.get("scout_uid") and alice.cookies.get("scout_uid") != bob.get("/").cookies.get("scout_uid")
        assert run_id in alice.get("/history").text
        assert run_id not in bob.get("/history").text          # another browser sees only its own runs
        cookie = alice.cookies.get("scout_uid")

    # "Restart": a new manager on the same file still has the run, its summary and the full brief.
    with TestClient(create_app(RunManager(db_path=db)), cookies={"scout_uid": cookie}) as again:
        page = again.get("/history").text
        assert run_id in page and "Competitive" in page
        assert again.get(f"/runs/{run_id}/brief.json").json()["role"] == "Data Analyst"


def test_run_interrupted_by_restart_is_marked_failed(tmp_path):
    db = tmp_path / "scout.db"
    first = RunManager(graph=object(), db_path=db)
    run = first.create({"role": "x", "location": "y"}, owner="o" * 22)   # left "running"
    second = RunManager(graph=object(), db_path=db)
    assert second.get(run.id).status == "error" and "restarted" in second.get(run.id).error


def test_llm_cache_round_trip(tmp_path):
    from langchain_core.messages import AIMessage
    from langchain_core.outputs import ChatGeneration
    from scout.llm import DiskLLMCache
    cache = DiskLLMCache(tmp_path)
    assert cache.lookup("prompt", "model") is None
    tool_call = {"name": "search_jobs", "args": {"title": "x"}, "id": "c1", "type": "tool_call"}
    cache.update("prompt", "model", [ChatGeneration(message=AIMessage(content="", tool_calls=[tool_call]))])
    hit = cache.lookup("prompt", "model")
    assert hit[0].message.tool_calls == [tool_call]
    assert cache.lookup("prompt", "other-model") is None     # keyed by model too


def test_plan_edit_in_web_form_is_shown_again(client):
    r = client.post("/runs", data={"role": "Data Analyst", "location": "Bangalore"})
    run_id = str(r.url).rstrip("/").rsplit("/", 1)[-1]
    plan = client.app.state.manager.pending(run_id)["plan"]
    r = client.post(f"/runs/{run_id}/plan", data={**plan, "title_variants": "Data Analyst", "location": "Pune",
                                                   "title_only": "on"})
    assert "Check the search plan" in r.text and 'value="Pune"' in r.text and "changes were applied" in r.text
    # A stale clarifying-answers form must not resume the plan pause.
    client.post(f"/runs/{run_id}/answers", data={"answer_0": "x"})
    assert client.get(f"/api/runs/{run_id}").json()["status"] == "paused"
