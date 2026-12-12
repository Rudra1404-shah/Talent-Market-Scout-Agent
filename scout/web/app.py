"""FastAPI app: HTML pages rendered from Jinja2 templates, plus a small JSON API.

    uvicorn scout.web.app:app --reload        (or: python -m scout.web)

Pages
    GET  /                      request form and recent runs
    POST /runs                  start a run, redirect to its page
    GET  /runs/{id}             progress, the clarifying questions, the brief, or the error
    POST /runs/{id}/answers     answer the questions; the paused graph resumes
    GET  /runs/{id}/brief.json  download the brief
    GET  /runs/{id}/brief.md    download the brief as Markdown
JSON
    GET  /api/runs/{id}         run status (used by the progress page to poll)
    GET  /healthz
"""

from __future__ import annotations

from pathlib import Path

from fastapi import BackgroundTasks, FastAPI, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from .runs import RunManager

HERE = Path(__file__).parent
WORK_MODES = ["", "remote", "hybrid", "on-site"]


def create_app(manager: RunManager | None = None) -> FastAPI:
    app = FastAPI(title="Talent Market Scout")
    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
    templates = Jinja2Templates(directory=HERE / "templates")
    app.state.manager = manager

    def runs() -> RunManager:
        if app.state.manager is None:        # build lazily so importing the app needs no keys
            app.state.manager = RunManager()
        return app.state.manager

    def not_found(request: Request) -> HTMLResponse:
        return templates.TemplateResponse(request, "error.html",
                                          {"title": "Run not found",
                                           "message": "This run does not exist. Runs are kept in memory, "
                                                      "so they disappear when the server restarts."},
                                          status_code=404)

    # ------------------------------------------------------------------ pages

    @app.get("/", response_class=HTMLResponse)
    def index(request: Request):
        return templates.TemplateResponse(request, "index.html",
                                          {"recent": runs().recent(), "work_modes": WORK_MODES, "form": {}})

    @app.post("/runs")
    def start_run(request: Request, background: BackgroundTasks,
                  role: str = Form(""), location: str = Form(""), seniority: str = Form(""),
                  work_mode: str = Form(""), currency: str = Form("")):
        form = {"role": role.strip(), "location": location.strip(), "seniority": seniority.strip(),
                "work_mode": work_mode if work_mode in WORK_MODES else "", "currency": currency.strip().upper()}
        if not form["role"] or not form["location"]:
            return templates.TemplateResponse(
                request, "index.html",
                {"recent": runs().recent(), "work_modes": WORK_MODES, "form": form,
                 "error": "Please enter both a role and a location."}, status_code=400)
        run = runs().create({k: v for k, v in form.items() if v})
        background.add_task(runs().start, run.id)
        return RedirectResponse(f"/runs/{run.id}", status_code=303)

    @app.get("/runs/{run_id}", response_class=HTMLResponse)
    def show_run(request: Request, run_id: str):
        run = runs().get(run_id)
        if not run:
            return not_found(request)
        ctx = {"run": run}
        if run.status == "done":
            ctx.update(runs().result(run_id))
            return templates.TemplateResponse(request, "brief.html", ctx)
        if run.status == "paused":
            return templates.TemplateResponse(request, "questions.html", ctx)
        if run.status == "error":
            return templates.TemplateResponse(request, "error.html",
                                              {"run": run, "title": "The run failed", "message": run.error},
                                              status_code=500)
        return templates.TemplateResponse(request, "progress.html", ctx)

    @app.post("/runs/{run_id}/answers")
    async def answer(request: Request, run_id: str, background: BackgroundTasks):
        run = runs().get(run_id)
        if not run:
            return not_found(request)
        form = await request.form()
        answers = {q: str(form.get(f"answer_{i}", "")).strip() for i, q in enumerate(run.questions)}
        if runs().submit_answers(run_id, answers):   # ignore double submits
            background.add_task(runs().resume, run_id, answers)
        return RedirectResponse(f"/runs/{run_id}", status_code=303)

    @app.get("/runs/{run_id}/brief.json")
    def brief_json(request: Request, run_id: str):
        run = runs().get(run_id)
        if not run or run.status != "done":
            return JSONResponse({"error": "brief not available"}, status_code=404)
        return JSONResponse(runs().result(run_id)["brief"],
                            headers={"Content-Disposition": f'attachment; filename="brief-{run_id}.json"'})

    @app.get("/runs/{run_id}/brief.md")
    def brief_md(request: Request, run_id: str):
        run = runs().get(run_id)
        if not run or run.status != "done":
            return PlainTextResponse("brief not available", status_code=404)
        return PlainTextResponse(runs().result(run_id)["markdown"], media_type="text/markdown",
                                 headers={"Content-Disposition": f'attachment; filename="brief-{run_id}.md"'})

    # ------------------------------------------------------------------ JSON

    @app.get("/api/runs/{run_id}")
    def run_status(run_id: str):
        run = runs().get(run_id)
        if not run:
            return JSONResponse({"error": "not found"}, status_code=404)
        return {"id": run.id, "status": run.status, "steps": run.step_labels,
                "questions": run.questions, "error": run.error}

    @app.get("/healthz")
    def healthz():
        return {"ok": True}

    return app


app = create_app()
