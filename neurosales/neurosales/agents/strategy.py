"""
neurosales/agents/strategy.py
──────────────────────────────
StrategyAgent: decides the best outreach channel, timing, tone,
and target decision-maker persona for a researched prospect.
Runs after the 7 research agents and SalesOpportunityAgent.
"""

import json
from typing import Any, Dict, List

from neurosales.agents.base import AgentResult, BaseAgent
from neurosales.schemas.models import ProspectIntelligence
from neurosales.tools.scraper import PageData
from neurosales.tools.search import SearchResult

_STRATEGY_SYSTEM = """You are an elite B2B sales strategy engine.

Given a fully-researched prospect profile, you decide:
  1. CHANNEL   — the single best outreach channel (email | linkedin | cold_call | multi-touch)
  2. TIMING    — when to reach out (day of week, time of day, urgency window)
  3. TONE      — the communication style (consultative | challenger | value_led | relationship | urgency)
  4. DECISION MAKER — which persona to target first based on buying influence

Your decisions must be grounded in the evidence provided:
  • Growth stage and funding recency drive urgency
  • Pain point severity drives tone (critical pain → challenger or urgency)
  • Decision maker buying influence drives channel
  • Recent news/hiring signals add timeliness hooks

Return STRICT JSON only. No markdown, no preamble."""

_CHANNEL_RULES = """
CHANNEL SELECTION RULES (apply in order):
  • If urgency_score > 0.75 AND buyer_intent_score > 0.70  → multi-touch
  • If decision_maker.buying_influence == "Technical Buyer" → email
  • If decision_maker.buying_influence == "Economic Buyer"  → linkedin first, then email
  • If decision_maker.buying_influence == "Champion"        → linkedin
  • If company.growth_stage in [seed, series-A]            → linkedin
  • If company.growth_stage in [growth, public]            → email
  • Default                                                 → email

TIMING RULES:
  • Avoid Monday mornings and Friday afternoons
  • B2B sweet spot: Tue–Thu, 8–10am or 1–3pm recipient local time
  • Post-funding (< 90 days): reach out within the week
  • Post-hiring signal: reach out within 2 weeks
  • No clear signal: standard cadence, Tuesday or Wednesday

TONE RULES:
  • Critical/High pain + low confidence  → challenger
  • Strong growth + recent funding       → value_led
  • Technical buyer + AI/ML stack        → consultative
  • Champion / end-user persona          → relationship
  • buyer_intent_score > 0.8             → urgency
"""


class StrategyAgent(BaseAgent):
    name = "Strategy"
    max_tokens = 700

    def __init__(
        self,
        company: str,
        domain: str,
        company_profile: Dict = None,
        pain_points: List = None,
        decision_makers: List = None,
        sales_opportunities: List = None,
        growth_signals: List = None,
        recent_news: List = None,
        confidence_scores: Dict = None,
    ):
        super().__init__(company, domain)
        self._company_profile     = company_profile or {}
        self._pain_points         = pain_points or []
        self._decision_makers     = decision_makers or []
        self._sales_opportunities = sales_opportunities or []
        self._growth_signals      = growth_signals or []
        self._recent_news         = recent_news or []
        self._confidence_scores   = confidence_scores or {}

    # ── Required overrides ────────────────────────────────────────────

    def get_system_prompt(self) -> str:
        return _STRATEGY_SYSTEM

    def build_context(self, search_results: list, pages: list) -> str:
        return self._build_structured_context()

    def get_user_prompt(self, context: str) -> str:
        return f"""Decide the outreach strategy for {self.company} ({self.domain}).

CHANNEL & TIMING RULES:
{_CHANNEL_RULES}

PROSPECT INTELLIGENCE:
{context}

Return JSON:
{{
  "channel": "email | linkedin | cold_call | multi-touch",
  "timing": {{
    "recommended_day": "",
    "recommended_time": "",
    "urgency_window": "",
    "timing_rationale": ""
  }},
  "tone": "consultative | challenger | value_led | relationship | urgency",
  "tone_rationale": "",
  "recommended_decision_maker": {{
    "title": "",
    "buying_influence": "",
    "reason": ""
  }},
  "top_pain_to_address": "",
  "top_opportunity": "",
  "news_hook": null,
  "personalization_notes": ["detail 1", "detail 2", "detail 3"],
  "urgency_score": 0.0,
  "confidence": 0.0,
  "rationale": "2-3 sentence explanation"
}}"""

    def run(self, search_results: list = None, pages: list = None) -> AgentResult:
        return super().run(search_results or [], pages or [])

    # ── Private helpers ───────────────────────────────────────────────

    def _build_structured_context(self) -> str:
        co = self._company_profile
        urg_order = {"Critical": 0, "High": 1, "Medium": 2, "Low": 3}

        pain_lines = []
        for pp in sorted(self._pain_points, key=lambda p: urg_order.get(
            p.get("urgency") if isinstance(p, dict) else getattr(p, "urgency", "Medium"), 2
        ))[:4]:
            if isinstance(pp, dict):
                pain_lines.append(
                    f"  [{pp.get('urgency','?')}] {pp.get('category','')}: {pp.get('description','')} "
                    f"| Impact: {pp.get('business_impact','')}"
                )

        dm_lines = []
        for dm in self._decision_makers[:4]:
            if isinstance(dm, dict):
                dm_lines.append(
                    f"  {dm.get('title','')} | Influence: {dm.get('buying_influence','')} "
                    f"| Hook: {dm.get('outreach_angle','')[:80]}"
                )

        opp_lines = []
        for opp in sorted(
            self._sales_opportunities,
            key=lambda o: -(o.get("urgency_score", 0) if isinstance(o, dict) else getattr(o, "urgency_score", 0)),
        )[:3]:
            if isinstance(opp, dict):
                opp_lines.append(
                    f"  [{opp.get('priority','?')}] {opp.get('opportunity','')} "
                    f"| Urgency: {opp.get('urgency_score',0):.0%}"
                )

        gs_lines = [
            f"  [{g.get('signal_type','')}] {g.get('description','')[:100]}"
            for g in self._growth_signals[:3] if isinstance(g, dict)
        ]
        news_lines = [
            f"  {n.get('headline','')} — {n.get('sales_relevance','')[:80]}"
            for n in self._recent_news[:2] if isinstance(n, dict)
        ]

        overall_conf = (
            self._confidence_scores.get("overall", 0.0)
            if isinstance(self._confidence_scores, dict)
            else getattr(self._confidence_scores, "overall", 0.0)
        )

        return f"""COMPANY:
  Name    : {co.get('name', self.company)}
  Industry: {co.get('industry', '')} / {co.get('sub_industry', '')}
  Stage   : {co.get('growth_stage', 'unknown')}
  Employees: {co.get('employee_count_estimate', 'unknown')}
  Funding : {co.get('funding_total', 'unknown')} | Last: {co.get('last_funding_round', '')} {co.get('last_funding_date', '')}
  Confidence: {overall_conf:.0%}

TOP PAIN POINTS:
{chr(10).join(pain_lines) or '  None identified'}

DECISION MAKERS:
{chr(10).join(dm_lines) or '  None identified'}

SALES OPPORTUNITIES:
{chr(10).join(opp_lines) or '  None identified'}

GROWTH SIGNALS:
{chr(10).join(gs_lines) or '  None identified'}

RECENT NEWS:
{chr(10).join(news_lines) or '  None'}"""


# ── Convenience constructor ───────────────────────────────────────────

def strategy_agent_from_prospect(prospect: ProspectIntelligence) -> StrategyAgent:
    """Build a StrategyAgent directly from a ProspectIntelligence object."""
    co = prospect.company

    def to_dicts(items):
        return [i.model_dump() if hasattr(i, "model_dump") else i for i in (items or [])]

    return StrategyAgent(
        company=co.name or prospect.target_domain,
        domain=prospect.target_domain,
        company_profile=co.model_dump() if hasattr(co, "model_dump") else {},
        pain_points=to_dicts(prospect.pain_points),
        decision_makers=to_dicts(prospect.decision_makers),
        sales_opportunities=to_dicts(prospect.sales_opportunities),
        growth_signals=to_dicts(prospect.growth_signals),
        recent_news=to_dicts(prospect.recent_news),
        confidence_scores=(
            prospect.confidence_scores.model_dump()
            if hasattr(prospect.confidence_scores, "model_dump") else {}
        ),
    )
