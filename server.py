from fastapi import FastAPI
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel
from pathlib import Path
import main

app = FastAPI(title="TikTok Farm Web")
CURRENT = {"job": None}

class CreateReq(BaseModel):
    count: int = 1

class EngageReq(BaseModel):
    url: str
    action: str = "like"
    limit: int = 20

class ProbeReq(BaseModel):
    solver: str = "tiktok_rotate"
    url: str

@app.get("/", response_class=HTMLResponse)
def index():
    html = Path("index.html").read_text(encoding="utf-8")
    # Inyectar opciones de solvers dinámicamente sin modificar el archivo en disco
    solvers = main.get_available_solvers()
    options = "\n".join(
        f'<option value="{s["name"]}">{s["label"]}</option>' for s in solvers
    )
    # Reemplazar el <select id="probeSolver"> existente
    import re
    html = re.sub(
        r'<select id="probeSolver">.*?</select>',
        f'<select id="probeSolver">\n{options}\n</select>',
        html, flags=re.DOTALL
    )
    return html

@app.get("/api/solvers")
def api_solvers():
    return main.get_available_solvers()

@app.post("/api/create")
def api_create(req: CreateReq):
    if CURRENT["job"] and not CURRENT["job"].finished:
        return JSONResponse({"error": "job en curso"}, status_code=409)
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
    result = main.probe_solver(req.solver, req.url)
    return result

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
