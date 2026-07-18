"""
services/prospect_api/main.py
──────────────────────────────
NeuroSales — Prospect Intelligence API :8006

Standalone FastAPI service exposing the Prospect Intelligence Agent.
Connects to the main gateway via service discovery.
Supports sync, async-job, and batch research endpoints.
"""

from __future__ import annotations

import asyncio
import logging
import os
import sys
from datetime import datetime
from uuid import uuid4

# Make the neurosales package importable
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from fastapi import Body
from fastapi import BackgroundTasks, FastAPI, HTTPException, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from neurosales.agents.prospect_agent.pipeline import run_prospect_agent
from neurosales.agents.prospect_agent.schemas import ProspectRequest, ProspectProfile

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("NeuroSales.ProspectAPI")

# ── App ────────────────────────────────────────────────────────────────────

app = FastAPI(
    title="NeuroSales — Prospect Intelligence API",
    description="AI-powered B2B prospect research pipeline. "
                "Scrapes, analyses, and structures company intelligence.",
    version="1.0.0",
    docs_url="/docs",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# ── In-memory job store (use Redis in production) ──────────────────────────
_jobs: dict[str, dict] = {}


# ── Routes ─────────────────────────────────────────────────────────────────

@app.get("/health")
async def health():
    return {"status": "ok", "service": "prospect_intelligence", "version": "1.0.0"}


    
@app.post("/research", response_model=ProspectProfile, status_code=200,
          summary="Synchronous prospect research")
async def research_sync(req: ProspectRequest = Body(...)) -> ProspectProfile:
    """
    Execute the full Prospect Intelligence pipeline synchronously.
    Returns a structured profile within 30-120 seconds.
    """
    logger.info(f"research_sync company={req.company_name}")
    try:
        return await run_prospect_agent(req)
    except asyncio.TimeoutError:
        raise HTTPException(status_code=504, detail="Pipeline timed out")
    except Exception as exc:
        logger.error(f"research_error: {exc}")
        raise HTTPException(status_code=500, detail=str(exc)[:300])


@app.post("/research/async", status_code=202,
          summary="Async research — returns job_id to poll")
async def research_async(req: ProspectRequest,
                         bg: BackgroundTasks) -> dict:
    job_id = str(uuid4())
    _jobs[job_id] = {
        "job_id": job_id, "status": "queued",
        "company": req.company_name,
        "submitted_at": datetime.utcnow().isoformat(),
        "result": None, "error": None,
    }
    bg.add_task(_run_job, job_id, req)
    return {"job_id": job_id, "status": "queued",
            "poll_url": f"/research/jobs/{job_id}"}


@app.get("/research/jobs/{job_id}", summary="Poll async job status")
async def get_job(job_id: str) -> dict:
    if job_id not in _jobs:
        raise HTTPException(status_code=404, detail="Job not found")
    return _jobs[job_id]


@app.post("/research/batch", status_code=202,
          summary="Batch research — up to 5 companies")
async def research_batch(reqs: list[ProspectRequest],
                         bg: BackgroundTasks) -> dict:
    if len(reqs) > 5:
        raise HTTPException(status_code=400, detail="Batch limit is 5 companies")
    job_ids = []
    for req in reqs:
        jid = str(uuid4())
        _jobs[jid] = {"job_id": jid, "status": "queued",
                      "company": req.company_name,
                      "submitted_at": datetime.utcnow().isoformat(),
                      "result": None, "error": None}
        bg.add_task(_run_job, jid, req)
        job_ids.append(jid)
    return {"batch_size": len(reqs), "job_ids": job_ids}


async def _run_job(job_id: str, req: ProspectRequest) -> None:
    _jobs[job_id]["status"] = "running"
    _jobs[job_id]["started_at"] = datetime.utcnow().isoformat()
    try:
        profile = await run_prospect_agent(req)
        _jobs[job_id].update({
            "status": "complete",
            "completed_at": datetime.utcnow().isoformat(),
            "result": profile.model_dump(mode="json"),
        })
    except Exception as exc:
        _jobs[job_id].update({
            "status": "failed",
            "completed_at": datetime.utcnow().isoformat(),
            "error": str(exc)[:400],
        })


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=8006, reload=True)
