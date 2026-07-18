"""
services/orchestrator/main.py
──────────────────────────────
NeuroSales PRO v4 — Agent Orchestrator :8001

Flow:
  Gateway POST /agents/run  → Celery task queued → job_id returned
  Celery worker             → runs pipeline → publishes progress to Redis
  Gateway GET  /agents/stream/{job_id} → SSE forwarded to WS
"""

import asyncio
import json
import logging
import os
import uuid
from datetime import datetime, timezone
from typing import Any, AsyncGenerator, Dict, Optional

import redis.asyncio as aioredis
from celery import Celery
from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("NeuroSales.Orchestrator")

REDIS_URL     = os.getenv("REDIS_URL",     "redis://localhost:6379/0")
CELERY_BROKER = os.getenv("CELERY_BROKER", REDIS_URL)
CELERY_BACKEND= os.getenv("CELERY_BACKEND",REDIS_URL)
GRAPH_URL     = os.getenv("GRAPH_URL",     "http://graph:8003")

JOB_TTL      = 60 * 60 * 4
PROGRESS_TTL = 60 * 60 * 2

celery_app = Celery("neurosales", broker=CELERY_BROKER, backend=CELERY_BACKEND)
celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    timezone="UTC",
    enable_utc=True,
    task_track_started=True,
    task_acks_late=True,
    worker_prefetch_multiplier=1,
    result_expires=JOB_TTL,
)

app = FastAPI(title="NeuroSales PRO v4 — Agent Orchestrator", version="4.0.0", docs_url="/docs")

redis_client: Optional[aioredis.Redis] = None


@app.on_event("startup")
async def startup():
    global redis_client
    redis_client = aioredis.from_url(REDIS_URL, decode_responses=True)
    logger.info("Orchestrator started")


@app.on_event("shutdown")
async def shutdown():
    if redis_client:
        await redis_client.aclose()


class RunRequest(BaseModel):
    domain:               str
    max_iterations:       int   = 3
    confidence_threshold: float = 0.72
    mode:                 str   = "full"
    crm_history:          Optional[Dict] = None


def key_status(job_id):   return f"job:{job_id}:status"
def key_stream(job_id):   return f"job:{job_id}:stream"
def key_result(job_id):   return f"job:{job_id}:result"


def publish_progress(job_id, phase, progress, message, data=None, r=None):
    import redis as sync_redis
    _r = r or sync_redis.from_url(REDIS_URL, decode_responses=True)
    event = json.dumps({
        "type": "progress", "job_id": job_id, "phase": phase,
        "progress": progress, "message": message,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "data": data or {},
    })
    _r.rpush(key_stream(job_id), event)
    _r.expire(key_stream(job_id), PROGRESS_TTL)
    _r.hset(key_status(job_id), mapping={
        "status": "running", "progress": progress,
        "phase": phase, "updated_at": datetime.now(timezone.utc).isoformat(),
    })


def publish_complete(job_id, result, r=None):
    import redis as sync_redis
    _r = r or sync_redis.from_url(REDIS_URL, decode_responses=True)
    _r.rpush(key_stream(job_id), json.dumps({
        "type": "complete", "job_id": job_id, "progress": 100,
        "timestamp": datetime.now(timezone.utc).isoformat(), "result": result,
    }))
    _r.expire(key_stream(job_id), PROGRESS_TTL)
    _r.hset(key_status(job_id), mapping={
        "status": "complete", "progress": 100,
        "phase": "done", "updated_at": datetime.now(timezone.utc).isoformat(),
    })
    _r.set(key_result(job_id), json.dumps(result, default=str), ex=JOB_TTL)


def publish_error(job_id, error, r=None):
    import redis as sync_redis
    _r = r or sync_redis.from_url(REDIS_URL, decode_responses=True)
    _r.rpush(key_stream(job_id), json.dumps({
        "type": "error", "job_id": job_id, "error": error,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }))
    _r.expire(key_stream(job_id), PROGRESS_TTL)
    _r.hset(key_status(job_id), mapping={
        "status": "failed", "progress": 0,
        "phase": "error", "updated_at": datetime.now(timezone.utc).isoformat(),
        "error": error,
    })


# ════════════════════════════════════════════════════════════════════
# CELERY TASK
# ════════════════════════════════════════════════════════════════════

@celery_app.task(name="neurosales.run_pipeline", bind=True, max_retries=1)
def run_pipeline_task(self, job_id, domain, mode, max_iterations,
                      confidence_threshold, crm_history):
    import redis as sync_redis
    # nest_asyncio lets the Celery thread run an event loop even when
    # agents internally call loop.run_in_executor (which needs a running loop).
    import nest_asyncio
    nest_asyncio.apply()

    r = sync_redis.from_url(REDIS_URL, decode_responses=True)

    try:
        logger.info(f"[{job_id}] Starting pipeline for {domain} mode={mode}")
        publish_progress(job_id, "init", 2, f"Initialising pipeline for {domain}", r=r)

        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)

        try:
            if mode == "full":
                publish_progress(job_id, "research", 10, "Phase 1 — collecting data from web...", r=r)
                result = loop.run_until_complete(
                    _run_full_pipeline(job_id, domain, max_iterations,
                                       confidence_threshold, crm_history, r)
                )
            else:
                publish_progress(job_id, "research", 10, "Research-only mode...", r=r)
                result = loop.run_until_complete(
                    _run_research_only(job_id, domain, max_iterations,
                                       confidence_threshold, r)
                )

            publish_complete(job_id, _trim_result(result), r=r)
            logger.info(f"[{job_id}] Pipeline complete")

        finally:
            loop.close()

    except Exception as exc:
        logger.error(f"[{job_id}] Pipeline failed: {exc}", exc_info=True)
        publish_error(job_id, str(exc), r=r)
        if self.request.retries < 1:
            raise self.retry(exc=exc, countdown=5)
        raise


async def _run_full_pipeline(job_id, domain, max_iterations,
                              confidence_threshold, crm_history, r) -> Dict:
    """Run Research → Strategy → Copywriter → Orchestration → Graph ingest."""
    from neurosales.schemas.models import ResearchInput
    from neurosales.agents.orchestration import run_full_pipeline_with_orchestration

    milestones = [
        (18, "research",      "Scraping company website..."),
        (30, "research",      "Intelligence agents running (iteration 1)..."),
        (44, "research",      "Gap-filling with targeted searches..."),
        (57, "research",      "Evaluating confidence scores..."),
        (65, "strategy",      "Strategy agent analysing opportunities..."),
        (75, "copywriter",    "Copywriter generating outreach copy..."),
        (85, "copywriter",    "Critic reviewing copy quality..."),
        (92, "orchestration", "Orchestration agent scheduling sends..."),
        (96, "graph",         "Writing results to knowledge graph..."),
    ]

    async def _emit():
        for pct, phase, msg in milestones:
            await asyncio.sleep(10)
            publish_progress(job_id, phase, pct, msg, r=r)

    milestone_task = asyncio.create_task(_emit())
    try:
        config = ResearchInput(
            target_domain=domain,
            max_iterations=max_iterations,
            confidence_threshold=confidence_threshold,
        )
        pipeline_result = await run_full_pipeline_with_orchestration(config, crm_history)
    finally:
        milestone_task.cancel()
        try:
            await milestone_task
        except asyncio.CancelledError:
            pass

    prospect = pipeline_result["prospect_intelligence"]

    # ── FIX: explicitly POST to graph/ingest after pipeline ──────────
    # orchestration.py already does this, but we do it here too as a
    # safety net in case the internal call failed (e.g. network hiccup).
    publish_progress(job_id, "graph", 97, "Syncing to knowledge graph...", r=r)
    await _ingest_to_graph(prospect, pipeline_result.get("strategy", {}))

    return {
        "prospect_intelligence": prospect.model_dump(mode="json"),
        "orchestration_output":  pipeline_result["orchestration_output"].model_dump(mode="json"),
        "strategy":              pipeline_result.get("strategy", {}),
        "outreach_drafts":       pipeline_result.get("outreach_drafts", {}),
        "mode":                  "full",
    }


async def _run_research_only(job_id, domain, max_iterations,
                              confidence_threshold, r) -> Dict:
    from neurosales.schemas.models import ResearchInput
    from neurosales.agents.research import run_research_agent

    config = ResearchInput(
        target_domain=domain,
        max_iterations=max_iterations,
        confidence_threshold=confidence_threshold,
    )
    prospect = await run_research_agent(config)
    publish_progress(job_id, "graph", 95, "Syncing to knowledge graph...", r=r)
    await _ingest_to_graph(prospect, {})
    return {"prospect_intelligence": prospect.model_dump(mode="json"), "mode": "research"}


async def _ingest_to_graph(prospect: Any, strategy: Dict):
    """POST the prospect intelligence to the graph service."""
    import httpx

    try:
        payload = {
            "domain":              prospect.target_domain,
            "company_profile":     prospect.company.model_dump() if hasattr(prospect.company, "model_dump") else dict(prospect.company),
            "pain_points":         [p.model_dump() if hasattr(p, "model_dump") else dict(p) for p in (prospect.pain_points or [])],
            "decision_makers":     [d.model_dump() if hasattr(d, "model_dump") else dict(d) for d in (prospect.decision_makers or [])],
            "growth_signals":      [g.model_dump() if hasattr(g, "model_dump") else dict(g) for g in (prospect.growth_signals or [])],
            "recent_news":         [n.model_dump() if hasattr(n, "model_dump") else dict(n) for n in (prospect.recent_news or [])],
            "sales_opportunities": [s.model_dump() if hasattr(s, "model_dump") else dict(s) for s in (prospect.sales_opportunities or [])],
            "strategy":            strategy,
        }
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(f"{GRAPH_URL}/graph/ingest", json=payload)
            if resp.status_code == 200:
                ingested = resp.json().get("ingested", {})
                logger.info(
                    f"Graph ingest OK — persons={ingested.get('persons_created', 0)} "
                    f"intents={ingested.get('intents_created', 0)} "
                    f"intent_score={ingested.get('intent_score', 0):.2f}"
                )
            else:
                logger.warning(f"Graph ingest returned HTTP {resp.status_code}")
    except Exception as e:
        logger.warning(f"Graph ingest failed (non-fatal): {e}")


def _trim_result(result: Dict) -> Dict:
    pi = result.get("prospect_intelligence", {})
    return {
        "company":               pi.get("company", {}),
        "confidence_scores":     pi.get("confidence_scores", {}),
        "pain_points":           pi.get("pain_points", [])[:5],
        "decision_makers":       pi.get("decision_makers", [])[:4],
        "sales_opportunities":   pi.get("sales_opportunities", [])[:4],
        "tech_stack":            pi.get("tech_stack", [])[:10],
        "growth_signals":        pi.get("growth_signals", [])[:5],
        "outreach_drafts":       result.get("outreach_drafts", {}),
        "strategy":              result.get("strategy", {}),
        "orchestration_output":  result.get("orchestration_output", {}),
        "research_duration_sec": pi.get("research_duration_sec", 0),
        "total_sources_examined":pi.get("total_sources_examined", 0),
        "total_iterations":      pi.get("total_iterations", 0),
        "mode":                  result.get("mode", "full"),
    }


# ════════════════════════════════════════════════════════════════════
# REST ENDPOINTS
# ════════════════════════════════════════════════════════════════════

@app.get("/health", tags=["System"])
async def health():
    try:
        await redis_client.ping()
        redis_ok = True
    except Exception:
        redis_ok = False
    return {
        "status":    "ok" if redis_ok else "degraded",
        "redis":     "ok" if redis_ok else "unreachable",
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


@app.post("/agents/run", tags=["Agents"])
async def run_agents(body: RunRequest):
    job_id = str(uuid.uuid4())
    now    = datetime.now(timezone.utc).isoformat()
    await redis_client.hset(key_status(job_id), mapping={
        "status": "queued", "progress": 0, "phase": "queued",
        "created_at": now, "updated_at": now,
        "domain": body.domain, "mode": body.mode,
    })
    await redis_client.expire(key_status(job_id), JOB_TTL)
    run_pipeline_task.apply_async(
        kwargs={
            "job_id":               job_id,
            "domain":               body.domain,
            "mode":                 body.mode,
            "max_iterations":       body.max_iterations,
            "confidence_threshold": body.confidence_threshold,
            "crm_history":          body.crm_history or {},
        },
        task_id=job_id,
    )
    logger.info(f"Queued job {job_id} for {body.domain}")
    return {
        "job_id": job_id, "status": "queued",
        "domain": body.domain, "mode": body.mode,
        "created_at": now,
        "stream_url": f"/agents/stream/{job_id}",
        "ws_url":     f"ws://localhost:8000/ws/{job_id}",
    }


@app.get("/agents/status/{job_id}", tags=["Agents"])
async def get_status(job_id: str):
    raw = await redis_client.hgetall(key_status(job_id))
    if not raw:
        raise HTTPException(status_code=404, detail=f"Job {job_id} not found")
    result = None
    if raw.get("status") == "complete":
        raw_result = await redis_client.get(key_result(job_id))
        if raw_result:
            try:
                result = json.loads(raw_result)
            except Exception:
                pass
    return {
        "job_id":    job_id,
        "status":    raw.get("status", "unknown"),
        "progress":  int(raw.get("progress", 0)),
        "phase":     raw.get("phase", ""),
        "domain":    raw.get("domain", ""),
        "mode":      raw.get("mode", ""),
        "created_at":raw.get("created_at", ""),
        "updated_at":raw.get("updated_at", ""),
        "error":     raw.get("error"),
        "result":    result,
    }


@app.delete("/agents/cancel/{job_id}", tags=["Agents"])
async def cancel_job(job_id: str):
    celery_app.control.revoke(job_id, terminate=True)
    await redis_client.hset(key_status(job_id), mapping={
        "status": "cancelled", "updated_at": datetime.now(timezone.utc).isoformat(),
    })
    await redis_client.rpush(key_stream(job_id), json.dumps({"type": "cancelled", "job_id": job_id}))
    return {"job_id": job_id, "status": "cancelled"}


@app.get("/agents/stream/{job_id}", tags=["Agents"])
async def stream_progress(job_id: str):
    raw = await redis_client.hgetall(key_status(job_id))
    if not raw:
        raise HTTPException(status_code=404, detail=f"Job {job_id} not found")

    async def event_generator() -> AsyncGenerator[str, None]:
        cursor = 0
        for _ in range(300):   # 300 * 1.5s = 7.5 min max
            events = await redis_client.lrange(key_stream(job_id), cursor, -1)
            for raw_event in events:
                cursor += 1
                yield f"data: {raw_event}\n\n"
                try:
                    ev = json.loads(raw_event)
                    if ev.get("type") in ("complete", "error", "cancelled"):
                        return
                except Exception:
                    pass
            status_val = await redis_client.hget(key_status(job_id), "status")
            if status_val in ("complete", "failed", "cancelled"):
                yield f"data: {json.dumps({'type': status_val, 'job_id': job_id})}\n\n"
                return
            await asyncio.sleep(1.5)
        yield f"data: {json.dumps({'type': 'timeout', 'job_id': job_id})}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.get("/agents/jobs", tags=["Agents"])
async def list_jobs():
    keys = await redis_client.keys("job:*:status")
    jobs = []
    for k in keys[:50]:
        raw = await redis_client.hgetall(k)
        if raw:
            job_id = k.split(":")[1]
            jobs.append({
                "job_id":   job_id,
                "status":   raw.get("status"),
                "domain":   raw.get("domain"),
                "progress": int(raw.get("progress", 0)),
                "phase":    raw.get("phase"),
            })
    return {"jobs": sorted(jobs, key=lambda x: x.get("job_id", ""), reverse=True)}
