"""
services/rag/main.py
─────────────────────
NeuroSales PRO v4 — RAG Service :8002

Pinecone-backed vector store for the CopywriterAgent.
Ingests successful outreach examples and product docs,
then serves similarity search to ground copy generation.

Two endpoints the gateway already proxies:
  POST /rag/ingest   — embed + store a document
  POST /rag/query    — similarity search, returns top-k chunks

Auto-fallback: if Pinecone isn't configured, runs an
in-memory vector store so the service never crashes.
"""

import asyncio
import hashlib
import logging
import os
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import httpx
from fastapi import FastAPI, HTTPException
from fastapi import Body
from pydantic import BaseModel, Field

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("NeuroSales.RAG")

# ── Config ────────────────────────────────────────────────────────────
PINECONE_API_KEY  = os.getenv("PINECONE_API_KEY",  "")
PINECONE_INDEX    = os.getenv("PINECONE_INDEX",    "neurosales")
PINECONE_REGION   = os.getenv("PINECONE_REGION",   "us-east-1")
OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY", "")
GRAPH_URL          = os.getenv("GRAPH_URL", "http://localhost:8003")
EMBED_MODEL       = "text-embedding-3-small"   # OpenAI via OpenRouter
EMBED_DIM         = 1536

# ── Try to import the shared LLM helper from the neurosales package ────
# (the neurosales/ package is copied into this service's Docker image
#  alongside services/rag/ — see services/rag/Dockerfile)
try:
    from neurosales.core.llm import call_llm
    LLM_AVAILABLE = True
except ImportError:
    LLM_AVAILABLE = False
    logger.warning("neurosales.core.llm not importable — /rag/ask will run in stub mode")

# ── Try to import Pinecone ────────────────────────────────────────────
try:
    from pinecone import Pinecone, ServerlessSpec
    PINECONE_AVAILABLE = bool(PINECONE_API_KEY)
except ImportError:
    PINECONE_AVAILABLE = False
    logger.warning("pinecone-client not installed — running in stub mode")

# ── Try to import OpenAI for embeddings ───────────────────────────────
try:
    from openai import OpenAI
    _embed_client = OpenAI(
        api_key=OPENROUTER_API_KEY,
        base_url="https://openrouter.ai/api/v1",
    ) if OPENROUTER_API_KEY else None
    EMBED_AVAILABLE = bool(_embed_client)
except ImportError:
    _embed_client  = None
    EMBED_AVAILABLE = False


# ════════════════════════════════════════════════════════════════════
# PYDANTIC MODELS
# ════════════════════════════════════════════════════════════════════

class IngestRequest(BaseModel):
    """
    Ingest a document into the vector store.

    doc_type options:
      outreach_email    — a successful cold email (with reply)
      outreach_linkedin — a successful LinkedIn message
      outreach_call     — a successful cold call script
      case_study        — a customer success story
      product_doc       — product feature / positioning doc
      pain_signal       — a buyer pain description from research
    """
    content:    str
    doc_type:   str   = "outreach_email"
    company:    str   = ""    # target company this was written for
    channel:    str   = ""    # email | linkedin | cold_call
    tone:       str   = ""    # consultative | challenger | value_led | urgency
    industry:   str   = ""    # target company's industry
    outcome:    str   = ""    # e.g. "replied", "booked meeting", "no reply"
    metadata:   Dict[str, Any] = {}


class QueryRequest(BaseModel):
    """
    Similarity search against the vector store.
    Returns top-k chunks most relevant to the query.
    """
    query:      str
    top_k:      int   = 5
    doc_type:   Optional[str] = None   # filter by doc_type if set
    channel:    Optional[str] = None   # filter by channel if set
    industry:   Optional[str] = None   # filter by industry if set
    min_score:  float = 0.70           # minimum cosine similarity


class IngestResponse(BaseModel):
    doc_id:    str
    status:    str
    chunks:    int
    doc_type:  str


class QueryResult(BaseModel):
    doc_id:    str
    content:   str
    score:     float
    doc_type:  str
    channel:   str
    outcome:   str
    metadata:  Dict[str, Any] = {}


class QueryResponse(BaseModel):
    results:   List[QueryResult]
    count:     int
    query:     str


class AskRequest(BaseModel):
    """
    'Ask the Graph' — a natural-language question about an account,
    answered by combining Neo4j graph facts (intent signals, decision
    makers, scores) with Pinecone RAG context (relevant outreach
    examples / product docs), synthesized by an LLM.
    """
    question:  str
    domain:    Optional[str] = None   # company domain to pull graph context for
    top_k:     int = 5


class AskSource(BaseModel):
    type:      str   # "graph" | "rag"
    label:     str
    detail:    str = ""


class AskResponse(BaseModel):
    answer:            str
    sources:           List[AskSource] = []
    used_graph:        bool = False
    used_rag:          bool = False
    question:          str


# ════════════════════════════════════════════════════════════════════
# EMBEDDING HELPER
# ════════════════════════════════════════════════════════════════════

def _embed(text: str) -> List[float]:
    """
    Embed text using OpenAI text-embedding-3-small via OpenRouter.
    Falls back to a deterministic mock vector if embedding is unavailable.
    """
    if EMBED_AVAILABLE and _embed_client:
        try:
            resp = _embed_client.embeddings.create(
                model=EMBED_MODEL,
                input=text[:8000],   # token limit safety
            )
            return resp.data[0].embedding
        except Exception as e:
            logger.warning("Embedding failed (%s) — using mock vector", e)

    # Deterministic mock: hash the text into a stable float vector
    # Good enough for testing; replace with real embeddings in production
    h = hashlib.sha256(text.encode()).digest()
    vec = []
    for i in range(0, min(len(h) * 4, EMBED_DIM * 4), 4):
        b = h[i % len(h)]
        vec.append((b / 255.0) * 2 - 1)
    # Pad or truncate to EMBED_DIM
    while len(vec) < EMBED_DIM:
        vec.extend(vec[:EMBED_DIM - len(vec)])
    return vec[:EMBED_DIM]


def _chunk_text(text: str, max_chars: int = 800) -> List[str]:
    """
    Split long text into overlapping chunks for better retrieval.
    Splits on sentence boundaries where possible.
    """
    if len(text) <= max_chars:
        return [text]

    sentences = text.replace("\n", " ").split(". ")
    chunks, current = [], ""

    for sent in sentences:
        if len(current) + len(sent) < max_chars:
            current += sent + ". "
        else:
            if current.strip():
                chunks.append(current.strip())
            current = sent + ". "

    if current.strip():
        chunks.append(current.strip())

    return chunks or [text[:max_chars]]


# ════════════════════════════════════════════════════════════════════
# VECTOR STORE MANAGER
# ════════════════════════════════════════════════════════════════════

class VectorStore:
    """
    Wraps Pinecone with an automatic in-memory fallback.
    The in-memory store computes cosine similarity using pure Python.
    """

    def __init__(self):
        self._index  = None
        self._stub: List[Dict] = []   # in-memory fallback
        self._use_stub = not PINECONE_AVAILABLE

    async def connect(self):
        if self._use_stub:
            logger.warning("VectorStore: running in stub mode (no Pinecone)")
            return
        try:
            pc = Pinecone(api_key=PINECONE_API_KEY)
            existing = [i.name for i in pc.list_indexes()]
            if PINECONE_INDEX not in existing:
                logger.info("Creating Pinecone index '%s'...", PINECONE_INDEX)
                pc.create_index(
                    name=PINECONE_INDEX,
                    dimension=EMBED_DIM,
                    metric="cosine",
                    spec=ServerlessSpec(cloud="aws", region=PINECONE_REGION),
                )
            self._index = pc.Index(PINECONE_INDEX)
            stats = self._index.describe_index_stats()
            logger.info(
                "VectorStore: connected to Pinecone index '%s' (%d vectors)",
                PINECONE_INDEX, stats.total_vector_count,
            )
        except Exception as e:
            logger.warning("VectorStore: Pinecone unreachable (%s) — stub mode", e)
            self._use_stub = True

    # ── Ingest ────────────────────────────────────────────────────────

    def ingest(self, req: IngestRequest) -> IngestResponse:
        """Chunk → embed → upsert into vector store."""
        chunks      = _chunk_text(req.content)
        base_doc_id = hashlib.md5(
            f"{req.company}:{req.doc_type}:{req.content[:100]}".encode()
        ).hexdigest()[:16]

        vectors = []
        for i, chunk in enumerate(chunks):
            doc_id   = f"{base_doc_id}_{i}"
            vector   = _embed(chunk)
            metadata = {
                "doc_id":    base_doc_id,
                "chunk_idx": i,
                "content":   chunk,
                "doc_type":  req.doc_type,
                "company":   req.company,
                "channel":   req.channel,
                "tone":      req.tone,
                "industry":  req.industry,
                "outcome":   req.outcome,
                "ingested_at": datetime.now(timezone.utc).isoformat(),
                **req.metadata,
            }

            if self._use_stub:
                self._stub.append({"id": doc_id, "vector": vector, **metadata})
            else:
                vectors.append({"id": doc_id, "values": vector, "metadata": metadata})

        if not self._use_stub and vectors:
            # Upsert in batches of 100 (Pinecone limit)
            for i in range(0, len(vectors), 100):
                self._index.upsert(vectors=vectors[i:i+100])

        return IngestResponse(
            doc_id=base_doc_id,
            status="ok",
            chunks=len(chunks),
            doc_type=req.doc_type,
        )

    # ── Query ─────────────────────────────────────────────────────────

    def query(self, req: QueryRequest) -> QueryResponse:
        """Embed the query → similarity search → return top-k results."""
        query_vec = _embed(req.query)

        if self._use_stub:
            results = self._stub_query(query_vec, req)
        else:
            results = self._pinecone_query(query_vec, req)

        return QueryResponse(
            results=results,
            count=len(results),
            query=req.query,
        )

    def _pinecone_query(self, query_vec: List[float], req: QueryRequest) -> List[QueryResult]:
        """Query Pinecone with optional metadata filters."""
        filters = {}
        if req.doc_type:
            filters["doc_type"] = {"$eq": req.doc_type}
        if req.channel:
            filters["channel"]  = {"$eq": req.channel}
        if req.industry:
            filters["industry"] = {"$eq": req.industry}

        resp = self._index.query(
            vector=query_vec,
            top_k=req.top_k * 2,   # fetch more, then filter by min_score
            include_metadata=True,
            filter=filters or None,
        )

        results = []
        seen_docs = set()
        for match in resp.matches:
            if match.score < req.min_score:
                continue
            meta   = match.metadata or {}
            doc_id = meta.get("doc_id", match.id)
            if doc_id in seen_docs:
                continue   # deduplicate by source doc
            seen_docs.add(doc_id)
            results.append(QueryResult(
                doc_id=doc_id,
                content=meta.get("content", ""),
                score=round(match.score, 4),
                doc_type=meta.get("doc_type", ""),
                channel=meta.get("channel", ""),
                outcome=meta.get("outcome", ""),
                metadata={k: v for k, v in meta.items()
                          if k not in ("content", "doc_type", "channel", "outcome", "doc_id")},
            ))
            if len(results) >= req.top_k:
                break

        return results

    def _stub_query(self, query_vec: List[float], req: QueryRequest) -> List[QueryResult]:
        """In-memory cosine similarity search for stub mode."""
        def cosine(a: List[float], b: List[float]) -> float:
            dot  = sum(x * y for x, y in zip(a, b))
            na   = sum(x * x for x in a) ** 0.5
            nb   = sum(x * x for x in b) ** 0.5
            return dot / (na * nb + 1e-9)

        # Apply filters
        candidates = self._stub
        if req.doc_type:
            candidates = [c for c in candidates if c.get("doc_type") == req.doc_type]
        if req.channel:
            candidates = [c for c in candidates if c.get("channel") == req.channel]
        if req.industry:
            candidates = [c for c in candidates if c.get("industry") == req.industry]

        scored = [
            (cosine(query_vec, c["vector"]), c)
            for c in candidates
        ]
        scored.sort(key=lambda x: x[0], reverse=True)

        results = []
        seen_docs = set()
        for score, item in scored:
            if score < req.min_score:
                continue
            doc_id = item.get("doc_id", item["id"])
            if doc_id in seen_docs:
                continue
            seen_docs.add(doc_id)
            results.append(QueryResult(
                doc_id=doc_id,
                content=item.get("content", ""),
                score=round(score, 4),
                doc_type=item.get("doc_type", ""),
                channel=item.get("channel", ""),
                outcome=item.get("outcome", ""),
                metadata={},
            ))
            if len(results) >= req.top_k:
                break

        return results

    def health(self) -> Dict:
        if self._use_stub:
            return {
                "pinecone": "stub",
                "vectors":  len(self._stub),
                "embed":    "mock" if not EMBED_AVAILABLE else "openai",
            }
        try:
            stats = self._index.describe_index_stats()
            return {
                "pinecone": "ok",
                "index":    PINECONE_INDEX,
                "vectors":  stats.total_vector_count,
                "embed":    "openai" if EMBED_AVAILABLE else "mock",
            }
        except Exception as e:
            return {"pinecone": "error", "detail": str(e)}


# ── Module-level singleton ────────────────────────────────────────────
store = VectorStore()


# ════════════════════════════════════════════════════════════════════
# FASTAPI APP
# ════════════════════════════════════════════════════════════════════

@asynccontextmanager
async def lifespan(app: FastAPI):
    await store.connect()

    # Seed with a few example outreach templates on first start
    # so CopywriterAgent has something to retrieve even before real
    # successful outreach is ingested.
    _seed_examples()
    yield


def _seed_examples():
    """Seed the vector store with a handful of strong outreach examples."""
    examples = [
        IngestRequest(
            content=(
                "Subject: Your Series B + 40% hiring surge\n\n"
                "Hi Sarah — saw AcmeCorp just closed $45M and is expanding "
                "the sales team by 40%. That's exciting, but the research burden "
                "on your new SDRs will scale too — 4h/prospect adds up fast.\n\n"
                "NeuroSales cuts that to under 10 minutes with autonomous prospect "
                "intelligence. Your reps start conversations, not spreadsheets.\n\n"
                "Worth a 15-min call this week? I have Tuesday 9am open."
            ),
            doc_type="outreach_email",
            channel="email",
            tone="urgency",
            industry="B2B SaaS",
            outcome="replied",
        ),
        IngestRequest(
            content=(
                "Congrats on the funding round — scaling a sales team is exciting "
                "but the research overhead can quietly kill productivity. "
                "Would love to connect and share how we've helped similar teams."
            ),
            doc_type="outreach_linkedin",
            channel="linkedin",
            tone="value_led",
            industry="B2B SaaS",
            outcome="accepted",
        ),
        IngestRequest(
            content=(
                "Hi [Name], this is [Rep] from NeuroSales — caught you at a bad time? "
                "I'll be quick — 30 seconds? "
                "I noticed you just expanded your sales team after your funding round. "
                "How are your SDRs handling the research load as you scale? "
                "[pause] "
                "We help sales teams like yours cut prospect research from hours to minutes "
                "using AI — your reps spend time selling, not Googling."
            ),
            doc_type="outreach_call",
            channel="cold_call",
            tone="consultative",
            industry="B2B SaaS",
            outcome="booked meeting",
        ),
        IngestRequest(
            content=(
                "NeuroSales automates B2B prospect research end-to-end. "
                "A 4-agent swarm researches company pain points, identifies decision makers, "
                "scores buyer intent, and writes personalized outreach — all autonomously. "
                "Replaces 4 hours of manual SDR research per prospect with a 10-minute AI run. "
                "Integrates with HubSpot, Salesforce, and LinkedIn Sales Navigator."
            ),
            doc_type="product_doc",
            channel="",
            tone="",
            industry="",
            outcome="",
        ),
    ]
    for ex in examples:
        try:
            store.ingest(ex)
        except Exception as e:
            logger.warning("Seed example failed: %s", e)

    logger.info("RAG Service seeded with %d example documents", len(examples))


app = FastAPI(
    title="NeuroSales PRO v4 — RAG Service",
    description="Pinecone vector store for CopywriterAgent context retrieval",
    version="4.0.0",
    docs_url="/docs",
    lifespan=lifespan,
)


# ── Health ────────────────────────────────────────────────────────────

@app.get("/health", tags=["System"])
async def health():
    return {
        "status":    "ok",
        "store":     store.health(),
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


# ── Ingest ────────────────────────────────────────────────────────────

@app.post("/rag/ingest", response_model=IngestResponse, tags=["RAG"])
async def ingest(req: IngestRequest = Body(...)):
    """
    Embed and store a document in the vector store.

    Use this to add:
      - Successful outreach emails/LinkedIn/call scripts (with outcome)
      - Product docs and positioning content
      - Customer case studies
      - Pain signal descriptions from research

    The CopywriterAgent queries this store when generating copy,
    grounding its output in real examples that worked.
    """
    if not req.content.strip():
        raise HTTPException(status_code=422, detail="content cannot be empty")
    result = store.ingest(req)
    return result


# ── Query ─────────────────────────────────────────────────────────────

@app.post("/rag/query", response_model=QueryResponse, tags=["RAG"])
async def query(body: QueryRequest):
    """
    Similarity search — find the most relevant past outreach or docs.

    The CopywriterAgent calls this automatically before generating copy.
    You can also call it directly to see what context the agent will use.

    Example query: "SDR research automation scaling Series B SaaS"
    Returns the top-k most similar stored documents.
    """
    if not body.query.strip():
        raise HTTPException(status_code=422, detail="query cannot be empty")
    result = store.query(body)
    return result


# ── Ask the Graph (RAG + Knowledge Graph → LLM synthesis) ──────────────

async def _fetch_graph_context(domain: str) -> Optional[Dict]:
    """Pull company + persons + intents from the Graph service for `domain`."""
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            resp = await client.get(f"{GRAPH_URL}/graph/company/{domain}")
        if resp.status_code == 200:
            return resp.json()
        logger.info("Graph lookup for %s → %s", domain, resp.status_code)
    except Exception as e:
        logger.warning("Graph service unreachable for %s: %s", domain, e)
    return None


def _summarize_graph(graph: Dict) -> str:
    """Turn a /graph/company/{domain} payload into short LLM-ready facts."""
    co = graph.get("company", {}) or {}
    lines = []
    if co:
        lines.append(
            f"Company: {co.get('name') or co.get('domain', '')} "
            f"({co.get('industry', 'unknown industry')}, {co.get('growth_stage', 'unknown stage')}). "
            f"Intent score: {co.get('intent_score', 0)}, ICP fit: {co.get('icp_score', 0)}, "
            f"Pain urgency: {co.get('pain_urgency', 0)}."
        )
    for it in (graph.get("intents") or [])[:6]:
        lines.append(
            f"Intent signal [{it.get('urgency', 'Medium')}]: {it.get('description', '')} "
            f"(type: {it.get('signal_type', 'n/a')}, business impact: {it.get('business_impact', 'n/a')})"
        )
    for p in (graph.get("persons") or [])[:5]:
        lines.append(
            f"Decision maker: {p.get('title', 'unknown title')} — "
            f"influence: {p.get('buying_influence', 'n/a')}, angle: {p.get('outreach_angle', 'n/a')}"
        )
    return "\n".join(lines)


def _stub_answer(question: str, graph_text: str, rag_chunks: List[QueryResult]) -> str:
    """No-LLM fallback: stitch the retrieved facts together directly."""
    parts = [f"Here's what I found relevant to: \u201c{question}\u201d\n"]
    if graph_text:
        parts.append("From the knowledge graph:\n" + graph_text)
    if rag_chunks:
        parts.append(
            "From similar past outreach / docs:\n" +
            "\n".join(f"- {c.content[:200]}" for c in rag_chunks[:3])
        )
    if len(parts) == 1:
        parts.append("No graph or RAG context matched — try ingesting more data or lowering min_score.")
    return "\n\n".join(parts)


@app.post("/rag/ask", response_model=AskResponse, tags=["RAG"])
async def ask(body: AskRequest = Body(...)):
    """
    'Ask the Graph' — answers a free-text question about an account by
    combining live Neo4j graph facts (intent signals, decision makers,
    scores) for `domain` with Pinecone RAG retrieval over ingested
    research, then asks the LLM to synthesize a grounded answer.

    This is a read-only endpoint: it never writes to the graph or vector
    store, it only queries both and reasons over what it finds.
    """
    if not body.question.strip():
        raise HTTPException(status_code=422, detail="question cannot be empty")

    sources: List[AskSource] = []

    # 1) Graph context (only if a domain was given)
    graph_text = ""
    used_graph = False
    if body.domain:
        graph = await _fetch_graph_context(body.domain)
        if graph:
            graph_text = _summarize_graph(graph)
            used_graph = bool(graph_text)
            if used_graph:
                sources.append(AskSource(
                    type="graph", label=f"Knowledge graph — {body.domain}",
                    detail=f"{len(graph.get('intents', []))} intent signals, "
                           f"{len(graph.get('persons', []))} decision makers",
                ))

    # 2) RAG retrieval — bias the query toward the account if we have one
    rag_query_text = f"{body.question} {body.domain or ''}".strip()
    query_req = QueryRequest(query=rag_query_text, top_k=body.top_k, min_score=0.5)
    rag_result = store.query(query_req)
    used_rag = len(rag_result.results) > 0
    for r in rag_result.results:
        sources.append(AskSource(
            type="rag", label=f"{r.doc_type or 'document'} ({r.channel or 'general'})",
            detail=f"score {r.score} — {r.content[:120]}",
        ))

    if not used_graph and not used_rag:
        return AskResponse(
            answer=(
                "I couldn't find anything in the knowledge graph or the RAG store to answer that. "
                "Try running research on this company first, or ask a broader question."
            ),
            sources=[], used_graph=False, used_rag=False, question=body.question,
        )

    # 3) Synthesize with the LLM, grounded strictly in retrieved context
    if LLM_AVAILABLE and OPENROUTER_API_KEY:
        system_prompt = (
            "You are NeuroSales' account intelligence assistant. Answer the user's "
            "question ONLY using the CONTEXT provided below — do not invent facts, "
            "names, or numbers that aren't present in it. If the context doesn't "
            "fully answer the question, say what's missing. Be concise (3-6 sentences), "
            "concrete, and cite which signals you're using inline (e.g. 'per the funding "
            "intent signal...')."
        )
        context_block = ""
        if graph_text:
            context_block += f"--- KNOWLEDGE GRAPH FACTS ---\n{graph_text}\n\n"
        if rag_result.results:
            context_block += "--- RELEVANT RAG DOCUMENTS ---\n" + "\n\n".join(
                f"[{r.doc_type}/{r.channel or 'n/a'}] {r.content}" for r in rag_result.results
            )
        user_prompt = f"CONTEXT:\n{context_block}\n\nQUESTION: {body.question}"

        try:
            answer = await asyncio.to_thread(
                call_llm,
                [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                max_tokens=500,
                temperature=0.2,
                json_mode=False,
            )
        except Exception as e:
            logger.warning("LLM synthesis failed (%s) — falling back to stub answer", e)
            answer = _stub_answer(body.question, graph_text, rag_result.results)
    else:
        answer = _stub_answer(body.question, graph_text, rag_result.results)

    return AskResponse(
        answer=answer.strip(),
        sources=sources,
        used_graph=used_graph,
        used_rag=used_rag,
        question=body.question,
    )


# ── Delete (for cleanup / re-ingestion) ──────────────────────────────

@app.delete("/rag/{doc_id}", tags=["RAG"])
async def delete_doc(doc_id: str):
    """Delete a document from the vector store by doc_id."""
    if store._use_stub:
        before = len(store._stub)
        store._stub = [d for d in store._stub if d.get("doc_id") != doc_id]
        deleted = before - len(store._stub)
        return {"status": "ok", "deleted_chunks": deleted}
    try:
        # Pinecone: delete all chunks for this doc_id
        store._index.delete(filter={"doc_id": {"$eq": doc_id}})
        return {"status": "ok", "doc_id": doc_id}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
