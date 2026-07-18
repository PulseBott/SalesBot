"""
neurosales/agents/orchestration.py
────────────────────────────────────
OrchestrationAgent: production-grade outreach lifecycle management.

Responsibilities:
  - Send timing (timezone-aware, staggered)
  - Engagement signal detection
  - Reply classification
  - CRM state updates
  - Sequence adjustment (continue / pause / accelerate / stop)
  - Spam risk scoring
  - Token budget + prompt cache management

Token optimization:
  - Rule-based tools: 0 LLM calls (triggers, risk, CRM)
  - LLM tools: gpt-4o-mini only (classify, schedule, adjust)
  - Premium fallback available but off by default
  - Async semaphore limits concurrent LLM calls
  - SHA-256 prompt cache with 30-min TTL
"""

import asyncio
import os
import hashlib
import json
import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from openai import AsyncOpenAI
from tenacity import (
    before_sleep_log,
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from neurosales.core.config import settings
from neurosales.core.llm import safe_json_parse
from neurosales.schemas.models import (
    CRMHistory,
    EmailSequence,
    OrchestrationOutput,
    OrchestrationRequest,
    ProspectEngagementSignals,
    ProspectStatus,
    ReplyClass,
)

logger = logging.getLogger("NeuroSales.Orchestration")

# ── Async OpenAI client (OpenRouter) ─────────────────────────────────
async_openai = AsyncOpenAI(
    api_key=settings.openrouter_api_key,
    base_url="https://openrouter.ai/api/v1",
    timeout=35.0,
)

_ORCH_MODEL_CHEAP   = settings.model_fast
_ORCH_MODEL_PREMIUM = settings.model_premium
_ORCH_SEMAPHORE     = asyncio.Semaphore(settings.orch_max_concurrent)


# ════════════════════════════════════════════════════════════════════
# TOKEN BUDGET MANAGER
# ════════════════════════════════════════════════════════════════════

class TokenBudgetManager:
    MAX_INPUT_TOKENS  = 3_000
    MAX_OUTPUT_TOKENS = 800

    _COST_TABLE = {
        "openai/gpt-4o-mini": (0.15, 0.60),
        "openai/gpt-4o":      (2.50, 10.00),
    }

    def __init__(self):
        self._used_today = 0
        self._day_reset  = time.strftime("%Y-%m-%d")
        self._call_count = 0
        self._cost_usd   = 0.0

    def _reset_if_new_day(self):
        today = time.strftime("%Y-%m-%d")
        if today != self._day_reset:
            self._used_today = 0
            self._day_reset  = today

    def check_budget(self, estimated_input: int) -> bool:
        self._reset_if_new_day()
        return (self._used_today + estimated_input) <= settings.orch_daily_token_budget

    def record(self, model: str, input_tokens: int, output_tokens: int):
        self._reset_if_new_day()
        total = input_tokens + output_tokens
        self._used_today += total
        self._call_count += 1
        in_rate, out_rate = self._COST_TABLE.get(model, (2.50, 10.00))
        self._cost_usd += (input_tokens / 1_000_000) * in_rate + (output_tokens / 1_000_000) * out_rate

    def summary(self) -> Dict[str, Any]:
        return {
            "used_today":    self._used_today,
            "daily_budget":  settings.orch_daily_token_budget,
            "pct_used":      round(self._used_today / settings.orch_daily_token_budget * 100, 1),
            "call_count":    self._call_count,
            "est_cost_usd":  round(self._cost_usd, 4),
        }


# ════════════════════════════════════════════════════════════════════
# PROMPT CACHE
# ════════════════════════════════════════════════════════════════════

class PromptCache:
    def __init__(self, ttl_seconds: int = None):
        self._store: Dict[str, str]   = {}
        self._ts:    Dict[str, float] = {}
        self._ttl    = ttl_seconds or settings.orch_cache_ttl_seconds
        self._hits   = 0
        self._misses = 0

    def _key(self, prompt: str, model: str) -> str:
        return hashlib.sha256(f"{model}||{prompt}".encode()).hexdigest()[:20]

    def get(self, prompt: str, model: str) -> Optional[str]:
        k = self._key(prompt, model)
        if k in self._store and (time.time() - self._ts[k]) < self._ttl:
            self._hits += 1
            return self._store[k]
        self._misses += 1
        return None

    def set(self, prompt: str, model: str, response: str):
        k = self._key(prompt, model)
        self._store[k] = response
        self._ts[k]    = time.time()

    def stats(self) -> Dict[str, int]:
        return {"hits": self._hits, "misses": self._misses, "cached_entries": len(self._store)}


# Module-level singletons
token_budget = TokenBudgetManager()
prompt_cache = PromptCache()


# ════════════════════════════════════════════════════════════════════
# CONTEXT COMPRESSION UTILITIES  (0 tokens)
# ════════════════════════════════════════════════════════════════════

def trim_context(text: str, max_chars: int = 800) -> str:
    if not text: return ""
    text = text.strip()
    if len(text) <= max_chars: return text
    return text[:max_chars].rsplit(" ", 1)[0] + " …[trimmed]"


def summarize_thread(emails: List[Dict], max_emails: int = 3) -> str:
    if not emails: return "(no prior emails)"
    return "\n".join(
        f"Email {i}: subj='{e.get('subject_line', e.get('subject',''))[:60]}' | "
        f"body='{trim_context(e.get('body',''), 120)}'"
        for i, e in enumerate(emails[-max_emails:], 1)
    )


def compress_crm(crm: CRMHistory, max_items: int = 3) -> str:
    lines = [f"status={crm.status.value}", f"meetings_booked={crm.meetings_booked}"]
    if crm.previous_interactions:
        lines.append("recent: " + " | ".join(crm.previous_interactions[-max_items:]))
    return "; ".join(lines)


# ════════════════════════════════════════════════════════════════════
# ASYNC LLM CALLER  (semaphore + budget + cache)
# ════════════════════════════════════════════════════════════════════

@retry(
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=1, min=2, max=30),
    retry=retry_if_exception_type(Exception),
    before_sleep=before_sleep_log(logger, logging.WARNING),
    reraise=True,
)
async def _call_llm(
    prompt: str,
    model: str,
    max_tokens: int = 400,
    use_cache: bool = True,
) -> str:
    if use_cache:
        cached = prompt_cache.get(prompt, model)
        if cached is not None:
            return cached

    est_input = len(prompt) // 4
    if not token_budget.check_budget(est_input):
        logger.warning("[Budget] Daily budget exhausted — returning stub")
        return json.dumps({"error": "budget_exhausted", "fallback": True})

    async with _ORCH_SEMAPHORE:
        t0 = time.time()
        resp = await async_openai.chat.completions.create(
            model=model,
            messages=[{"role": "user", "content": prompt}],
            max_tokens=min(max_tokens, token_budget.MAX_OUTPUT_TOKENS),
            temperature=0.1,
            response_format={"type": "json_object"},
        )
        content = resp.choices[0].message.content or "{}"
        usage   = resp.usage
        token_budget.record(
            model,
            usage.prompt_tokens if usage else est_input,
            usage.completion_tokens if usage else len(content) // 4,
        )
        logger.info(f"[LLM] {model} | {time.time()-t0:.1f}s")

    if use_cache:
        prompt_cache.set(prompt, model, content)
    return content


async def _call_with_fallback(
    prompt: str,
    prefer_premium: bool = False,
    max_tokens: int = 400,
    use_cache: bool = True,
) -> str:
    model = _ORCH_MODEL_PREMIUM if prefer_premium else _ORCH_MODEL_CHEAP
    try:
        return await _call_llm(prompt, model, max_tokens, use_cache)
    except Exception as e:
        if prefer_premium:
            try:
                return await _call_llm(prompt, _ORCH_MODEL_CHEAP, max_tokens, use_cache)
            except Exception:
                pass
        return json.dumps({"error": str(e), "fallback": True})


# ════════════════════════════════════════════════════════════════════
# TOOLS
# ════════════════════════════════════════════════════════════════════

async def email_scheduler_tool(
    sequence: EmailSequence,
    signals: ProspectEngagementSignals,
    timezone_str: str = "UTC",
) -> List[str]:
    """LLM-powered send time optimizer. Uses cheap model."""
    n_remaining = max(0, len(sequence.emails) - sequence.current_step)
    prompt = f"""You are an email timing optimizer. Return ONLY valid JSON.

Context:
- current_step: {sequence.current_step}/{len(sequence.emails)}
- last_sent_at: {sequence.last_sent_at or 'never'}
- engagement_score: {sequence.engagement_score:.2f}
- opens={signals.opens} clicks={signals.clicks} replies={signals.replies}
- prospect_timezone: {timezone_str}
- emails_remaining: {n_remaining}

Rules:
- Never send > 1 email/day to same prospect
- Optimal B2B windows: Tue-Thu 8-10am or 1-3pm local time
- If engagement_score < 0.2, add 3-day buffer
- If replies > 0, send follow-up within 24h
- Never send on weekends unless reply received

Return JSON: {{"send_times": ["<ISO8601>", ...], "reasoning": "<brief>"}}"""

    raw    = await _call_with_fallback(prompt, max_tokens=200)
    parsed = safe_json_parse(raw, {})
    times  = parsed.get("send_times", [])

    if not times:
        base       = datetime.now(timezone.utc).replace(hour=9, minute=0, second=0, microsecond=0)
        days_ahead = 1 if base.weekday() < 4 else (7 - base.weekday())
        times      = [(base + timedelta(days=days_ahead)).isoformat()]
    return times


def engagement_trigger_tool(signals: ProspectEngagementSignals) -> List[str]:
    """Pure rule-based trigger detection — 0 tokens."""
    triggers = []
    if signals.opens   >= 3: triggers.append("high_open_rate")
    if signals.clicks  >= 2: triggers.append("link_click_detected")
    if signals.replies >= 1: triggers.append("reply_received")
    if signals.opens == 0 and signals.replies == 0:
        triggers.append("full_inactivity")
    rt = signals.reply_text.lower()
    if any(w in rt for w in ["unsubscribe", "remove me", "opt out", "stop emailing"]):
        triggers.append("unsubscribe_requested")
    if any(w in rt for w in ["bounced", "delivery failed", "no such user", "invalid address"]):
        triggers.append("hard_bounce")
    return triggers or ["no_trigger"]


async def reply_classifier_tool(reply_text: str) -> ReplyClass:
    """LLM reply classification + rule-based override."""
    if not reply_text.strip():
        return ReplyClass.NO_REPLY

    rt = reply_text.lower()
    if any(w in rt for w in ["unsubscribe", "remove me", "opt out"]):
        return ReplyClass.UNSUBSCRIBE
    if any(w in rt for w in ["bounced", "no such user", "delivery failed"]):
        return ReplyClass.BOUNCE
    if any(w in rt for w in ["let's meet", "schedule a call", "book a time", "calendar"]):
        return ReplyClass.MEETING_INTENT

    prompt = f"""Classify this B2B sales reply into exactly one category.
Reply: {trim_context(reply_text, 300)}

Categories: positive, neutral, negative, interested, not_interested, meeting_intent, objection, unsubscribe, bounce

Return ONLY JSON: {{"classification": "<category>", "confidence": 0.0}}"""

    raw    = await _call_with_fallback(prompt, max_tokens=60)
    parsed = safe_json_parse(raw, {})
    label  = parsed.get("classification", "neutral").lower().replace(" ", "_")
    try:
        return ReplyClass(label)
    except ValueError:
        return ReplyClass.NEUTRAL


def crm_updater_tool(
    crm: CRMHistory,
    signals: ProspectEngagementSignals,
    reply_class: ReplyClass,
    sequence: EmailSequence,
) -> List[str]:
    """Generate CRM task list — 0 tokens, pure logic."""
    tasks = []
    now   = datetime.now(timezone.utc).isoformat()

    if reply_class == ReplyClass.MEETING_INTENT:
        tasks += [
            f"UPDATE_STATUS prospect_id={sequence.prospect_id} new_status=meeting_set",
            f"CREATE_TASK type=send_calendar_invite due={now}",
        ]
    elif reply_class == ReplyClass.UNSUBSCRIBE:
        tasks += [
            f"UPDATE_STATUS prospect_id={sequence.prospect_id} new_status=unsubscribed",
            "FLAG_DO_NOT_CONTACT",
        ]
    elif reply_class in (ReplyClass.POSITIVE, ReplyClass.INTERESTED):
        tasks += [
            f"UPDATE_STATUS prospect_id={sequence.prospect_id} new_status=engaged",
            "ASSIGN_TO_AE priority=high",
        ]
    elif reply_class == ReplyClass.NEGATIVE:
        tasks.append(f"UPDATE_STATUS prospect_id={sequence.prospect_id} new_status=disqualified")
    elif reply_class == ReplyClass.BOUNCE:
        tasks += ["FLAG_INVALID_EMAIL", "PAUSE_SEQUENCE reason=hard_bounce"]

    tasks.append(f"LOG_ENGAGEMENT opens={signals.opens} clicks={signals.clicks} replies={signals.replies} ts={now}")
    new_score = min(1.0, signals.opens * 0.1 + signals.clicks * 0.2 + signals.replies * 0.5)
    tasks.append(f"UPDATE_SCORE prospect_id={sequence.prospect_id} score={new_score:.2f}")
    return tasks


async def sequence_adjuster_tool(
    sequence: EmailSequence,
    signals: ProspectEngagementSignals,
    crm: CRMHistory,
    reply_class: ReplyClass,
    triggers: List[str],
) -> Dict[str, Any]:
    """LLM-powered sequence adjustment decision."""
    prompt = f"""You are a B2B outreach sequence optimizer. Return ONLY JSON.

Sequence state:
- step: {sequence.current_step}/{len(sequence.emails)}
- engagement_score: {sequence.engagement_score:.2f}
- reply_classification: {reply_class.value}
- active_triggers: {triggers}
- crm: {compress_crm(crm)}
- recent_emails: {summarize_thread(sequence.emails, max_emails=2)}
- opens={signals.opens} clicks={signals.clicks} replies={signals.replies}

Decision rules:
- PAUSE if: unsubscribe / hard_bounce / meetings_booked > 0
- SKIP_STEP if: already replied
- ACCELERATE if: high_open_rate + clicks >= 2
- CONTINUE if: inactivity < 7 days
- STOP if: engagement_score < 0.05 AND step > 3

Return JSON:
{{"action": "continue|pause|skip_step|accelerate|stop",
  "next_step": 0,
  "pause_conditions": [],
  "reasoning": "<max 50 words>"}}"""

    raw    = await _call_with_fallback(prompt, max_tokens=180)
    parsed = safe_json_parse(raw, {})
    if "action" not in parsed:
        parsed["action"]    = "continue"
        parsed["next_step"] = sequence.current_step + 1
    return parsed


def risk_scorer_tool(
    sequence: EmailSequence,
    signals: ProspectEngagementSignals,
    triggers: List[str],
) -> float:
    """Pure-logic spam risk score — 0 tokens. Returns 0.0 (safe) – 1.0 (high risk)."""
    score = 0.0
    if "unsubscribe_requested" in triggers: score += 0.5
    if "hard_bounce"           in triggers: score += 0.4
    if "full_inactivity"       in triggers: score += 0.2
    if sequence.current_step   >= 5:        score += 0.15
    if sequence.engagement_score < 0.05:    score += 0.15
    if signals.opens == 0 and sequence.current_step >= 3: score += 0.1
    return min(1.0, round(score, 2))


# ════════════════════════════════════════════════════════════════════
# ORCHESTRATION AGENT
# ════════════════════════════════════════════════════════════════════

class OrchestrationAgent:
    """
    Production-grade Orchestration Agent for NeuroSales PRO v4.

    Token flow per prospect cycle:
      Rule-based (0 tokens): triggers, risk, CRM update
      LLM (cheap model)    : reply_classifier ~80in/30out
                             email_scheduler  ~150in/60out
                             sequence_adjuster~200in/80out
      Total: ~430 input + 170 output ≈ $0.00017 at gpt-4o-mini rates
    """

    def __init__(self):
        self.logger = logging.getLogger("NeuroSales.OrchestrationAgent")
        self._trace: List[str] = []

    def _log(self, msg: str):
        self.logger.info(msg)
        self._trace.append(f"[{time.strftime('%H:%M:%S')}] {msg}")

    async def run_cycle(self, request: OrchestrationRequest) -> OrchestrationOutput:
        """Execute one full orchestration cycle for a prospect."""
        seq     = request.sequence
        signals = request.signals
        crm     = request.crm
        tz      = request.timezone

        self._log(f"[{seq.prospect_id}] Starting cycle | step={seq.current_step}")
        t0 = time.time()

        # ── Step 1: Rule-based tools (0 tokens) ──────────────────────
        triggers             = engagement_trigger_tool(signals)
        risk                 = risk_scorer_tool(seq, signals, triggers)
        crm_tasks_initial    = crm_updater_tool(crm, signals, ReplyClass.NO_REPLY, seq)

        self._log(f"[{seq.prospect_id}] Triggers={triggers} | risk={risk:.2f}")

        # High-risk early exit — skip all LLM calls
        if risk >= 0.8:
            self._log(f"[{seq.prospect_id}] HIGH RISK — pausing, skipping LLM calls")
            return OrchestrationOutput(
                send_times=[], trigger_rules=triggers,
                crm_tasks=crm_tasks_initial + ["PAUSE_SEQUENCE reason=high_risk"],
                pause_conditions=["risk_score_too_high"],
                reply_classification=ReplyClass.NO_REPLY,
                next_action="Manual review required — risk score too high",
                risk_score=risk,
            )

        # ── Step 2: LLM tools (concurrent, semaphore-controlled) ─────
        reply_class, send_times = await asyncio.gather(
            reply_classifier_tool(signals.reply_text),
            email_scheduler_tool(seq, signals, tz),
        )
        self._log(f"[{seq.prospect_id}] reply_class={reply_class.value} | send_times={send_times}")

        adj       = await sequence_adjuster_tool(seq, signals, crm, reply_class, triggers)
        crm_tasks = crm_updater_tool(crm, signals, reply_class, seq)

        # ── Step 3: Determine next action ────────────────────────────
        action      = adj.get("action", "continue")
        pause_conds = adj.get("pause_conditions", [])

        if action in ("pause", "stop"):
            send_times  = []
            pause_conds = pause_conds or [action]

        next_action = self._build_next_action(action, reply_class, adj.get("next_step", seq.current_step + 1), seq)
        self._log(f"[{seq.prospect_id}] Cycle done in {time.time()-t0:.2f}s | action={action}")

        return OrchestrationOutput(
            send_times=send_times, trigger_rules=triggers,
            crm_tasks=crm_tasks, pause_conditions=pause_conds,
            reply_classification=reply_class,
            next_action=next_action, risk_score=risk,
        )

    def _build_next_action(
        self, action: str, reply_class: ReplyClass, next_step: int, seq: EmailSequence
    ) -> str:
        if action == "stop":            return "STOP sequence — prospect is cold beyond recovery"
        if action == "pause":           return "PAUSE sequence — awaiting manual review"
        if reply_class == ReplyClass.MEETING_INTENT: return "BOOK meeting — send calendar link immediately"
        if reply_class == ReplyClass.UNSUBSCRIBE:    return "REMOVE — mark do-not-contact"
        if reply_class == ReplyClass.POSITIVE:       return "ESCALATE to AE — high-quality reply"
        if reply_class == ReplyClass.OBJECTION:      return f"SEND objection-handling email (step {next_step})"
        if action == "accelerate":      return f"ACCELERATE — send next email sooner (step {next_step})"
        remaining = len(seq.emails) - next_step
        if remaining <= 0:              return "COMPLETE sequence — move to nurture track"
        return f"CONTINUE sequence — send email step {next_step} at scheduled time"

    async def run_batch(
        self,
        requests: List[OrchestrationRequest],
        max_concurrent: int = 3,
    ) -> List[Optional[OrchestrationOutput]]:
        """Process multiple prospects concurrently."""
        sem = asyncio.Semaphore(max_concurrent)
        async def _safe_run(req):
            async with sem:
                return await self.run_cycle(req)
        results = await asyncio.gather(*[_safe_run(r) for r in requests], return_exceptions=True)
        outputs = []
        for r, res in zip(requests, results):
            if isinstance(res, Exception):
                self.logger.error(f"[Batch] {r.sequence.prospect_id} failed: {res}")
                outputs.append(None)
            else:
                outputs.append(res)
        return outputs

    def get_trace(self) -> List[str]:
        return list(self._trace)

    def print_token_report(self):
        s = token_budget.summary()
        c = prompt_cache.stats()
        print("\n" + "━" * 55)
        print("  📊 ORCHESTRATION TOKEN / COST REPORT")
        print("━" * 55)
        print(f"  Tokens used today : {s['used_today']:,} / {s['daily_budget']:,} ({s['pct_used']}%)")
        print(f"  API calls made    : {s['call_count']}")
        print(f"  Est. cost (USD)   : ${s['est_cost_usd']:.4f}")
        print(f"  Cache hits        : {c['hits']} | misses: {c['misses']}")
        print("━" * 55)


# ── Module-level singleton ────────────────────────────────────────────
orchestration_agent = OrchestrationAgent()


# ════════════════════════════════════════════════════════════════════
# FULL PIPELINE INTEGRATION
# ════════════════════════════════════════════════════════════════════

async def run_full_pipeline_with_orchestration(
    research_config: "ResearchInput",
    existing_crm_history: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Full NeuroSales PRO v4 pipeline:
    Research → Strategy → Copywriter → Orchestration

    Returns combined output dict.
    """
    from neurosales.schemas.models import ResearchInput
    from neurosales.agents.research import run_research_agent

    print("\n" + "═" * 65)
    print("  🧠 NeuroSales PRO v4 — Full Pipeline with Orchestration")
    print("═" * 65)

    prospect = await run_research_agent(research_config)
  
    # ── Ingest into Buyer Intent Graph ──────────────────────────────
    try:
        import httpx
        from neurosales.core.config import settings
        graph_url = os.getenv("GRAPH_URL", "http://localhost:8003")
 
        ingest_payload = {
            "domain":              prospect.target_domain,
            "company_profile":     prospect.company.model_dump(),
            "pain_points":         [p.model_dump() for p in prospect.pain_points],
            "decision_makers":     [d.model_dump() for d in prospect.decision_makers],
            "growth_signals":      [g.model_dump() for g in prospect.growth_signals],
            "recent_news":         [n.model_dump() for n in prospect.recent_news],
            "sales_opportunities": [s.model_dump() for s in prospect.sales_opportunities],
            "strategy":            getattr(prospect, "_strategy", {}),
        }
 
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(f"{graph_url}/graph/ingest", json=ingest_payload)
            if resp.status_code == 200:
                ingest_result = resp.json().get("ingested", {})
                print(f"   ✅ Graph ingest: {ingest_result.get('persons_created', 0)} persons, "
                      f"{ingest_result.get('intents_created', 0)} intents, "
                      f"intent_score={ingest_result.get('intent_score', 0):.2f}")
            else:
                print(f"   ⚠️  Graph ingest returned {resp.status_code} — continuing without graph")
    except Exception as e:
        print(f"   ⚠️  Graph ingest skipped: {e} — continuing without graph")


    drafts   = getattr(prospect, "_outreach_drafts", {})
    strategy = getattr(prospect, "_strategy", {})
    channel  = strategy.get("channel", "email")

    # Build email sequence from copywriter output
    email_list = []
    if channel == "multi-touch" and "email" in drafts:
        email_list.append(drafts["email"])
        email_list.append({"subject_line": "Quick follow-up",    "body": "[Follow-up 1 — to be personalized]"})
        email_list.append({"subject_line": "Last reach out",     "body": "[Break-up email — to be personalized]"})
    elif channel == "email":
        email_list.append(drafts)
        email_list.append({"subject_line": "Following up",       "body": "[Follow-up — to be personalized]"})
    else:
        email_list.append({"subject_line": "Outreach", "body": str(drafts)[:300]})

    prospect_id = prospect.target_domain.replace(".", "_")
    sequence = EmailSequence(
        prospect_id=prospect_id, emails=email_list,
        current_step=0, last_sent_at="", engagement_score=0.0,
    )

    print("\n[Phase 5] 🤖 Running Orchestration Agent...")
    signals  = ProspectEngagementSignals(opens=0, clicks=0, replies=0)
    crm_data = existing_crm_history or {}
    crm = CRMHistory(
        status=ProspectStatus(crm_data.get("status", "cold")),
        previous_interactions=crm_data.get("previous_interactions", [])[:5],
        meetings_booked=crm_data.get("meetings_booked", 0),
    )
    request = OrchestrationRequest(
        sequence=sequence, signals=signals, crm=crm, timezone="Asia/Kolkata",
    )
    orch_output = await orchestration_agent.run_cycle(request)

    print(f"   ✅ Orchestration complete")
    print(f"      Next action : {orch_output.next_action}")
    print(f"      Risk score  : {orch_output.risk_score:.2f}")
    print(f"      Send times  : {orch_output.send_times}")
    print(f"      CRM tasks   ({len(orch_output.crm_tasks)}):")
    for t in orch_output.crm_tasks:
        print(f"        • {t}")

    orchestration_agent.print_token_report()

    return {
        "prospect_intelligence": prospect,
        "orchestration_output":  orch_output,
        "sequence":              sequence,
        "strategy":              strategy,
        "outreach_drafts":       drafts,
    }
