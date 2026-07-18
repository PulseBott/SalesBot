"""
services/outreach/main.py
──────────────────────────
NeuroSales PRO v4 — Outreach Service :8004

Handles email delivery via Resend (primary) or SendGrid (fallback).
Falls back to structured logging when no API keys are present —
perfect for demos and local development.

Routes:
  POST /outreach/send          Send a single email immediately
  POST /outreach/schedule      Schedule an email (stored, sent at send_at time)
  POST /outreach/webhook       Receive delivery/open/click webhooks
  GET  /outreach/campaigns     List all campaigns
  GET  /outreach/campaigns/{id} Get campaign + emails
  GET  /outreach/stats         Aggregate delivery stats
  GET  /health                 Health check
"""

import json
import logging
import os
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi import Body
from pydantic import BaseModel, EmailStr, Field

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("NeuroSales.Outreach")

RESEND_API_KEY   = os.getenv("RESEND_API_KEY", "")
SENDGRID_API_KEY = os.getenv("SENDGRID_API_KEY", "")
FROM_EMAIL       = os.getenv("FROM_EMAIL", "noreply@neurosales.ai")
FROM_NAME        = os.getenv("FROM_NAME",  "NeuroSales")

app = FastAPI(
    title="NeuroSales PRO v4 — Outreach Service",
    description="Email delivery — Resend / SendGrid / log-mode fallback",
    version="4.0.0",
    docs_url="/docs",
)

# ── In-memory store (swappable for Redis/Postgres in production) ──────
_campaigns: Dict[str, Dict] = {}    # campaign_id → {meta, emails:[]}
_emails:    Dict[str, Dict] = {}    # email_id    → email record
_stats = {"sent": 0, "delivered": 0, "opened": 0, "clicked": 0, "bounced": 0, "failed": 0}


# ════════════════════════════════════════════════════════════════════
# PYDANTIC MODELS
# ════════════════════════════════════════════════════════════════════

class SendEmailRequest(BaseModel):
    to_email:    str
    to_name:     str       = ""
    subject:     str
    body_html:   str       = ""
    body_text:   str       = ""
    campaign_id: str       = ""
    reply_to:    str       = ""
    tags:        List[str] = []
    metadata:    Dict[str, Any] = {}


class ScheduleEmailRequest(SendEmailRequest):
    send_at: str   # ISO 8601  e.g. "2026-06-04T09:00:00Z"


class WebhookEvent(BaseModel):
    event:    str            # delivered | opened | clicked | bounced | spam
    email_id: str
    timestamp: str           = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    metadata: Dict[str, Any] = {}


# ════════════════════════════════════════════════════════════════════
# DELIVERY BACKENDS
# ════════════════════════════════════════════════════════════════════

async def _send_via_resend(req: SendEmailRequest) -> Dict:
    payload = {
        "from":    f"{FROM_NAME} <{FROM_EMAIL}>",
        "to":      [req.to_email],
        "subject": req.subject,
        "text":    req.body_text or _html_to_text(req.body_html),
    }
    if req.body_html:
        payload["html"] = req.body_html
    if req.reply_to:
        payload["reply_to"] = req.reply_to

    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(
            "https://api.resend.com/emails",
            headers={"Authorization": f"Bearer {RESEND_API_KEY}",
                     "Content-Type": "application/json"},
            json=payload,
        )
    if resp.status_code not in (200, 201):
        raise RuntimeError(f"Resend error {resp.status_code}: {resp.text[:200]}")
    return resp.json()


async def _send_via_sendgrid(req: SendEmailRequest) -> Dict:
    payload = {
        "personalizations": [{"to": [{"email": req.to_email, "name": req.to_name}]}],
        "from": {"email": FROM_EMAIL, "name": FROM_NAME},
        "subject": req.subject,
        "content": [
            {"type": "text/plain", "value": req.body_text or _html_to_text(req.body_html)},
        ],
    }
    if req.body_html:
        payload["content"].append({"type": "text/html", "value": req.body_html})

    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(
            "https://api.sendgrid.com/v3/mail/send",
            headers={"Authorization": f"Bearer {SENDGRID_API_KEY}",
                     "Content-Type": "application/json"},
            json=payload,
        )
    if resp.status_code not in (200, 202):
        raise RuntimeError(f"SendGrid error {resp.status_code}: {resp.text[:200]}")
    return {"id": resp.headers.get("X-Message-Id", "unknown")}


def _send_log_mode(req: SendEmailRequest) -> Dict:
    """No API keys configured — log the email instead."""
    msg_id = f"log-{uuid.uuid4().hex[:12]}"
    logger.info(
        "\n" + "─" * 60 +
        f"\n  📧  LOG-MODE EMAIL (no delivery key configured)"
        f"\n  To     : {req.to_name} <{req.to_email}>"
        f"\n  Subject: {req.subject}"
        f"\n  Body   :\n{(req.body_text or _html_to_text(req.body_html))[:400]}"
        "\n" + "─" * 60
    )
    return {"id": msg_id, "mode": "log"}


async def _deliver(req: SendEmailRequest) -> Dict:
    """Try Resend → SendGrid → log-mode."""
    if RESEND_API_KEY:
        try:
            return await _send_via_resend(req)
        except Exception as e:
            logger.warning(f"Resend failed: {e} — trying SendGrid")
    if SENDGRID_API_KEY:
        try:
            return await _send_via_sendgrid(req)
        except Exception as e:
            logger.warning(f"SendGrid failed: {e} — falling back to log mode")
    return _send_log_mode(req)


def _html_to_text(html: str) -> str:
    """Very basic HTML → plain text."""
    import re
    text = re.sub(r"<br\s*/?>", "\n", html, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", "", text)
    return text.strip()


def _record_email(email_id, req, provider_id, status, campaign_id, scheduled_at=None) -> Dict:
    record = {
        "email_id":    email_id,
        "provider_id": provider_id,
        "to_email":    req.to_email,
        "to_name":     req.to_name,
        "subject":     req.subject,
        "campaign_id": campaign_id,
        "status":      status,
        "sent_at":     datetime.now(timezone.utc).isoformat() if status == "sent" else None,
        "scheduled_at":scheduled_at,
        "created_at":  datetime.now(timezone.utc).isoformat(),
        "events":      [],
        "tags":        req.tags,
        "metadata":    req.metadata,
    }
    _emails[email_id] = record

    # attach to campaign
    if campaign_id:
        if campaign_id not in _campaigns:
            _campaigns[campaign_id] = {
                "campaign_id": campaign_id,
                "created_at":  datetime.now(timezone.utc).isoformat(),
                "email_ids":   [],
            }
        _campaigns[campaign_id]["email_ids"].append(email_id)
    return record


# ════════════════════════════════════════════════════════════════════
# ENDPOINTS
# ════════════════════════════════════════════════════════════════════

@app.get("/health", tags=["System"])
async def health():
    mode = "resend" if RESEND_API_KEY else ("sendgrid" if SENDGRID_API_KEY else "log")
    return {
        "status": "ok",
        "delivery_mode": mode,
        "emails_sent": _stats["sent"],
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


@app.post("/outreach/send", tags=["Outreach"])
async def send_email(body: SendEmailRequest = Body(...)):
    """Send an email immediately."""
    email_id = str(uuid.uuid4())
    try:
        result = await _deliver(body)
        _stats["sent"] += 1
        record = _record_email(email_id, body, result.get("id", ""), "sent", body.campaign_id)
        logger.info(f"Email sent  id={email_id}  to={body.to_email}  subj={body.subject[:50]}")
        return {
            "status":       "sent",
            "email_id":     email_id,
            "provider_id":  result.get("id", ""),
            "to":           body.to_email,
            "subject":      body.subject,
            "delivery_mode": result.get("mode", "api"),
        }
    except Exception as e:
        logger.error(f"Email failed: {e}")
        _stats["failed"] += 1
        _record_email(email_id, body, "", "failed", body.campaign_id)
        raise HTTPException(status_code=502, detail=str(e))


@app.post("/outreach/schedule", tags=["Outreach"])
async def schedule_email(body: ScheduleEmailRequest = Body(...)):
    """
    Schedule an email for future delivery.
    (In production this would use Celery beat or a cron queue.
     For demo purposes we store it and mark it as 'scheduled'.)
    """
    email_id = str(uuid.uuid4())
    record   = _record_email(email_id, body, "", "scheduled", body.campaign_id, body.send_at)
    logger.info(f"Email scheduled  id={email_id}  send_at={body.send_at}  to={body.to_email}")
    return {
        "status":       "scheduled",
        "email_id":     email_id,
        "to":           body.to_email,
        "subject":      body.subject,
        "send_at":      body.send_at,
        "campaign_id":  body.campaign_id,
    }


@app.post("/outreach/webhook", tags=["Outreach"])
async def receive_webhook(body: WebhookEvent = Body(...)):
    """
    Receive delivery / engagement webhooks from Resend or SendGrid.
    Updates the email record and increments stats.
    """
    event_map = {
        "delivered": "delivered",
        "opened":    "opened",
        "clicked":   "clicked",
        "bounced":   "bounced",
        "spam":      "bounced",
    }
    stat_key = event_map.get(body.event, "")
    if stat_key and stat_key in _stats:
        _stats[stat_key] += 1

    # Update email record
    record = _emails.get(body.email_id)
    if record:
        record["events"].append({"event": body.event, "at": body.timestamp})
        if body.event == "delivered":
            record["status"] = "delivered"
        elif body.event in ("bounced", "spam"):
            record["status"] = "bounced"

    logger.info(f"Webhook  event={body.event}  email_id={body.email_id}")
    return {"status": "received", "event": body.event}


@app.get("/outreach/campaigns", tags=["Outreach"])
async def list_campaigns():
    campaigns = []
    for cid, camp in _campaigns.items():
        emails = [_emails[eid] for eid in camp["email_ids"] if eid in _emails]
        campaigns.append({
            **camp,
            "email_count": len(emails),
            "sent":        sum(1 for e in emails if e["status"] == "sent"),
            "delivered":   sum(1 for e in emails if e["status"] == "delivered"),
            "opened":      sum(1 for e in emails if any(ev["event"] == "opened"  for ev in e["events"])),
            "clicked":     sum(1 for e in emails if any(ev["event"] == "clicked" for ev in e["events"])),
        })
    return {"campaigns": campaigns, "total": len(campaigns)}


@app.get("/outreach/campaigns/{campaign_id}", tags=["Outreach"])
async def get_campaign(campaign_id: str):
    camp = _campaigns.get(campaign_id)
    if not camp:
        raise HTTPException(status_code=404, detail=f"Campaign '{campaign_id}' not found")
    emails = [_emails[eid] for eid in camp["email_ids"] if eid in _emails]
    return {**camp, "emails": emails}


@app.get("/outreach/stats", tags=["Outreach"])
async def get_stats():
    total = _stats["sent"] or 1
    return {
        "stats": _stats,
        "rates": {
            "delivery_rate": round(_stats["delivered"] / total, 3),
            "open_rate":     round(_stats["opened"]    / total, 3),
            "click_rate":    round(_stats["clicked"]   / total, 3),
            "bounce_rate":   round(_stats["bounced"]   / total, 3),
        },
        "total_emails": len(_emails),
        "total_campaigns": len(_campaigns),
    }
