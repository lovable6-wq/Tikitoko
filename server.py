
class ViewsReq(BaseModel):
    url: str
    target: int = 100
    workers: int = 100

class ProbeViewsReq(BaseModel):
    url: str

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
