"""
neurosales/agents/copywriter.py
────────────────────────────────
CopywriterAgent: generates hyper-personalized outreach for
email, LinkedIn, and cold call channels.

Includes a Reflective Selling loop:
  1. Generate draft
  2. Critic LLM scores it 1-10
  3. If score < 7.0 → revise (max 2 iterations)
  4. Return final approved copy + critic metadata
"""

import json
from typing import Any, Dict, List
import httpx
import os

from neurosales.agents.base import AgentResult, BaseAgent
from neurosales.core.config import settings
from neurosales.core.llm import call_llm_parsed
from neurosales.schemas.models import ProspectIntelligence
from neurosales.tools.scraper import PageData
from neurosales.tools.search import SearchResult

# ── System prompts ────────────────────────────────────────────────────

_COPYWRITER_SYSTEM = """You are a world-class B2B sales copywriter.
You write hyper-personalized outreach that gets replies — not templates that get ignored.

Your copy always:
  • Opens with a specific, researched observation about the prospect (not a generic compliment)
  • Connects their exact pain to a tangible outcome NeuroSales delivers
  • References a real signal (funding round, hiring surge, news headline)
  • Has ONE clear call-to-action — never two
  • Reads like a human wrote it, not a robot

Rules:
  • Email subject lines: under 8 words, no emojis, no "quick question"
  • LinkedIn messages: under 300 characters for the connection request note
  • Cold call scripts: conversational, lead with a question
  • Never use: "I hope this finds you well", "touching base", "synergy", "circle back"

Return STRICT JSON only. No markdown, no preamble."""

_CRITIC_SYSTEM = """You are a brutally honest B2B sales coach reviewing outreach copy.
Score and critique with one goal: will this message get a reply from a busy executive?
Return STRICT JSON only."""

_CRITIC_USER = """Review this {channel} outreach message for {company}:

TARGET PERSONA: {dm_title} ({dm_influence})
TONE REQUESTED: {tone}
TOP PAIN TO ADDRESS: {top_pain}

MESSAGE:
{message}

Score each dimension 1-10 and give ONE specific improvement note per dimension:

{{
  "scores": {{
    "personalization": 0,
    "clarity": 0,
    "cta_strength": 0,
    "tone_match": 0,
    "human_feel": 0
  }},
  "overall_score": 0.0,
  "top_issue": "the single biggest problem with this message",
  "specific_fix": "exact rewrite suggestion for the weakest part",
  "approved": true
}}

approved = true if overall_score >= 7.0, else false."""

# ── Channel template instructions ─────────────────────────────────────

_EMAIL_INSTRUCTIONS = """Write a cold outreach EMAIL.

Structure:
  subject_line : under 8 words, curiosity-driven, no clickbait
  opening      : 1 sentence — reference the specific news hook or growth signal
  pain_bridge  : 1-2 sentences — connect their pain to the cost of inaction
  value_prop   : 1-2 sentences — what NeuroSales does for them specifically
  cta          : 1 sentence — one ask only (15-min call, or a specific question)
  ps_line      : optional — one extra personalization detail as a P.S.

Tone guidance: {tone}
Target persona: {dm_title} ({dm_influence})
Word count target: 120-160 words for the body"""

_LINKEDIN_INSTRUCTIONS = """Write TWO LinkedIn messages:

1. connection_request_note (under 300 chars):
   • Lead with something specific you noticed about them or their company
   • One clear reason why connecting makes sense
   • No hard sell — just intrigue

2. follow_up_dm (sent after they accept — under 500 chars):
   • Thank them briefly (1 line max)
   • Bridge to the pain point immediately
   • Soft CTA — a question, not a meeting request

Tone guidance: {tone}
Target persona: {dm_title} ({dm_influence})"""

_COLD_CALL_INSTRUCTIONS = """Write a cold call SCRIPT.

Structure:
  opener         : "Hi [Name], this is [Rep] from NeuroSales — caught you at a bad time?"
  permission     : "I'll be quick — got 30 seconds?"
  hook           : reference the specific signal in plain spoken language
  pivot_question : one question to open dialogue — not a pitch
  if_interested  : 2 sentences on what NeuroSales does
  voicemail      : 20-second voicemail version if they don't pick up

Tone guidance: {tone}
Target persona: {dm_title} ({dm_influence})"""

# ── Output JSON schemas ───────────────────────────────────────────────

_EMAIL_SCHEMA = """Return JSON:
{
  "subject_line": "",
  "opening": "",
  "pain_bridge": "",
  "value_prop": "",
  "cta": "",
  "ps_line": "",
  "body": "full assembled email body",
  "word_count": 0,
  "confidence": 0.0
}"""

_LINKEDIN_SCHEMA = """Return JSON:
{
  "connection_request_note": "",
  "follow_up_dm": "",
  "confidence": 0.0
}"""

_COLD_CALL_SCHEMA = """Return JSON:
{
  "opener": "",
  "permission": "",
  "hook": "",
  "pivot_question": "",
  "if_interested": "",
  "voicemail": "",
  "confidence": 0.0
}"""

_MULTI_TOUCH_SCHEMA = """Return JSON:
{
  "email": {
    "subject_line": "", "opening": "", "pain_bridge": "",
    "value_prop": "", "cta": "", "ps_line": "",
    "body": "full assembled email body", "word_count": 0
  },
  "linkedin": {
    "connection_request_note": "",
    "follow_up_dm": ""
  },
  "cold_call": {
    "opener": "", "permission": "", "hook": "",
    "pivot_question": "", "if_interested": "", "voicemail": ""
  },
  "recommended_first_touch": "email | linkedin | cold_call",
  "sequence_suggestion": "e.g. Day 1: LinkedIn → Day 3: Email → Day 7: Call",
  "confidence": 0.0
}"""


# ════════════════════════════════════════════════════════════════════
# COPYWRITER AGENT
# ════════════════════════════════════════════════════════════════════

class CopywriterAgent(BaseAgent):
    name = "Copywriter"
    max_tokens = 1200
    MAX_CRITIQUE_ITERATIONS = 2
    APPROVAL_THRESHOLD = 7.0

    def __init__(
        self,
        company: str,
        domain: str,
        strategy: Dict = None,
        pain_points: List = None,
        decision_makers: List = None,
        growth_signals: List = None,
        recent_news: List = None,
        company_profile: Dict = None,
        sales_opportunities: List = None,
    ):
        super().__init__(company, domain)
        self._strategy          = strategy or {}
        self._pain_points       = pain_points or []
        self._decision_makers   = decision_makers or []
        self._growth_signals    = growth_signals or []
        self._recent_news       = recent_news or []
        self._company_profile   = company_profile or {}
        self._sales_opportunities = sales_opportunities or []

    # ── Required overrides ────────────────────────────────────────────

    def get_system_prompt(self) -> str:
        return _COPYWRITER_SYSTEM

    def build_context(self, search_results: list, pages: list) -> str:
        return self._build_copy_context()

    def get_user_prompt(self, context: str) -> str:
        channel = self._strategy.get("channel", "email")
        dm      = self._strategy.get("recommended_decision_maker", {})
        tone    = self._strategy.get("tone", "consultative")
        tvars   = dict(tone=tone, dm_title=dm.get("title", "Decision Maker"),
                       dm_influence=dm.get("buying_influence", ""))

        if channel == "email":
            instructions = _EMAIL_INSTRUCTIONS.format(**tvars)
            schema = _EMAIL_SCHEMA
        elif channel == "linkedin":
            instructions = _LINKEDIN_INSTRUCTIONS.format(**tvars)
            schema = _LINKEDIN_SCHEMA
        elif channel == "cold_call":
            instructions = _COLD_CALL_INSTRUCTIONS.format(**tvars)
            schema = _COLD_CALL_SCHEMA
        else:  # multi-touch
            instructions = "\n\n".join([
                "Generate ALL THREE channel variants:\n",
                "1. EMAIL:\n" + _EMAIL_INSTRUCTIONS.format(**tvars),
                "2. LINKEDIN:\n" + _LINKEDIN_INSTRUCTIONS.format(**tvars),
                "3. COLD CALL:\n" + _COLD_CALL_INSTRUCTIONS.format(**tvars),
            ])
            schema = _MULTI_TOUCH_SCHEMA

        timing = self._strategy.get("timing", {})
        notes  = self._strategy.get("personalization_notes", [])

        return f"""Write outreach copy for {self.company} ({self.domain}).

STRATEGY DECISIONS:
  Channel        : {channel}
  Tone           : {tone} — {self._strategy.get('tone_rationale', '')}
  Target persona : {dm.get('title')} | {dm.get('buying_influence')}
  Timing         : {timing.get('recommended_day')} {timing.get('recommended_time')}
  Urgency window : {timing.get('urgency_window')}
  Top pain       : {self._strategy.get('top_pain_to_address', '')}
  Top opportunity: {self._strategy.get('top_opportunity', '')}
  News hook      : {self._strategy.get('news_hook', 'none')}

PERSONALIZATION NOTES (use all of these):
{chr(10).join(f"  • {n}" for n in notes)}

PROSPECT CONTEXT:
{context}

CHANNEL INSTRUCTIONS:
{instructions}

{schema}"""

    # ── Override run() — adds Reflective Selling loop ─────────────────

    def run(self, search_results: list = None, pages: list = None) -> AgentResult:
        self._log.info(f"✍️  CopywriterAgent running for {self.company}...")
        try:
            context  = self.build_context(search_results or [], pages or [])
            messages = [
                {"role": "system", "content": self.get_system_prompt()},
                {"role": "user",   "content": self.get_user_prompt(context)},
            ]

            # Step 1: Initial draft
            model        = self.model or settings.model_premium
            draft_output = call_llm_parsed(messages, model=model, max_tokens=self.max_tokens)
            iterations   = 1
            critique     = None
            channel      = self._strategy.get("channel", "email")
            dm           = self._strategy.get("recommended_decision_maker", {})

            # Step 2: Reflective Selling loop
            for i in range(self.MAX_CRITIQUE_ITERATIONS):
                primary_msg = self._extract_primary_message(draft_output, channel)
                critique = self._run_critic(
                    message=primary_msg, channel=channel,
                    dm_title=dm.get("title", ""), dm_influence=dm.get("buying_influence", ""),
                    tone=self._strategy.get("tone", ""), top_pain=self._strategy.get("top_pain_to_address", ""),
                )
                score = critique.get("overall_score", 10.0)
                self._log.info(f"   🎯 Critic score: {score:.1f}/10 (iteration {i+1})")

                if critique.get("approved", True) or score >= self.APPROVAL_THRESHOLD:
                    self._log.info(f"   ✅ Copy approved at iteration {i+1}")
                    break

                self._log.info(f"   🔄 Score {score:.1f} < {self.APPROVAL_THRESHOLD} — revising...")
                revision_messages = messages + [
                    {"role": "assistant", "content": json.dumps(draft_output)},
                    {"role": "user", "content": self._revision_prompt(critique)},
                ]
                draft_output = call_llm_parsed(revision_messages, model=model, max_tokens=self.max_tokens)
                iterations += 1

            # Step 3: Attach critic metadata
            draft_output["_meta"] = {
                "critic_score":  critique.get("overall_score", 0.0) if critique else None,
                "critic_scores": critique.get("scores", {}) if critique else {},
                "iterations":    iterations,
                "top_issue":     critique.get("top_issue", "") if critique else "",
            }

            confidence = self._compute_confidence(draft_output, [])
            return AgentResult(
                agent_name=self.name, output=draft_output, evidence=[],
                confidence=confidence, success=True,
                reasoning=f"Generated {channel} copy in {iterations} iteration(s). "
                          f"Critic score: {draft_output['_meta']['critic_score']}",
            )
        except Exception as e:
            self._log.error(f"   ❌ CopywriterAgent failed: {e}")
            return AgentResult(agent_name=self.name, success=False, error=str(e), confidence=0.1)

    # ── Private helpers ───────────────────────────────────────────────
        
    def _build_copy_context(self) -> str:
        co       = self._company_profile
        dm       = self._strategy.get("recommended_decision_maker", {})
        dm_title = dm.get("title", "")
        channel  = self._strategy.get("channel", "email")
        tone     = self._strategy.get("tone", "")

        # ── Structured prospect data ──────────────────────────────────
        pain_lines = [
            f"  [{pp.get('urgency','?')}] {pp.get('description','')} "
            f"— Impact: {pp.get('business_impact','')}"
            for pp in self._pain_points[:3] if isinstance(pp, dict)
        ]

        target_dm_detail = ""
        for d in self._decision_makers:
            if isinstance(d, dict) and d.get("title") == dm_title:
                target_dm_detail = (
                    f"  Email pattern: {d.get('email_pattern','')}\n"
                    f"  Outreach hook: {d.get('outreach_angle','')}"
                )
                break

        opp_lines = [
            f"  {opp.get('personalized_hook','')}"
            for opp in self._sales_opportunities[:2] if isinstance(opp, dict)
        ]
        gs_lines = [
            f"  [{g.get('signal_type','')}] {g.get('description','')[:100]}"
            for g in self._growth_signals[:2] if isinstance(g, dict)
        ]

        # ── RAG: fetch similar successful outreach ────────────────────
        rag_context = self._fetch_rag_context(channel=channel, tone=tone)

        return f"""COMPANY: {co.get('name', self.company)} | {co.get('industry','')} | {co.get('growth_stage','')}
EMPLOYEES: {co.get('employee_count_estimate','')} | FUNDING: {co.get('funding_total','')}

TARGET DECISION MAKER:
  Title    : {dm_title}
  Influence: {dm.get('buying_influence','')}
{target_dm_detail}

TOP PAIN POINTS:
{chr(10).join(pain_lines) or '  None'}

PERSONALIZED OPPORTUNITY HOOKS:
{chr(10).join(opp_lines) or '  None'}

GROWTH SIGNALS:
{chr(10).join(gs_lines) or '  None'}

SUCCESSFUL OUTREACH EXAMPLES (for style reference — DO NOT copy, use as inspiration):
{rag_context}"""


    def _fetch_rag_context(self, channel: str, tone: str) -> str:
        """
        Query the RAG service for similar successful outreach examples.
        Returns a formatted string of examples to inject into the copy prompt.
        Falls back gracefully if RAG service is offline.
        """
        rag_url = os.getenv("RAG_URL", "http://localhost:8002")

        # Build a query from what we know about this prospect
        industry  = self._company_profile.get("industry", "")
        top_pain  = self._strategy.get("top_pain_to_address", "")
        query_str = f"{channel} outreach {tone} {industry} {top_pain}".strip()

        # Map multi-touch to email for RAG query
        query_channel = "email" if channel == "multi-touch" else channel

        try:
            with httpx.Client(timeout=5.0) as client:
                resp = client.post(
                    f"{rag_url}/rag/query",
                    json={
                        "query":     query_str,
                        "top_k":     3,
                        "channel":   query_channel,
                        "min_score": 0.65,
                    },
                )
                if resp.status_code != 200:
                    return "  No examples available."

                results = resp.json().get("results", [])
                if not results:
                    return "  No similar examples found."

                lines = []
                for i, r in enumerate(results, 1):
                    outcome = r.get("outcome", "")
                    score   = r.get("score", 0)
                    content = r.get("content", "")[:300]
                    lines.append(
                        f"  Example {i} (similarity={score:.2f}, outcome={outcome or 'unknown'}):\n"
                        f"  {content}"
                    )
                return "\n\n".join(lines)

        except Exception as e:
            self._log.debug("RAG fetch skipped: %s", e)
            return "  RAG service offline — generating without examples."


    def _extract_primary_message(self, output: dict, channel: str) -> str:
        if channel == "email":
            return f"Subject: {output.get('subject_line','')}\n\n{output.get('body','')}"
        elif channel == "linkedin":
            return output.get("connection_request_note", "") + "\n\n" + output.get("follow_up_dm", "")
        elif channel == "cold_call":
            return output.get("opener", "") + " " + output.get("hook", "")
        else:  # multi-touch — critique the email
            e = output.get("email", {})
            return f"Subject: {e.get('subject_line','')}\n\n{e.get('body','')}"

    def _run_critic(self, message: str, channel: str, dm_title: str,
                    dm_influence: str, tone: str, top_pain: str) -> dict:
        prompt = _CRITIC_USER.format(
            channel=channel, company=self.company, dm_title=dm_title,
            dm_influence=dm_influence, tone=tone, top_pain=top_pain, message=message,
        )
        messages = [
            {"role": "system", "content": _CRITIC_SYSTEM},
            {"role": "user",   "content": prompt},
        ]
        result = call_llm_parsed(messages, model=settings.model_fast, max_tokens=500)
        return result or {"overall_score": 8.0, "approved": True}

    def _revision_prompt(self, critique: dict) -> str:
        return (
            f"Your previous draft scored {critique.get('overall_score', 0):.1f}/10.\n\n"
            f"Main issue   : {critique.get('top_issue', '')}\n"
            f"Specific fix : {critique.get('specific_fix', '')}\n\n"
            f"Detailed scores: {json.dumps(critique.get('scores', {}), indent=2)}\n\n"
            f"Rewrite the copy addressing these issues. Keep the same JSON schema.\n"
            f"Do NOT change the channel, persona, or core value proposition."
        )


# ── Convenience constructor ───────────────────────────────────────────

def copywriter_agent_from_prospect(
    prospect: ProspectIntelligence,
    strategy_result: AgentResult,
) -> CopywriterAgent:
    """Build a CopywriterAgent from a full ProspectIntelligence + StrategyAgent result."""
    co = prospect.company

    def to_dicts(items):
        return [i.model_dump() if hasattr(i, "model_dump") else i for i in (items or [])]

    return CopywriterAgent(
        company=co.name or prospect.target_domain,
        domain=prospect.target_domain,
        strategy=strategy_result.output,
        pain_points=to_dicts(prospect.pain_points),
        decision_makers=to_dicts(prospect.decision_makers),
        growth_signals=to_dicts(prospect.growth_signals),
        recent_news=to_dicts(prospect.recent_news),
        company_profile=co.model_dump() if hasattr(co, "model_dump") else {},
        sales_opportunities=to_dicts(prospect.sales_opportunities),
    )
