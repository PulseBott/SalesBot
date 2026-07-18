"""
services/crm/main.py
──────────────────────
NeuroSales PRO v4 — CRM Adapter Service :8005

Provides a unified interface to external CRMs (HubSpot, Salesforce, Pipedrive).
Falls back to a complete in-memory CRM for hackathon / local demo use — so
the platform is fully functional with zero CRM credentials.

Routes:
  GET  /crm/auth/{provider}         OAuth2 redirect to provider
  GET  /crm/callback                OAuth2 callback (handles code exchange)
  GET  /crm/contacts                List / search contacts
  POST /crm/contacts                Create or update a contact
  GET  /crm/contacts/{id}           Get single contact
  POST /crm/contacts/{id}/activity  Log an activity (email sent, call, note)
  GET  /crm/deals                   List deals
  POST /crm/deals                   Create or update a deal
  GET  /crm/deals/{id}              Get single deal
  POST /crm/sync                    Sync a ProspectIntelligence result into CRM
  GET  /crm/history/{domain}        Pull interaction history for a domain
  GET  /health                      Health check
"""

import json
import logging
import os
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from fastapi import Body
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import RedirectResponse, JSONResponse
from pydantic import BaseModel, Field

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("NeuroSales.CRM")

HUBSPOT_CLIENT_ID     = os.getenv("HUBSPOT_CLIENT_ID", "")
HUBSPOT_CLIENT_SECRET = os.getenv("HUBSPOT_CLIENT_SECRET", "")
SALESFORCE_CLIENT_ID  = os.getenv("SALESFORCE_CLIENT_ID", "")
SALESFORCE_CLIENT_SECRET = os.getenv("SALESFORCE_CLIENT_SECRET", "")
GATEWAY_URL           = os.getenv("GATEWAY_URL", "http://gateway:8000")

# OAuth token store (in-memory; use Redis/DB in production)
_tokens: Dict[str, Dict] = {}   # provider → {access_token, refresh_token, ...}

# ── In-memory CRM store ───────────────────────────────────────────────
_contacts: Dict[str, Dict] = {}   # contact_id → contact
_deals:    Dict[str, Dict] = {}   # deal_id    → deal
_activities: List[Dict]   = []    # flat activity log

app = FastAPI(
    title="NeuroSales PRO v4 — CRM Adapter",
    description="Unified CRM interface — HubSpot / Salesforce / in-memory fallback",
    version="4.0.0",
    docs_url="/docs",
)


# ════════════════════════════════════════════════════════════════════
# PYDANTIC MODELS
# ════════════════════════════════════════════════════════════════════

class ContactRecord(BaseModel):
    contact_id:    Optional[str] = None
    domain:        str           = ""
    first_name:    str           = ""
    last_name:     str           = ""
    email:         str           = ""
    title:         str           = ""
    department:    str           = ""
    company_name:  str           = ""
    phone:         str           = ""
    linkedin_url:  str           = ""
    status:        str           = "cold"   # cold | warm | engaged | opportunity | customer
    tags:          List[str]     = []
    metadata:      Dict[str, Any]= {}
    created_at:    str           = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    updated_at:    str           = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class DealRecord(BaseModel):
    deal_id:      Optional[str] = None
    contact_id:   str           = ""
    domain:       str           = ""
    name:         str           = ""
    stage:        str           = "prospecting"   # prospecting | qualified | proposal | negotiation | closed_won | closed_lost
    value:        float         = 0.0
    currency:     str           = "USD"
    close_date:   str           = ""
    probability:  float         = 0.0
    notes:        str           = ""
    metadata:     Dict[str, Any]= {}
    created_at:   str           = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    updated_at:   str           = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class ActivityRecord(BaseModel):
    contact_id:   str
    activity_type: str           # email_sent | email_opened | call | meeting | note | linkedin
    subject:      str            = ""
    body:         str            = ""
    outcome:      str            = ""   # sent | replied | no_answer | interested | not_interested
    metadata:     Dict[str, Any] = {}


class SyncRequest(BaseModel):
    """Sync a ProspectIntelligence result (or subset) into CRM."""
    domain:           str
    company_name:     str           = ""
    decision_makers:  List[Dict]    = []
    pain_points:      List[Dict]    = []
    sales_opportunities: List[Dict] = []
    outreach_drafts:  Dict[str, Any]= {}
    strategy:         Dict[str, Any]= {}


# ════════════════════════════════════════════════════════════════════
# OAUTH HELPERS
# ════════════════════════════════════════════════════════════════════

OAUTH_CONFIGS = {
    "hubspot": {
        "auth_url":  "https://app.hubspot.com/oauth/authorize",
        "token_url": "https://api.hubapi.com/oauth/v1/token",
        "scope":     "crm.objects.contacts.write crm.objects.deals.write",
        "client_id": lambda: HUBSPOT_CLIENT_ID,
    },
    "salesforce": {
        "auth_url":  "https://login.salesforce.com/services/oauth2/authorize",
        "token_url": "https://login.salesforce.com/services/oauth2/token",
        "scope":     "api refresh_token",
        "client_id": lambda: SALESFORCE_CLIENT_ID,
    },
}


@app.get("/crm/auth/{provider}", tags=["OAuth"])
async def crm_auth(provider: str):
    """Redirect user to OAuth provider for authorization."""
    cfg = OAUTH_CONFIGS.get(provider)
    if not cfg:
        raise HTTPException(status_code=400, detail=f"Unknown provider '{provider}'. Supported: hubspot, salesforce")
    client_id = cfg["client_id"]()
    if not client_id:
        # No credentials configured — return info response
        return JSONResponse({
            "provider":  provider,
            "status":    "not_configured",
            "message":   f"{provider.upper()}_CLIENT_ID not set. Add it to .env to enable OAuth.",
            "demo_mode": True,
        })
    redirect_uri = f"{GATEWAY_URL}/api/v1/crm/callback?provider={provider}"
    url = (
        f"{cfg['auth_url']}?"
        f"client_id={client_id}&"
        f"redirect_uri={redirect_uri}&"
        f"scope={cfg['scope']}&"
        f"response_type=code"
    )
    return RedirectResponse(url)


@app.get("/crm/callback", tags=["OAuth"])
async def crm_callback(request: Request):
    """Handle OAuth callback and exchange code for tokens."""
    params   = dict(request.query_params)
    provider = params.get("provider", "hubspot")
    code     = params.get("code", "")
    if not code:
        return JSONResponse({"error": "No code in callback", "params": params}, status_code=400)

    # In a real implementation, exchange `code` for tokens here.
    # For demo, store a placeholder token.
    _tokens[provider] = {
        "access_token": f"demo-token-{provider}-{uuid.uuid4().hex[:8]}",
        "provider": provider,
        "connected_at": datetime.now(timezone.utc).isoformat(),
    }
    logger.info(f"CRM OAuth callback received for {provider}")
    return JSONResponse({"status": "connected", "provider": provider, "demo": True})


# ════════════════════════════════════════════════════════════════════
# CONTACTS
# ════════════════════════════════════════════════════════════════════

@app.get("/crm/contacts", tags=["CRM"])
async def list_contacts(domain: str = "", status: str = "", limit: int = 50):
    contacts = list(_contacts.values())
    if domain:
        contacts = [c for c in contacts if c.get("domain") == domain]
    if status:
        contacts = [c for c in contacts if c.get("status") == status]
    contacts.sort(key=lambda c: c.get("updated_at", ""), reverse=True)
    return {"contacts": contacts[:limit], "total": len(contacts)}


@app.post("/crm/contacts", tags=["CRM"])
async def upsert_contact(body: ContactRecord = Body(...)):
    """Create or update a contact. Upserts by email if it already exists."""
    # Find existing by email
    existing = next((c for c in _contacts.values() if c.get("email") == body.email and body.email), None)
    if existing:
        contact_id = existing["contact_id"]
        existing.update({**body.model_dump(exclude={"contact_id", "created_at"}),
                         "contact_id": contact_id,
                         "updated_at": datetime.now(timezone.utc).isoformat()})
        _contacts[contact_id] = existing
        return {"status": "updated", "contact": existing}
    else:
        contact_id = body.contact_id or str(uuid.uuid4())
        record = {**body.model_dump(), "contact_id": contact_id}
        _contacts[contact_id] = record
        return {"status": "created", "contact": record}


@app.get("/crm/contacts/{contact_id}", tags=["CRM"])
async def get_contact(contact_id: str):
    c = _contacts.get(contact_id)
    if not c:
        raise HTTPException(status_code=404, detail=f"Contact '{contact_id}' not found")
    acts = [a for a in _activities if a.get("contact_id") == contact_id]
    deals = [d for d in _deals.values() if d.get("contact_id") == contact_id]
    return {"contact": c, "activities": acts, "deals": deals}


@app.post("/crm/contacts/{contact_id}/activity", tags=["CRM"])
async def log_activity(contact_id: str, body: ActivityRecord = Body(...)):
    if contact_id not in _contacts:
        raise HTTPException(status_code=404, detail=f"Contact '{contact_id}' not found")
    record = {
        **body.model_dump(),
        "activity_id": str(uuid.uuid4()),
        "contact_id": contact_id,
        "logged_at": datetime.now(timezone.utc).isoformat(),
    }
    _activities.append(record)
    # Update contact status if reply received
    if body.outcome in ("replied", "interested"):
        _contacts[contact_id]["status"] = "engaged"
        _contacts[contact_id]["updated_at"] = datetime.now(timezone.utc).isoformat()
    logger.info(f"Activity logged  contact={contact_id}  type={body.activity_type}  outcome={body.outcome}")
    return {"status": "logged", "activity": record}


# ════════════════════════════════════════════════════════════════════
# DEALS
# ════════════════════════════════════════════════════════════════════

@app.get("/crm/deals", tags=["CRM"])
async def list_deals(domain: str = "", stage: str = ""):
    deals = list(_deals.values())
    if domain:
        deals = [d for d in deals if d.get("domain") == domain]
    if stage:
        deals = [d for d in deals if d.get("stage") == stage]
    deals.sort(key=lambda d: d.get("value", 0), reverse=True)
    return {"deals": deals, "total": len(deals),
            "pipeline_value": sum(d.get("value", 0) for d in deals if d.get("stage") not in ("closed_lost",))}


@app.post("/crm/deals", tags=["CRM"])
async def upsert_deal(body: DealRecord = Body(...)):
    deal_id = body.deal_id or str(uuid.uuid4())
    record  = {**body.model_dump(), "deal_id": deal_id,
                "updated_at": datetime.now(timezone.utc).isoformat()}
    _deals[deal_id] = record
    return {"status": "ok", "deal": record}


@app.get("/crm/deals/{deal_id}", tags=["CRM"])
async def get_deal(deal_id: str):
    d = _deals.get(deal_id)
    if not d:
        raise HTTPException(status_code=404, detail=f"Deal '{deal_id}' not found")
    return d


# ════════════════════════════════════════════════════════════════════
# SYNC — import ProspectIntelligence into CRM
# ════════════════════════════════════════════════════════════════════

@app.post("/crm/sync", tags=["CRM"])
async def sync_prospect(body: SyncRequest = Body(...)):
    """
    Sync a research result into CRM contacts + deal.
    Called by the orchestration agent after the pipeline completes.
    """
    created_contacts = []
    for dm in body.decision_makers[:6]:
        title_slug = dm.get("title", "").lower().replace(" ", "_")[:30]
        record = ContactRecord(
            domain=body.domain,
            first_name=dm.get("likely_name", "").split()[0] if dm.get("likely_name") else "",
            last_name=" ".join(dm.get("likely_name", "").split()[1:]) if dm.get("likely_name") else "",
            title=dm.get("title", ""),
            department=dm.get("department", ""),
            company_name=body.company_name,
            status="cold",
            tags=["neurosales", body.domain],
            metadata={
                "buying_influence": dm.get("buying_influence", ""),
                "outreach_angle":   dm.get("outreach_angle", ""),
                "email_pattern":    dm.get("email_pattern", ""),
                "confidence":       dm.get("confidence", 0),
                "synced_from":      "neurosales_pipeline",
            }
        )
        result = await upsert_contact(record)
        created_contacts.append(result["contact"]["contact_id"])

    # Create a deal if there are sales opportunities
    deal_id = None
    if body.sales_opportunities:
        top_opp = body.sales_opportunities[0]
        intent_score = top_opp.get("buyer_intent_score", 0.5)
        deal = DealRecord(
            contact_id=created_contacts[0] if created_contacts else "",
            domain=body.domain,
            name=f"{body.company_name or body.domain} — Outreach",
            stage="prospecting",
            value=0.0,
            probability=round(intent_score * 100),
            notes=top_opp.get("recommended_approach", ""),
            metadata={
                "channel":          body.strategy.get("channel", "email"),
                "tone":             body.strategy.get("tone", ""),
                "pain_points":      [p.get("description", "")[:100] for p in body.pain_points[:3]],
                "intent_score":     intent_score,
            },
        )
        deal_result = await upsert_deal(deal)
        deal_id = deal_result["deal"]["deal_id"]

    logger.info(f"CRM sync  domain={body.domain}  contacts={len(created_contacts)}  deal={deal_id}")
    return {
        "status":           "synced",
        "domain":           body.domain,
        "contacts_created": len(created_contacts),
        "contact_ids":      created_contacts,
        "deal_id":          deal_id,
    }


# ════════════════════════════════════════════════════════════════════
# HISTORY — pull past interactions for a domain
# ════════════════════════════════════════════════════════════════════

@app.get("/crm/history/{domain}", tags=["CRM"])
async def get_history(domain: str):
    """Get all contacts, deals, and activities for a domain."""
    contacts = [c for c in _contacts.values() if c.get("domain") == domain]
    contact_ids = {c["contact_id"] for c in contacts}
    deals       = [d for d in _deals.values() if d.get("domain") == domain]
    acts        = [a for a in _activities if a.get("contact_id") in contact_ids]

    return {
        "domain":     domain,
        "contacts":   contacts,
        "deals":      deals,
        "activities": acts,
        "summary": {
            "total_contacts":   len(contacts),
            "total_deals":      len(deals),
            "total_activities": len(acts),
            "engaged_contacts": sum(1 for c in contacts if c.get("status") == "engaged"),
            "status":           contacts[0]["status"] if contacts else "new",
            "previous_interactions": [
                {"type": a["activity_type"], "outcome": a.get("outcome", ""), "at": a["logged_at"]}
                for a in acts[-10:]
            ],
            "meetings_booked": sum(1 for a in acts if a["activity_type"] == "meeting"),
        }
    }


@app.get("/health", tags=["System"])
async def health():
    connected = [p for p, t in _tokens.items() if t.get("access_token")]
    return {
        "status":             "ok",
        "mode":               "connected" if connected else "in_memory",
        "connected_providers":connected,
        "contacts":           len(_contacts),
        "deals":              len(_deals),
        "activities":         len(_activities),
        "timestamp":          datetime.now(timezone.utc).isoformat(),
    }
