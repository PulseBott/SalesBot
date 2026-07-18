"""
services/gateway/main.py
─────────────────────────
NeuroSales PRO v4 — API Gateway :8000

Responsibilities:
  - JWT authentication (issue + verify tokens)
  - Route all /api/v1/* requests to the right internal service
  - Rate limiting via SlowAPI
  - CORS handling
  - WebSocket upgrade → streams SSE from orchestrator to frontend
  - Health check endpoint
  - OpenAPI docs at /docs
"""

import asyncio
import json
import logging
import os
from datetime import datetime, timedelta, timezone
from typing import Annotated, Any, Dict, Optional

import httpx
from fastapi import (
    Depends,
    FastAPI,
    HTTPException,
    Request,
    WebSocket,
    WebSocketDisconnect,
    status,
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.security import OAuth2PasswordBearer, OAuth2PasswordRequestForm
from jose import JWTError, jwt
from passlib.context import CryptContext
from pydantic import BaseModel
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.util import get_remote_address

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("NeuroSales.Gateway")

# ── Config ────────────────────────────────────────────────────────────
SECRET_KEY        = os.getenv("JWT_SECRET_KEY", "change-me-in-production-use-a-long-random-string")
ALGORITHM         = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 60 * 24  # 24 hours

ORCHESTRATOR_URL  = os.getenv("ORCHESTRATOR_URL",  "http://localhost:8001")
RAG_URL           = os.getenv("RAG_URL",           "http://localhost:8002")
GRAPH_URL         = os.getenv("GRAPH_URL",         "http://localhost:8003")
OUTREACH_URL      = os.getenv("OUTREACH_URL",      "http://localhost:8004")
CRM_URL           = os.getenv("CRM_URL",           "http://localhost:8005")
PROSPECT_API_URL  = os.getenv("PROSPECT_API_URL",  "http://localhost:8006")

# ── Rate limiter ──────────────────────────────────────────────────────
limiter = Limiter(key_func=get_remote_address, default_limits=["100/minute"])

# ── FastAPI app ───────────────────────────────────────────────────────
app = FastAPI(
    title="NeuroSales PRO v4 — API Gateway",
    description="Central entry point for all NeuroSales services",
    version="4.0.0",
    docs_url="/docs",
    redoc_url="/redoc",
)

app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "http://localhost:3001", "*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ── Auth setup ────────────────────────────────────────────────────────
pwd_context   = CryptContext(schemes=["bcrypt"], deprecated="auto")
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/auth/token")

# In production replace with PostgreSQL user table
FAKE_USERS_DB: Dict[str, Dict] = {
    "admin": {
        "username": "admin",
        "hashed_password": pwd_context.hash("neurosales2025"),
        "email": "admin@neurosales.ai",
        "role": "admin",
    }
}


# ── Pydantic models ───────────────────────────────────────────────────

class Token(BaseModel):
    access_token: str
    token_type:   str
    expires_in:   int


class TokenData(BaseModel):
    username: Optional[str] = None
    role:     Optional[str] = None


class User(BaseModel):
    username: str
    email:    str
    role:     str


class ResearchRequest(BaseModel):
    domain:               str
    max_iterations:       int   = 3
    confidence_threshold: float = 0.72
    mode:                 str   = "full"  # "research" | "full"


class CampaignCreate(BaseModel):
    name:         str
    target_domain: str
    crm_history:  Optional[Dict] = None


class WebSocketMessage(BaseModel):
    type:    str
    payload: Any


# ── JWT helpers ───────────────────────────────────────────────────────

def verify_password(plain: str, hashed: str) -> bool:
    return pwd_context.verify(plain, hashed)


def get_user(username: str) -> Optional[Dict]:
    return FAKE_USERS_DB.get(username)


def authenticate_user(username: str, password: str) -> Optional[Dict]:
    user = get_user(username)
    if not user or not verify_password(password, user["hashed_password"]):
        return None
    return user


def create_access_token(data: dict, expires_delta: Optional[timedelta] = None) -> str:
    to_encode = data.copy()
    expire    = datetime.now(timezone.utc) + (expires_delta or timedelta(minutes=15))
    to_encode.update({"exp": expire})
    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)


async def get_current_user(token: Annotated[str, Depends(oauth2_scheme)]) -> User:
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    try:
        payload  = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        username = payload.get("sub")
        role     = payload.get("role", "user")
        if username is None:
            raise credentials_exception
        token_data = TokenData(username=username, role=role)
    except JWTError:
        raise credentials_exception
    user = get_user(token_data.username)
    if user is None:
        raise credentials_exception
    return User(username=user["username"], email=user["email"], role=user["role"])


# ── HTTP proxy helper ─────────────────────────────────────────────────

async def proxy(method: str, url: str, **kwargs) -> JSONResponse:
    """Forward a request to an internal service and return its response."""
    async with httpx.AsyncClient(timeout=120.0) as client:
        try:
            resp = await client.request(method, url, **kwargs)
            return JSONResponse(content=resp.json(), status_code=resp.status_code)
        except httpx.ConnectError:
            raise HTTPException(status_code=503, detail=f"Upstream service unavailable: {url}")
        except httpx.TimeoutException:
            raise HTTPException(status_code=504, detail="Upstream service timed out")


# ════════════════════════════════════════════════════════════════════
# ROUTES
# ════════════════════════════════════════════════════════════════════

# ── Health ────────────────────────────────────────────────────────────

@app.get("/health", tags=["System"])
async def health():
    """Gateway health check — also pings downstream services."""
    services = {}
    async with httpx.AsyncClient(timeout=3.0) as client:
        for name, url in {
            "orchestrator": ORCHESTRATOR_URL,
            "rag":          RAG_URL,
            "graph":        GRAPH_URL,
            "outreach":     OUTREACH_URL,
            "crm":          CRM_URL,
            "prospect_api":  PROSPECT_API_URL,
        }.items():
            try:
                r = await client.get(f"{url}/health")
                services[name] = "ok" if r.status_code == 200 else "degraded"
            except Exception:
                services[name] = "unreachable"
    return {
        "status":    "ok",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "services":  services,
        "version":   "4.0.0",
    }


# ── Auth ──────────────────────────────────────────────────────────────

@app.post("/auth/token", response_model=Token, tags=["Auth"])
@limiter.limit("10/minute")
async def login(request: Request, form_data: OAuth2PasswordRequestForm = Depends()):
    user = authenticate_user(form_data.username, form_data.password)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect username or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    expires    = timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    token      = create_access_token({"sub": user["username"], "role": user["role"]}, expires)
    return Token(
        access_token=token,
        token_type="bearer",
        expires_in=int(expires.total_seconds()),
    )


@app.get("/auth/me", response_model=User, tags=["Auth"])
async def read_current_user(current_user: Annotated[User, Depends(get_current_user)]):
    return current_user


# ── Research / Agent routes ───────────────────────────────────────────

@app.post("/api/v1/research", tags=["Research"])
@limiter.limit("20/minute")
async def run_research(
    request:      Request,
    body:         ResearchRequest,
    current_user: Annotated[User, Depends(get_current_user)],
):
    """
    Kick off a full research pipeline. Returns a job_id.
    Poll /api/v1/research/{job_id} or connect to /ws/{job_id} for live progress.
    """
    logger.info(f"[{current_user.username}] Research requested for {body.domain}")
    return await proxy(
        "POST",
        f"{ORCHESTRATOR_URL}/agents/run",
        json=body.model_dump(),
    )


@app.get("/api/v1/research/{job_id}", tags=["Research"])
async def get_research_status(
    job_id:       str,
    current_user: Annotated[User, Depends(get_current_user)],
):
    """Poll the status + result of a running or completed research job."""
    return await proxy("GET", f"{ORCHESTRATOR_URL}/agents/status/{job_id}")


@app.delete("/api/v1/research/{job_id}", tags=["Research"])
async def cancel_research(
    job_id:       str,
    current_user: Annotated[User, Depends(get_current_user)],
):
    return await proxy("DELETE", f"{ORCHESTRATOR_URL}/agents/cancel/{job_id}")


# ── Campaigns ─────────────────────────────────────────────────────────

@app.get("/api/v1/campaigns", tags=["Campaigns"])
async def list_campaigns(current_user: Annotated[User, Depends(get_current_user)]):
    """List all campaigns for the authenticated user. (Stub — wire to PG in Phase 3)"""
    return {"campaigns": [], "total": 0}


@app.post("/api/v1/campaigns", tags=["Campaigns"])
async def create_campaign(
    body:         CampaignCreate,
    current_user: Annotated[User, Depends(get_current_user)],
):
    """Create a campaign and trigger research for the target domain."""
    return await proxy(
        "POST",
        f"{ORCHESTRATOR_URL}/agents/run",
        json={
            "domain":      body.target_domain,
            "mode":        "full",
            "crm_history": body.crm_history or {},
        },
    )


# ── RAG passthrough ───────────────────────────────────────────────────

@app.post("/api/v1/rag/ingest", tags=["RAG"])
async def rag_ingest(request: Request, current_user: Annotated[User, Depends(get_current_user)]):
    body = await request.json()
    return await proxy("POST", f"{RAG_URL}/rag/ingest", json=body)


@app.post("/api/v1/rag/query", tags=["RAG"])
async def rag_query(request: Request, current_user: Annotated[User, Depends(get_current_user)]):
    body = await request.json()
    return await proxy("POST", f"{RAG_URL}/rag/query", json=body)


@app.post("/api/v1/rag/ask", tags=["RAG"])
async def rag_ask(request: Request, current_user: Annotated[User, Depends(get_current_user)]):
    """'Ask the Graph' — RAG + Neo4j grounded Q&A over an account."""
    body = await request.json()
    return await proxy("POST", f"{RAG_URL}/rag/ask", json=body)


# ── Outreach passthrough ──────────────────────────────────────────────

@app.post("/api/v1/outreach/send", tags=["Outreach"])
async def outreach_send(request: Request, current_user: Annotated[User, Depends(get_current_user)]):
    body = await request.json()
    return await proxy("POST", f"{OUTREACH_URL}/outreach/send", json=body)


@app.post("/api/v1/outreach/schedule", tags=["Outreach"])
async def outreach_schedule(request: Request, current_user: Annotated[User, Depends(get_current_user)]):
    body = await request.json()
    return await proxy("POST", f"{OUTREACH_URL}/outreach/schedule", json=body)


# Public webhook — no auth (SendGrid/Resend calls this directly)
@app.post("/api/v1/outreach/webhook", tags=["Outreach"])
async def outreach_webhook(request: Request):
    body = await request.json()
    return await proxy("POST", f"{OUTREACH_URL}/outreach/webhook", json=body)


# ── CRM passthrough ───────────────────────────────────────────────────

@app.get("/api/v1/crm/auth/{provider}", tags=["CRM"])
async def crm_auth(provider: str, current_user: Annotated[User, Depends(get_current_user)]):
    return await proxy("GET", f"{CRM_URL}/crm/auth/{provider}")


@app.get("/api/v1/crm/callback", tags=["CRM"])
async def crm_callback(request: Request):
    params = dict(request.query_params)
    return await proxy("GET", f"{CRM_URL}/crm/callback", params=params)




# ════════════════════════════════════════════════════════════════════
# PROSPECT INTELLIGENCE API — :8006
# ════════════════════════════════════════════════════════════════════

@app.post("/api/v1/prospects/research", tags=["Prospects"])
async def prospect_research(
    request: Request,
    current_user: Annotated[User, Depends(get_current_user)],
):
    """Full prospect intelligence pipeline — synchronous (waits ~30-90s)."""
    body = await request.json()
    return await proxy("POST", f"{PROSPECT_API_URL}/research", json=body)


@app.post("/api/v1/prospects/research/async", tags=["Prospects"])
async def prospect_research_async(
    request: Request,
    current_user: Annotated[User, Depends(get_current_user)],
):
    """Start async research job — returns job_id immediately."""
    body = await request.json()
    return await proxy("POST", f"{PROSPECT_API_URL}/research/async", json=body)


@app.get("/api/v1/prospects/research/jobs/{job_id}", tags=["Prospects"])
async def get_prospect_job(
    job_id: str,
    current_user: Annotated[User, Depends(get_current_user)],
):
    """Poll async research job status."""
    return await proxy("GET", f"{PROSPECT_API_URL}/research/jobs/{job_id}")


@app.post("/api/v1/prospects/research/batch", tags=["Prospects"])
async def prospect_batch_research(
    request: Request,
    current_user: Annotated[User, Depends(get_current_user)],
):
    """Batch research — up to 5 companies in parallel."""
    body = await request.json()
    return await proxy("POST", f"{PROSPECT_API_URL}/research/batch", json=body)


# ════════════════════════════════════════════════════════════════════
# GRAPH — additional routes
# ════════════════════════════════════════════════════════════════════

@app.post("/api/v1/graph/ingest", tags=["Graph"])
async def graph_bulk_ingest(
    request: Request,
    current_user: Annotated[User, Depends(get_current_user)],
):
    """Bulk-ingest a full prospect profile into the knowledge graph."""
    try:
        body = await request.json()
    except json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="Request body must be valid JSON")
    return await proxy("POST", f"{GRAPH_URL}/graph/ingest", json=body)


@app.get("/api/v1/graph/companies/top", tags=["Graph"])
async def graph_top_companies(
    limit: int = 10,
    current_user: Annotated[User, Depends(get_current_user)] = None,
):
    """Top companies ranked by buyer intent score."""
    return await proxy("GET", f"{GRAPH_URL}/graph/companies/top?limit={limit}")

@app.get("/api/v1/graph/company/{domain}", tags=["Graph"])
async def graph_company_detail(
    domain: str,
    current_user: Annotated[User, Depends(get_current_user)],
):
    """Full detail for a single company — persons, intents, campaigns."""
    return await proxy("GET", f"{GRAPH_URL}/graph/company/{domain}")

# ════════════════════════════════════════════════════════════════════
# CRM — additional routes
# ════════════════════════════════════════════════════════════════════

@app.post("/api/v1/crm/sync", tags=["CRM"])
async def crm_sync(
    request: Request,
    current_user: Annotated[User, Depends(get_current_user)],
):
    """Sync a prospect research result directly into CRM."""
    body = await request.json()
    return await proxy("POST", f"{CRM_URL}/crm/sync", json=body)


@app.get("/api/v1/crm/history/{domain}", tags=["CRM"])
async def crm_history(
    domain: str,
    current_user: Annotated[User, Depends(get_current_user)],
):
    """Pull full interaction history for a domain from CRM."""
    return await proxy("GET", f"{CRM_URL}/crm/history/{domain}")


@app.get("/api/v1/crm/contacts", tags=["CRM"])
async def crm_contacts(
    domain: str = "",
    status: str = "",
    current_user: Annotated[User, Depends(get_current_user)] = None,
):
    params = {}
    if domain: params["domain"] = domain
    if status: params["status"] = status
    return await proxy("GET", f"{CRM_URL}/crm/contacts", params=params)


@app.post("/api/v1/crm/contacts", tags=["CRM"])
async def crm_upsert_contact(
    request: Request,
    current_user: Annotated[User, Depends(get_current_user)],
):
    body = await request.json()
    return await proxy("POST", f"{CRM_URL}/crm/contacts", json=body)


@app.get("/api/v1/crm/deals", tags=["CRM"])
async def crm_deals(
    domain: str = "",
    current_user: Annotated[User, Depends(get_current_user)] = None,
):
    params = {"domain": domain} if domain else {}
    return await proxy("GET", f"{CRM_URL}/crm/deals", params=params)

# ════════════════════════════════════════════════════════════════════
# WEBSOCKET — real-time agent progress streaming
# ════════════════════════════════════════════════════════════════════

class ConnectionManager:
    def __init__(self):
        self.active: Dict[str, WebSocket] = {}

    async def connect(self, job_id: str, ws: WebSocket):
        await ws.accept()
        self.active[job_id] = ws
        logger.info(f"WebSocket connected: {job_id}")

    def disconnect(self, job_id: str):
        self.active.pop(job_id, None)
        logger.info(f"WebSocket disconnected: {job_id}")

    async def send(self, job_id: str, data: dict):
        ws = self.active.get(job_id)
        if ws:
            try:
                await ws.send_json(data)
            except Exception:
                self.disconnect(job_id)


manager = ConnectionManager()


@app.websocket("/ws/{job_id}")
async def websocket_endpoint(websocket: WebSocket, job_id: str):
    """
    Real-time SSE bridge.
    Connects to the orchestrator's SSE stream and forwards events to the frontend WebSocket.
    Frontend connects here, not directly to :8001.
    """
    await manager.connect(job_id, websocket)
    try:
        await manager.send(job_id, {
            "type": "connected",
            "job_id": job_id,
            "message": "Connected to NeuroSales agent pipeline",
        })

        async with httpx.AsyncClient(timeout=300.0) as client:
            async with client.stream("GET", f"{ORCHESTRATOR_URL}/agents/stream/{job_id}") as resp:
                async for line in resp.aiter_lines():
                    if not line.strip():
                        continue
                    if line.startswith("data: "):
                        raw = line[6:]
                        try:
                            event = json.loads(raw)
                            await manager.send(job_id, event)
                            if event.get("type") == "complete":
                                break
                        except json.JSONDecodeError:
                            await manager.send(job_id, {"type": "raw", "data": raw})

    except WebSocketDisconnect:
        manager.disconnect(job_id)
    except httpx.ConnectError:
        await manager.send(job_id, {
            "type": "error",
            "message": "Orchestrator unavailable — running in standalone mode",
        })
        manager.disconnect(job_id)
    except Exception as e:
        logger.error(f"WebSocket error for {job_id}: {e}")
        manager.disconnect(job_id)
    finally:
        manager.disconnect(job_id)
