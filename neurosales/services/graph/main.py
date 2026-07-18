"""
services/graph/main.py
───────────────────────
NeuroSales PRO v4 — Graph Service :8003

Buyer Intent Knowledge Graph backed by Neo4j.
Falls back to in-memory stub if Neo4j is unavailable.

Node types:  Company | Person | Intent | Campaign
Routes:
  POST /graph/company          Upsert company node
  GET  /graph/company/{domain} Get company + linked nodes
  GET  /graph/companies/top    Top companies by intent score
  POST /graph/person           Upsert person node
  POST /graph/intent           Upsert intent signal
  POST /graph/campaign         Upsert campaign node
  POST /graph/path             Shortest path between two companies
  POST /graph/score            ICP score a company
  POST /graph/ingest           Bulk ingest full ProspectIntelligence
  GET  /health                 Health check
"""

import logging
import os
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from fastapi import Body
from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("NeuroSales.Graph")

# ── Neo4j config ──────────────────────────────────────────────────────
NEO4J_URI      = os.getenv("NEO4J_URI",      "bolt://localhost:7687")
NEO4J_USER     = os.getenv("NEO4J_USER",     "neo4j")
NEO4J_PASSWORD = os.getenv("NEO4J_PASSWORD", "secret123")

try:
    from neo4j import AsyncGraphDatabase, AsyncDriver
    NEO4J_AVAILABLE = True
except ImportError:
    NEO4J_AVAILABLE = False
    logger.warning("neo4j driver not installed — running in stub mode")


# ════════════════════════════════════════════════════════════════════
# PYDANTIC MODELS
# ════════════════════════════════════════════════════════════════════

class CompanyNode(BaseModel):
    domain:          str
    name:            str            = ""
    industry:        str            = ""
    growth_stage:    str            = ""
    employee_count:  str            = ""
    funding_total:   str            = ""
    description:     str            = ""
    icp_score:       float          = 0.0
    pain_urgency:    float          = 0.0
    intent_score:    float          = 0.0
    last_researched: str            = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    metadata:        Dict[str, Any] = {}


class PersonNode(BaseModel):
    person_id:        str
    company_domain:   str
    title:            str            = ""
    department:       str            = ""
    likely_name:      Optional[str]  = None
    buying_influence: str            = ""
    outreach_angle:   str            = ""
    email_pattern:    str            = ""
    confidence:       float          = 0.0
    metadata:         Dict[str, Any] = {}


class IntentNode(BaseModel):
    intent_id:          str
    company_domain:     str
    signal_type:        str            = ""
    description:        str            = ""
    urgency:            str            = "Medium"
    urgency_score:      float          = 0.5
    buyer_intent_score: float          = 0.5
    business_impact:    str            = ""
    evidence_url:       str            = ""
    detected_at:        str            = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    metadata:           Dict[str, Any] = {}


class CampaignNode(BaseModel):
    campaign_id:    str
    company_domain: str
    channel:        str            = "email"
    tone:           str            = "consultative"
    status:         str            = "draft"
    created_at:     str            = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    metadata:       Dict[str, Any] = {}


class ICPScoreRequest(BaseModel):
    domain:           str
    ideal_industry:   List[str] = []
    ideal_stages:     List[str] = ["series-b", "series-c", "growth"]
    min_employees:    int       = 50
    min_intent_score: float     = 0.5


class PathRequest(BaseModel):
    from_domain: str
    to_domain:   str
    max_depth:   int = 4


class BulkIngestRequest(BaseModel):
    domain:              str
    company_profile:     Dict[str, Any] = {}
    pain_points:         List[Dict]     = []
    decision_makers:     List[Dict]     = []
    growth_signals:      List[Dict]     = []
    recent_news:         List[Dict]     = []
    sales_opportunities: List[Dict]     = []
    strategy:            Dict[str, Any] = {}


# ════════════════════════════════════════════════════════════════════
# GRAPHDB
# ════════════════════════════════════════════════════════════════════

class GraphDB:
    def __init__(self):
        self._driver: Optional["AsyncDriver"] = None
        self._stub: Dict[str, Any] = {
            "companies": {}, "persons": {}, "intents": {}, "campaigns": {}
        }
        self._use_stub = not NEO4J_AVAILABLE

    async def connect(self):
        if self._use_stub:
            logger.warning("GraphDB: running in stub mode (no Neo4j driver)")
            return
        try:
            self._driver = AsyncGraphDatabase.driver(
                NEO4J_URI, auth=(NEO4J_USER, NEO4J_PASSWORD)
            )
            await self._driver.verify_connectivity()
            await self._init_constraints()
            logger.info("GraphDB: connected to Neo4j at %s", NEO4J_URI)
        except Exception as e:
            logger.warning("GraphDB: Neo4j unreachable (%s) — falling back to stub", e)
            self._use_stub = True

    async def close(self):
        if self._driver:
            await self._driver.close()

    async def _init_constraints(self):
        stmts = [
            "CREATE CONSTRAINT company_domain IF NOT EXISTS FOR (c:Company) REQUIRE c.domain IS UNIQUE",
            "CREATE CONSTRAINT person_id IF NOT EXISTS FOR (p:Person) REQUIRE p.person_id IS UNIQUE",
            "CREATE CONSTRAINT intent_id IF NOT EXISTS FOR (i:Intent) REQUIRE i.intent_id IS UNIQUE",
            "CREATE CONSTRAINT campaign_id IF NOT EXISTS FOR (cam:Campaign) REQUIRE cam.campaign_id IS UNIQUE",
            "CREATE INDEX company_icp IF NOT EXISTS FOR (c:Company) ON (c.icp_score)",
            "CREATE INDEX intent_urgency IF NOT EXISTS FOR (i:Intent) ON (i.urgency_score)",
            "CREATE INDEX person_influence IF NOT EXISTS FOR (p:Person) ON (p.buying_influence)",
        ]
        async with self._driver.session() as session:
            for stmt in stmts:
                try:
                    await session.run(stmt)
                except Exception as e:
                    logger.debug("Constraint/index skipped: %s", e)

    # ── UPSERT ────────────────────────────────────────────────────

    async def upsert_company(self, node: CompanyNode) -> Dict:
        if self._use_stub:
            self._stub["companies"][node.domain] = node.model_dump()
            return node.model_dump()
        async with self._driver.session() as session:
            result = await session.run(
                """
                MERGE (c:Company {domain: $domain})
                SET c += {
                    name:            $name,
                    industry:        $industry,
                    growth_stage:    $growth_stage,
                    employee_count:  $employee_count,
                    funding_total:   $funding_total,
                    description:     $description,
                    icp_score:       $icp_score,
                    pain_urgency:    $pain_urgency,
                    intent_score:    $intent_score,
                    last_researched: $last_researched
                }
                RETURN c
                """,
                **node.model_dump(exclude={"metadata"}),
            )
            record = await result.single()
            return dict(record["c"]) if record else node.model_dump()

    async def upsert_person(self, node: PersonNode) -> Dict:
        if self._use_stub:
            self._stub["persons"][node.person_id] = node.model_dump()
            return node.model_dump()
        async with self._driver.session() as session:
            result = await session.run(
                """
                MERGE (p:Person {person_id: $person_id})
                SET p += {
                    company_domain:   $company_domain,
                    title:            $title,
                    department:       $department,
                    likely_name:      $likely_name,
                    buying_influence: $buying_influence,
                    outreach_angle:   $outreach_angle,
                    email_pattern:    $email_pattern,
                    confidence:       $confidence
                }
                WITH p
                MATCH (c:Company {domain: $company_domain})
                MERGE (c)-[:HAS_PERSON]->(p)
                RETURN p
                """,
                **node.model_dump(exclude={"metadata"}),
            )
            record = await result.single()
            return dict(record["p"]) if record else node.model_dump()

    async def upsert_intent(self, node: IntentNode) -> Dict:
        if self._use_stub:
            self._stub["intents"][node.intent_id] = node.model_dump()
            return node.model_dump()
        async with self._driver.session() as session:
            result = await session.run(
                """
                MERGE (i:Intent {intent_id: $intent_id})
                SET i += {
                    company_domain:     $company_domain,
                    signal_type:        $signal_type,
                    description:        $description,
                    urgency:            $urgency,
                    urgency_score:      $urgency_score,
                    buyer_intent_score: $buyer_intent_score,
                    business_impact:    $business_impact,
                    evidence_url:       $evidence_url,
                    detected_at:        $detected_at
                }
                WITH i
                MATCH (c:Company {domain: $company_domain})
                MERGE (c)-[:HAS_INTENT]->(i)
                RETURN i
                """,
                **node.model_dump(exclude={"metadata"}),
            )
            record = await result.single()
            return dict(record["i"]) if record else node.model_dump()

    async def upsert_campaign(self, node: CampaignNode) -> Dict:
        if self._use_stub:
            self._stub["campaigns"][node.campaign_id] = node.model_dump()
            return node.model_dump()
        async with self._driver.session() as session:
            result = await session.run(
                """
                MERGE (cam:Campaign {campaign_id: $campaign_id})
                SET cam += {
                    company_domain: $company_domain,
                    channel:        $channel,
                    tone:           $tone,
                    status:         $status,
                    created_at:     $created_at
                }
                WITH cam
                MATCH (c:Company {domain: $company_domain})
                MERGE (cam)-[:TARGETS]->(c)
                RETURN cam
                """,
                **node.model_dump(exclude={"metadata"}),
            )
            record = await result.single()
            return dict(record["cam"]) if record else node.model_dump()

    # ── READ ──────────────────────────────────────────────────────

    async def get_company_full(self, domain: str) -> Optional[Dict]:
        if self._use_stub:
            co = self._stub["companies"].get(domain)
            if not co:
                return None
            return {
                "company":   co,
                "persons":   [p for p in self._stub["persons"].values()   if p["company_domain"] == domain],
                "intents":   [i for i in self._stub["intents"].values()   if i["company_domain"] == domain],
                "campaigns": [c for c in self._stub["campaigns"].values() if c["company_domain"] == domain],
            }
        async with self._driver.session() as session:
            result = await session.run(
                """
                MATCH (c:Company {domain: $domain})
                OPTIONAL MATCH (c)-[:HAS_PERSON]->(p:Person)
                OPTIONAL MATCH (c)-[:HAS_INTENT]->(i:Intent)
                OPTIONAL MATCH (cam:Campaign)-[:TARGETS]->(c)
                RETURN c,
                       collect(DISTINCT p) AS persons,
                       collect(DISTINCT i) AS intents,
                       collect(DISTINCT cam) AS campaigns
                """,
                domain=domain,
            )
            record = await result.single()
            if not record or not record["c"]:
                return None
            return {
                "company":   dict(record["c"]),
                "persons":   [dict(p) for p in record["persons"]   if p],
                "intents":   [dict(i) for i in record["intents"]   if i],
                "campaigns": [dict(c) for c in record["campaigns"] if c],
            }

    async def get_top_intent_companies(self, limit: int = 10) -> List[Dict]:
        if self._use_stub:
            return sorted(
                self._stub["companies"].values(),
                key=lambda c: c.get("intent_score", 0),
                reverse=True,
            )[:limit]
        async with self._driver.session() as session:
            result = await session.run(
                "MATCH (c:Company) RETURN c ORDER BY c.intent_score DESC LIMIT $limit",
                limit=limit,
            )
            return [dict(r["c"]) async for r in result]

    async def get_path(self, from_domain: str, to_domain: str, max_depth: int = 4) -> Dict:
        """Find shortest relationship path between two companies."""
        if self._use_stub:
            return {"found": False, "message": "Path traversal not available in stub mode",
                    "from": from_domain, "to": to_domain}
        # FIX: use a Cypher parameter for depth, not string replacement.
        # shortestPath requires a literal integer range, so we cap and embed safely.
        depth = max(1, min(int(max_depth), 10))   # clamp 1–10
        cypher = f"""
            MATCH (a:Company {{domain: $from_domain}}),
                  (b:Company {{domain: $to_domain}}),
                  path = shortestPath((a)-[*..{depth}]-(b))
            RETURN length(path) AS hops
            LIMIT 1
        """
        async with self._driver.session() as session:
            result = await session.run(cypher, from_domain=from_domain, to_domain=to_domain)
            record = await result.single()
            if not record:
                return {"found": False, "hops": -1, "from": from_domain, "to": to_domain}
            return {"found": True, "hops": record["hops"], "from": from_domain, "to": to_domain}

    async def icp_score(self, request: ICPScoreRequest) -> Dict:
        co_data = None
        if self._use_stub:
            co_data = self._stub["companies"].get(request.domain)
        else:
            full = await self.get_company_full(request.domain)
            co_data = full.get("company") if full else None

        if not co_data:
            return {"domain": request.domain, "icp_score": 0.0, "reason": "Company not found in graph"}

        score     = 0.0
        breakdown = {}

        if request.ideal_industry:
            industry = co_data.get("industry", "").lower()
            match    = any(ind.lower() in industry for ind in request.ideal_industry)
            breakdown["industry_match"] = 1.0 if match else 0.0
            score += 0.30 * breakdown["industry_match"]
        else:
            breakdown["industry_match"] = 1.0
            score += 0.30

        stage       = co_data.get("growth_stage", "").lower()
        stage_match = any(s.lower() in stage for s in request.ideal_stages)
        breakdown["stage_match"] = 1.0 if stage_match else 0.3
        score += 0.25 * breakdown["stage_match"]

        intent     = float(co_data.get("intent_score", 0.0))
        intent_fit = min(1.0, intent / max(request.min_intent_score, 0.01))
        breakdown["intent_fit"] = round(intent_fit, 3)
        score += 0.30 * intent_fit

        pain_urgency = float(co_data.get("pain_urgency", 0.0))
        breakdown["pain_urgency"] = round(pain_urgency, 3)
        score += 0.15 * pain_urgency

        final = round(score, 3)
        co_data["icp_score"] = final
        if not self._use_stub and self._driver:
            async with self._driver.session() as session:
                await session.run(
                    "MATCH (c:Company {domain: $domain}) SET c.icp_score = $icp_score",
                    domain=request.domain, icp_score=final,
                )
        return {
            "domain":    request.domain,
            "icp_score": final,
            "breakdown": breakdown,
            "verdict":   "strong fit" if final >= 0.7 else "moderate fit" if final >= 0.4 else "weak fit",
        }

    async def bulk_ingest(self, req: BulkIngestRequest) -> Dict:
        co     = req.company_profile
        domain = req.domain

        urgency_map  = {"Critical": 1.0, "High": 0.75, "Medium": 0.5, "Low": 0.25}
        pain_urgency = 0.0
        if req.pain_points:
            pain_urgency = sum(
                urgency_map.get(pp.get("urgency", "Medium"), 0.5)
                for pp in req.pain_points
            ) / len(req.pain_points)

        intent_scores = [
            opp.get("buyer_intent_score", 0.0)
            for opp in req.sales_opportunities
            if opp.get("buyer_intent_score")
        ]
        intent_score = sum(intent_scores) / len(intent_scores) if intent_scores else 0.0

        await self.upsert_company(CompanyNode(
            domain=domain,
            name=co.get("name", domain),
            industry=co.get("industry", ""),
            growth_stage=co.get("growth_stage", ""),
            employee_count=co.get("employee_count_estimate", ""),
            funding_total=co.get("funding_total", ""),
            description=co.get("description", "")[:300],
            pain_urgency=round(pain_urgency, 3),
            intent_score=round(intent_score, 3),
        ))

        persons_created = 0
        for dm in req.decision_makers[:6]:
            slug = dm.get("title", "unknown").lower().replace(" ", "_")[:30]
            await self.upsert_person(PersonNode(
                person_id=f"{domain}:{slug}",
                company_domain=domain,
                title=dm.get("title", ""),
                department=dm.get("department", ""),
                likely_name=dm.get("likely_name"),
                buying_influence=dm.get("buying_influence", ""),
                outreach_angle=dm.get("outreach_angle", "")[:200],
                email_pattern=dm.get("email_pattern", ""),
                confidence=dm.get("confidence", 0.0),
            ))
            persons_created += 1

        intents_created = 0
        for idx, pp in enumerate(req.pain_points[:8]):
            slug = pp.get("category", f"pain_{idx}").lower().replace(" ", "_")[:30]
            await self.upsert_intent(IntentNode(
                intent_id=f"{domain}:pain:{slug}",
                company_domain=domain,
                signal_type="pain",
                description=pp.get("description", "")[:200],
                urgency=pp.get("urgency", "Medium"),
                urgency_score=urgency_map.get(pp.get("urgency", "Medium"), 0.5),
                buyer_intent_score=intent_score,
                business_impact=pp.get("business_impact", "")[:200],
            ))
            intents_created += 1

        for idx, gs in enumerate(req.growth_signals[:4]):
            slug = gs.get("signal_type", f"signal_{idx}").lower().replace(" ", "_")[:30]
            await self.upsert_intent(IntentNode(
                intent_id=f"{domain}:growth:{slug}_{idx}",
                company_domain=domain,
                signal_type=gs.get("signal_type", "growth"),
                description=gs.get("description", "")[:200],
                urgency="High",
                urgency_score=0.75,
                buyer_intent_score=intent_score,
                business_impact=gs.get("sales_implication", "")[:200],
            ))
            intents_created += 1

        campaign_created = False
        if req.strategy:
            from uuid import uuid4
            await self.upsert_campaign(CampaignNode(
                campaign_id=f"{domain}:{uuid4().hex[:8]}",
                company_domain=domain,
                channel=req.strategy.get("channel", "email"),
                tone=req.strategy.get("tone", "consultative"),
                status="draft",
            ))
            campaign_created = True

        return {
            "domain":           domain,
            "company_upserted": True,
            "persons_created":  persons_created,
            "intents_created":  intents_created,
            "campaign_created": campaign_created,
            "intent_score":     round(intent_score, 3),
            "pain_urgency":     round(pain_urgency, 3),
        }

    async def health(self) -> Dict:
        if self._use_stub:
            return {
                "neo4j":     "stub",
                "companies": len(self._stub["companies"]),
                "persons":   len(self._stub["persons"]),
                "intents":   len(self._stub["intents"]),
                "campaigns": len(self._stub["campaigns"]),
            }
        # FIX: each count must be its own query; Neo4j does not allow
        # subquery expressions like (MATCH ... RETURN count()) inside RETURN.
        try:
            counts = {}
            async with self._driver.session() as session:
                for label, key in [("Company", "companies"), ("Person", "persons"),
                                    ("Intent", "intents"), ("Campaign", "campaigns")]:
                    r = await session.run(f"MATCH (n:{label}) RETURN count(n) AS cnt")
                    rec = await r.single()
                    counts[key] = rec["cnt"] if rec else 0
            return {"neo4j": "ok", **counts}
        except Exception as e:
            return {"neo4j": "error", "detail": str(e)}


# ── Singleton ─────────────────────────────────────────────────────────
db = GraphDB()


@asynccontextmanager
async def lifespan(app: FastAPI):
    await db.connect()
    yield
    await db.close()


app = FastAPI(
    title="NeuroSales PRO v4 — Graph Service",
    description="Buyer Intent Knowledge Graph — Neo4j-backed with in-memory fallback",
    version="4.0.0",
    docs_url="/docs",
    lifespan=lifespan,
)


@app.get("/health", tags=["System"])
async def health():
    graph_health = await db.health()
    return {
        "status":    "ok" if graph_health.get("neo4j") in ("ok", "stub") else "degraded",
        "graph":     graph_health,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }

@app.post("/graph/company", tags=["Graph"])
async def upsert_company(body: CompanyNode = Body(...)):
    return {"status": "ok", "node": await db.upsert_company(body)}

@app.get("/graph/company/{domain:path}", tags=["Graph"])
async def get_company(domain: str):
    result = await db.get_company_full(domain)
    if not result:
        raise HTTPException(status_code=404, detail=f"Company '{domain}' not found in graph")
    return result

@app.get("/graph/companies/top", tags=["Graph"])
async def top_intent_companies(limit: int = 10):
    companies = await db.get_top_intent_companies(limit=limit)
    return {"companies": companies, "count": len(companies)}

@app.post("/graph/person", tags=["Graph"])
async def upsert_person(body: PersonNode = Body(...)):
    return {"status": "ok", "node": await db.upsert_person(body)}

@app.post("/graph/intent", tags=["Graph"])
async def upsert_intent(body: IntentNode = Body(...)):
    return {"status": "ok", "node": await db.upsert_intent(body)}

@app.post("/graph/campaign", tags=["Graph"])
async def upsert_campaign(body: CampaignNode = Body(...)):
    return {"status": "ok", "node": await db.upsert_campaign(body)}

@app.post("/graph/path", tags=["Graph"])
async def find_path(body: PathRequest = Body(...)):
    return await db.get_path(body.from_domain, body.to_domain, body.max_depth)

@app.post("/graph/score", tags=["Graph"])
async def score_company(body: ICPScoreRequest = Body(...)):
    return await db.icp_score(body)

@app.post("/graph/ingest", tags=["Graph"])
async def bulk_ingest(body: BulkIngestRequest = Body(...)):
    """
    Bulk-ingest a full ProspectIntelligence object.
    Called automatically by the orchestration pipeline after research completes.
    """
    result = await db.bulk_ingest(body)
    return {"status": "ok", "ingested": result}
