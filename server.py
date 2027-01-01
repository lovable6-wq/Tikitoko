from pathlib import Path
from fastapi import FastAPI
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel
import main

app = FastAPI(title="TikTok Farm Web")
CURRENT = {"job": None}


class CreateReq(BaseModel):
    count: int = 1
    force: bool = False


class EngageReq(BaseModel):
    url: str
    action: str = "like"
    limit: int = 20


class ProbeReq(BaseModel):
    solver: str = "tiktok_rotate"
    url: str


class ViewsReq(BaseModel):
    url: str
    target: int = 100
    workers: int = 100


class ProbeViewsReq(BaseModel):
    url: str


@app.get("/", response_class=HTMLResponse)
def index():
    return Path("index.html").read_text(encoding="utf-8")


@app.get("/api/solvers")
def api_solvers():
    return main.get_available_solvers()


@app.post("/api/create")
def api_create(req: CreateReq):
    job = CURRENT["job"]
    if job and not job.finished:
        if req.force:
            job.stop.set()
            for _ in range(30):
                if job.finished:
                    break
                time.sleep(0.1)
        if not job.finished:
            return JSONResponse(
                {"error": "job en curso", "hint": "activa force o llamá /api/reset"},
                status_code=409,
            )
    job = main.start_farm_job("create", {"count": req.count})
    CURRENT["job"] = job
    return {"ok": True}


@app.post("/api/engage")
def api_engage(req: EngageReq):
    if CURRENT["job"] and not CURRENT["job"].finished:
        return JSONResponse({"error": "job en curso"}, status_code=409)
    if req.action not in ("like", "save", "share"):
        return JSONResponse({"error": "action invalida"}, status_code=400)
    job = main.start_farm_job("engage", {"url": req.url, "action": req.action, "limit": req.limit})
    CURRENT["job"] = job
    return {"ok": True}


@app.post("/api/probe-solver")
def api_probe_solver(req: ProbeReq):
    return main.probe_solver(req.solver, req.url)


@app.post("/api/views")
def api_views(req: ViewsReq):
    if CURRENT["job"] and not CURRENT["job"].finished:
        return JSONResponse({"error": "job en curso"}, status_code=409)
    try:
        vid = main.resolve_video_id(req.url)
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    job = main.start_farm_job("views", {
        "vid": vid,
        "target": max(1, req.target),
        "workers": max(1, min(1000, req.workers)),
        "delta_field": "play_delta",
    })
    CURRENT["job"] = job
    return {"ok": True, "vid": vid}


@app.post("/api/probe-views")
def api_probe_views(req: ProbeViewsReq):
    try:
        vid = main.resolve_video_id(req.url)
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    return main.probe_request(vid, "play_delta")


@app.post("/api/reset")
def api_reset():
    job = CURRENT["job"]
    if job:
        job.stop.set()
    CURRENT["job"] = None
    return {"ok": True}


@app.get("/api/status")
def api_status():
    job = CURRENT["job"]
    if not job:
        return {"active": False, "accounts": len(main.load_accounts())}
    snap = job.snapshot()
    snap["active"] = not job.finished
    return snap


@app.post("/api/stop")
def api_stop():
    job = CURRENT["job"]
    if job and not job.finished:
        job.stop.set()
        return {"ok": True}
    return {"ok": False}


@app.get("/api/health")
def health():
    return {"ok": True, "accounts": len(main.load_accounts())}
