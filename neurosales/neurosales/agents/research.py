"""
neurosales/agents/research.py
──────────────────────────────
7 specialized research agents:
  1. CompanyIntelligenceAgent
  2. TechStackAgent  (+ heuristic tech detection)
  3. PainPointAgent
  4. DecisionMakerAgent
  5. GrowthSignalAgent
  6. SalesOpportunityAgent
  7. ConfidenceEvaluatorAgent

Plus:
  - QueryPlanner   (dynamic, gap-aware query generation)
  - HeuristicSignals extractor
  - run_research_agent()  (adaptive orchestration loop)
"""

import asyncio
import json
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set

from neurosales.agents.base import AgentResult, BaseAgent
from neurosales.core.config import settings
from neurosales.core.llm import call_llm_parsed
from neurosales.schemas.models import (
    BudgetSignal,
    CompanyProfile,
    ConfidenceScores,
    Contradiction,
    DecisionMaker,
    Evidence,
    GrowthSignal,
    MissingDataGap,
    NewsItem,
    PainPoint,
    ProspectIntelligence,
    ResearchInput,
    ResearchIteration,
    SalesOpportunity,
    TechStackItem,
)
from neurosales.tools.scraper import PageData, scrape_company_pages
from neurosales.tools.search import SearchResult, SourceDeduplicator, run_searches
from neurosales.utils import (
    confidence_bar,
    get_company_name,
    make_evidence,
    normalize_domain,
    truncate,
)

logger = logging.getLogger("NeuroSales.Research")


# ════════════════════════════════════════════════════════════════════
# QUERY PLANNER
# ════════════════════════════════════════════════════════════════════

INITIAL_QUERY_TEMPLATES = [
    "{company} company overview business model industry 2024 2025",
    "{company} funding investors valuation growth stage",
    "{company} engineering tech stack infrastructure cloud platform",
    "{company} CEO CTO leadership team executives founders",
    "{company} enterprise challenges problems customer complaints",
    "{company} hiring jobs open roles engineering product",
]
PAIN_POINT_QUERY_TEMPLATES = [
    "{company} reviews G2 Capterra complaints problems",
    "{company} engineering blog challenges scale infrastructure",
    "{company} reddit community issues complaints",
]
DM_QUERY_TEMPLATES = [
    "{company} VP Engineering Director CTO LinkedIn",
    "{company} Head of Product CPO VP Sales leadership",
]
GROWTH_QUERY_TEMPLATES = [
    "{company} expansion new market product launch 2024 2025",
    "{company} Series B C D funding raised investors announcement",
]


class QueryPlanner:
    def __init__(self, company: str, domain: str):
        self.company = company
        self.domain  = domain
        self._used:  Set[str] = set()

    def get_initial_queries(self) -> List[str]:
        queries = [t.format(company=self.company) for t in INITIAL_QUERY_TEMPLATES]
        self._used.update(queries)
        return queries

    def get_gap_queries(
        self,
        gaps: List[str],
        ai_suggested: List[str] = None,
    ) -> List[str]:
        queries: List[str] = []
        gap_lower = " ".join(gaps).lower()
        if any(k in gap_lower for k in ["pain", "problem", "challenge", "complaint"]):
            queries += [t.format(company=self.company) for t in PAIN_POINT_QUERY_TEMPLATES[:2]]
        if any(k in gap_lower for k in ["decision", "contact", "leader", "executive"]):
            queries += [t.format(company=self.company) for t in DM_QUERY_TEMPLATES[:2]]
        if any(k in gap_lower for k in ["growth", "funding", "expansion"]):
            queries += [t.format(company=self.company) for t in GROWTH_QUERY_TEMPLATES[:2]]
        if ai_suggested:
            queries += [q for q in ai_suggested if q not in queries][:2]
        new_queries = [q for q in queries if q not in self._used]
        self._used.update(new_queries)
        return new_queries[: settings.max_gap_queries]

    def generate_ai_queries(self, missing_fields: List[str]) -> List[str]:
        if not missing_fields:
            return []
        prompt = [
            {"role": "system", "content": "You are a research strategist. Generate web search queries."},
            {"role": "user", "content": (
                f"Generate 3 targeted search queries to find missing B2B intelligence about "
                f"{self.company} ({self.domain}).\n"
                f"Missing fields: {', '.join(missing_fields)}\n"
                f"Return JSON: {{\"queries\": [\"query1\", \"query2\", \"query3\"]}}"
            )},
        ]
        result = call_llm_parsed(prompt, max_tokens=200)
        return result.get("queries", [])[:3]


# ════════════════════════════════════════════════════════════════════
# HEURISTIC SIGNAL EXTRACTOR
# ════════════════════════════════════════════════════════════════════

@dataclass
class HeuristicSignals:
    hiring_evidence:  List[str] = field(default_factory=list)
    funding_evidence: List[str] = field(default_factory=list)
    ai_evidence:      List[str] = field(default_factory=list)
    growth_evidence:  List[str] = field(default_factory=list)
    pain_evidence:    List[str] = field(default_factory=list)
    employee_count:   Optional[int] = None

    @property
    def hiring_score(self): return min(1.0, len(self.hiring_evidence) / 5)
    @property
    def funding_score(self): return min(1.0, len(self.funding_evidence) / 4)


def extract_heuristic_signals(
    pages: List[PageData],
    results: List[SearchResult],
) -> HeuristicSignals:
    corpus = " ".join(
        [p.text_content for p in pages if p.success]
        + [r.content for r in results]
    )
    s = HeuristicSignals()

    def find_all(patterns):
        found = []
        for p in patterns:
            found += re.findall(rf".{{0,60}}{p}.{{0,60}}", corpus, re.IGNORECASE)[:3]
        return list(set(found[:6]))

    s.hiring_evidence  = find_all([r"hiring", r"open roles?", r"join our team", r"headcount"])
    s.funding_evidence = find_all([r"raised \$", r"Series [A-F]", r"funding round", r"valuation"])
    s.ai_evidence      = find_all([r"machine learning", r"\bAI\b", r"LLM", r"GPT", r"generative"])
    s.growth_evidence  = find_all([r"expanded", r"new market", r"milestone", r"launched"])
    s.pain_evidence    = find_all([r"challenge", r"problem", r"struggle", r"difficult"])

    for pattern in [r"(\d{3,6})\+?\s*employees?", r"team of (\d+)", r"(\d+)\s*people"]:
        m = re.search(pattern, corpus, re.IGNORECASE)
        if m:
            try:
                s.employee_count = int(m.group(1))
                break
            except Exception:
                pass
    return s


# ════════════════════════════════════════════════════════════════════
# TECH STACK HEURISTIC PATTERNS
# ════════════════════════════════════════════════════════════════════

TECH_PATTERNS = {
    "Cloud":     [(r"\b(AWS|Amazon Web Services)\b","AWS"),(r"\bGCP\b|Google Cloud Platform","GCP"),(r"\bAzure\b","Azure"),(r"\bCloudflare\b","Cloudflare")],
    "Backend":   [(r"\bNode\.js\b","Node.js"),(r"\bPython\b","Python"),(r"\bGo\b|\bGolang\b","Go"),(r"\bJava\b(?! ?Script)","Java"),(r"\bRust\b","Rust")],
    "Frontend":  [(r"\bReact\b","React"),(r"\bVue\.js\b","Vue.js"),(r"\bAngular\b","Angular"),(r"\bNext\.js\b","Next.js"),(r"\bTypeScript\b","TypeScript")],
    "Database":  [(r"\bPostgreSQL\b","PostgreSQL"),(r"\bMySQL\b","MySQL"),(r"\bMongoDB\b","MongoDB"),(r"\bRedis\b","Redis"),(r"\bSnowflake\b","Snowflake"),(r"\bElasticsearch\b","Elasticsearch")],
    "AI/ML":     [(r"\bOpenAI\b","OpenAI API"),(r"\bTensorFlow\b","TensorFlow"),(r"\bPyTorch\b","PyTorch"),(r"\bLangChain\b","LangChain"),(r"\bLLM\b","LLMs")],
    "DevOps":    [(r"\bKubernetes\b|\bk8s\b","Kubernetes"),(r"\bDocker\b","Docker"),(r"\bTerraform\b","Terraform"),(r"\bDatadog\b","Datadog"),(r"\bGrafana\b","Grafana")],
    "Analytics": [(r"\bSegment\b","Segment"),(r"\bAmplitude\b","Amplitude"),(r"\bMixpanel\b","Mixpanel"),(r"\bLooker\b","Looker"),(r"\bdbt\b","dbt")],
    "Messaging": [(r"\bKafka\b","Kafka"),(r"\bRabbitMQ\b","RabbitMQ"),(r"\bSQS\b","AWS SQS")],
}


def detect_tech_heuristic(
    pages: List[PageData],
    results: List[SearchResult],
) -> List[TechStackItem]:
    corpus = " ".join(
        [p.text_content for p in pages if p.success] + [r.content for r in results]
    )
    detected = []
    for category, patterns in TECH_PATTERNS.items():
        for pattern, tech_name in patterns:
            matches = re.findall(pattern, corpus, re.IGNORECASE)
            if matches:
                count = len(matches)
                conf  = min(0.95, 0.5 + count * 0.1)
                m     = re.search(rf".{{0,80}}{re.escape(matches[0])}.{{0,80}}", corpus, re.IGNORECASE)
                excerpt = m.group(0).strip() if m else ""
                detected.append(TechStackItem(
                    technology=tech_name,
                    category=category,
                    adoption_stage="core" if count > 3 else "detected",
                    evidence=[make_evidence(source_type="heuristic", excerpt=excerpt, weight=0.8)],
                    confidence=conf,
                ))
    return detected


# ════════════════════════════════════════════════════════════════════
# AGENT 1: CompanyIntelligenceAgent
# ════════════════════════════════════════════════════════════════════

class CompanyIntelligenceAgent(BaseAgent):
    name = "CompanyIntelligence"
    max_tokens = 1000

    def get_system_prompt(self) -> str:
        return (
            "You are an elite B2B company intelligence analyst. "
            "Extract precise, factual company information. "
            "Distinguish confirmed facts from inferred data. Return STRICT JSON only."
        )

    def build_context(self, results, pages) -> str:
        lines = []
        for p in pages:
            if p.success and p.text_content:
                lines.append(f"[{p.page_type.upper()}] {p.text_content[:600]}")
        for r in results[:8]:
            lines.append(f"[SEARCH] {r.title}: {r.content[:300]}")
        return "\n".join(lines)[:3000]

    def get_user_prompt(self, context: str) -> str:
        return f"""Extract company intelligence for {self.company} ({self.domain}).

CONTEXT:
{context}

Return JSON:
{{
  "name": "", "description": "2-3 sentence description",
  "industry": "", "sub_industry": "", "business_model": "B2B SaaS|marketplace|etc",
  "growth_stage": "seed|series-A|series-B|growth|public",
  "employee_count_estimate": "e.g. 200-500", "headquarters": "",
  "founded_year": null, "funding_total": "", "last_funding_round": "",
  "last_funding_date": "", "annual_revenue_estimate": "",
  "key_products": [], "target_customers": "", "primary_competitors": [],
  "confidence": 0.0, "missing_data": [], "reasoning": "brief explanation"
}}"""


# ════════════════════════════════════════════════════════════════════
# AGENT 2: TechStackAgent
# ════════════════════════════════════════════════════════════════════

class TechStackAgent(BaseAgent):
    name = "TechStack"
    max_tokens = 900

    def __init__(self, company: str, domain: str, heuristic_tech: List[TechStackItem] = None):
        super().__init__(company, domain)
        self.heuristic_tech = heuristic_tech or []

    def get_system_prompt(self) -> str:
        return (
            "You are an elite technology intelligence analyst specializing in B2B SaaS tech stack detection. "
            "Identify technologies, infrastructure patterns, and gaps that represent sales opportunities. "
            "Return STRICT JSON only."
        )

    def build_context(self, results, pages) -> str:
        detected_names = [t.technology for t in self.heuristic_tech]
        lines = [f"Heuristically detected: {', '.join(detected_names)}" if detected_names else "No tech heuristically detected"]
        for p in pages:
            if p.success:
                lines.append(f"[{p.page_type.upper()}] {p.text_content[:500]}")
        for r in results:
            if any(kw in r.content.lower() for kw in ["engineer", "stack", "infra", "cloud", "data", "platform"]):
                lines.append(f"[SEARCH] {r.title}: {r.content[:300]}")
        return "\n".join(lines)[:2500]

    def get_user_prompt(self, context: str) -> str:
        return f"""Analyze the tech stack for {self.company} ({self.domain}).

CONTEXT:
{context}

Return JSON:
{{
  "tech_stack": [
    {{"technology": "", "category": "Cloud|Backend|Frontend|Database|AI/ML|DevOps|Analytics|Security",
      "adoption_stage": "core|secondary|experimental|deprecated",
      "gap_opportunity": "what complementary product could be sold here", "confidence": 0.0}}
  ],
  "tech_maturity": "early|modern|advanced|cutting-edge",
  "primary_cloud": "", "ai_adoption_level": "none|exploring|adopting|advanced",
  "notable_gaps": [], "overall_confidence": 0.0, "missing_data": [], "reasoning": ""
}}"""


# ════════════════════════════════════════════════════════════════════
# AGENT 3: PainPointAgent
# ════════════════════════════════════════════════════════════════════

_PAIN_SYSTEM = """You are an expert B2B pain point analyst.
Infer OPERATIONAL and BUSINESS pain points from indirect signals:
- Job postings reveal what is broken or missing
- Review sites show user frustrations
- Engineering blogs reveal infrastructure struggles
- Hiring patterns reveal capability gaps
- Funding stage reveals growth pressure
Think deeply. Infer root causes. Return STRICT JSON only."""

_PAIN_USER = """Analyze pain points for {company} ({domain}).

CONTEXT:
{context}

SIGNALS: growth_stage={growth_stage}, employees={employee_count}
hiring={hiring_signals}, funding={funding_signals}

Infer pain using: job posting analysis, growth stage patterns, tech gaps, review sentiment,
hiring velocity, infrastructure signals.

Return JSON:
{{
  "pain_points": [
    {{
      "category": "Infrastructure|Scale|Security|Cost|Compliance|Integration|Data|Talent|Customer",
      "description": "specific 1-2 sentence description",
      "business_impact": "what this costs them (time/money/risk)",
      "inference_method": "job posting|review|hiring pattern|funding stage|blog|complaint",
      "urgency": "Critical|High|Medium|Low",
      "confidence": 0.0
    }}
  ],
  "overall_confidence": 0.0,
  "missing_data": ["what would increase confidence"],
  "reasoning": "your inference chain"
}}
Generate at minimum 4 pain points. Be specific."""


class PainPointAgent(BaseAgent):
    name = "PainPoint"
    max_tokens = 700

    def __init__(self, company, domain, growth_stage="", employee_count="",
                 hiring_signals="", funding_signals=""):
        super().__init__(company, domain)
        self.growth_stage    = growth_stage
        self.employee_count  = employee_count
        self.hiring_signals  = hiring_signals
        self.funding_signals = funding_signals

    def get_system_prompt(self): return _PAIN_SYSTEM

    def build_context(self, results, pages) -> str:
        priority = sorted(pages, key=lambda p: 0 if p.page_type in ["careers", "blog"] else 1)
        lines = []
        for p in priority:
            if p.success:
                lines.append(f"[{p.page_type.upper()}] {p.text_content[:600]}")
        pain_kws = ["challenge", "problem", "issue", "complaint", "review", "hiring", "job"]
        for r in sorted(results, key=lambda r: -any(kw in r.content.lower() for kw in pain_kws))[:10]:
            lines.append(f"[SEARCH] {r.title}: {r.content[:300]}")
        return "\n".join(lines)[:3500]

    def get_user_prompt(self, context: str) -> str:
        return _PAIN_USER.format(
            company=self.company, domain=self.domain, context=context,
            growth_stage=self.growth_stage or "unknown",
            employee_count=self.employee_count or "unknown",
            hiring_signals=self.hiring_signals or "unknown",
            funding_signals=self.funding_signals or "unknown",
        )


# ════════════════════════════════════════════════════════════════════
# AGENT 4: DecisionMakerAgent
# ════════════════════════════════════════════════════════════════════

_DM_SYSTEM = """You are an expert B2B sales intelligence researcher specializing
in identifying and profiling decision makers at target companies.
You extract named individuals when available, and infer likely personas when not.
Return STRICT JSON only."""

_DM_USER = """Identify decision makers at {company} ({domain}).

CONTEXT:
{context}

COMPANY: stage={growth_stage}, industry={industry}, size={employee_count}

Return JSON:
{{
  "decision_makers": [
    {{
      "title": "", "department": "", "likely_name": null, "linkedin_url": null,
      "email_pattern": "first.last@{domain}",
      "buying_influence": "Champion|Economic Buyer|Technical Buyer|End User|Blocker",
      "pain_alignment": "which pain points this persona cares about",
      "outreach_angle": "specific personalized hook",
      "discovery_source": "named|website|inferred",
      "confidence": 0.0
    }}
  ],
  "team_structure_insight": "", "overall_confidence": 0.0,
  "missing_data": [], "fallback_used": true, "reasoning": ""
}}
Generate at least 4 decision makers."""


class DecisionMakerAgent(BaseAgent):
    name = "DecisionMaker"
    max_tokens = 700

    def __init__(self, company, domain, growth_stage="", industry="", employee_count=""):
        super().__init__(company, domain)
        self.growth_stage   = growth_stage
        self.industry       = industry
        self.employee_count = employee_count

    def get_system_prompt(self): return _DM_SYSTEM

    def build_context(self, results, pages) -> str:
        lines = []
        for p in pages:
            if p.page_type in ["team", "about"] and p.success:
                lines.append(f"[{p.page_type.upper()}] {p.text_content[:800]}")
        for p in pages:
            if p.page_type not in ["team", "about"] and p.success:
                lines.append(f"[{p.page_type.upper()}] {p.text_content[:300]}")
        leader_kws = ["ceo", "cto", "vp ", "director", "head of", "founder", "chief"]
        for r in results:
            if any(kw in (r.title + r.content).lower() for kw in leader_kws):
                lines.append(f"[LEADER] {r.title}: {r.content[:400]}")
        return "\n".join(lines)[:3500]

    def get_user_prompt(self, context: str) -> str:
        return _DM_USER.format(
            company=self.company, domain=self.domain, context=context,
            growth_stage=self.growth_stage or "growth",
            industry=self.industry or "technology",
            employee_count=self.employee_count or "unknown",
        )


# ════════════════════════════════════════════════════════════════════
# AGENT 5: GrowthSignalAgent
# ════════════════════════════════════════════════════════════════════

class GrowthSignalAgent(BaseAgent):
    name = "GrowthSignal"
    max_tokens = 900

    def get_system_prompt(self):
        return (
            "You are a B2B growth signal analyst. Identify signals that indicate "
            "buying intent, budget availability, urgency, and expansion. "
            "Think like Common Room or 6sense. Return STRICT JSON only."
        )

    def build_context(self, results, pages) -> str:
        corpus = " ".join([r.content for r in results] + [p.text_content for p in pages if p.success])
        def find(patterns):
            out = []
            for p in patterns:
                out += re.findall(rf".{{0,60}}{p}.{{0,60}}", corpus, re.IGNORECASE)[:4]
            return out
        lines = [
            f"HIRING: {find([r'hiring', r'open roles', r'we.re growing'])}",
            f"FUNDING: {find([r'raised', r'funding', r'Series [A-F]'])}",
            f"GROWTH: {find([r'expanded', r'launched', r'partnership'])}",
            f"PRODUCT: {find([r'new feature', r'product launch', r'beta'])}",
        ]
        for r in results[:8]:
            lines.append(f"[SEARCH] {r.title}: {r.content[:250]}")
        return "\n".join(lines)[:2500]

    def get_user_prompt(self, context: str) -> str:
        return f"""Identify growth signals for {self.company} ({self.domain}).

CONTEXT:
{context}

Return JSON:
{{
  "growth_signals": [
    {{"signal_type": "hiring|funding|expansion|product_launch|partnership",
      "description": "", "velocity": "accelerating|steady|slowing",
      "sales_implication": "", "confidence": 0.0}}
  ],
  "budget_signals": [
    {{"signal": "", "budget_range_est": "", "implication": "", "confidence": 0.0}}
  ],
  "recent_news": [
    {{"headline": "", "summary": "", "date": "", "source_url": "",
      "signal_type": "funding|hiring|product|partnership|risk",
      "sales_relevance": "", "relevance_score": 0.0}}
  ],
  "overall_confidence": 0.0, "missing_data": [], "reasoning": ""
}}"""


# ════════════════════════════════════════════════════════════════════
# AGENT 6: SalesOpportunityAgent
# ════════════════════════════════════════════════════════════════════

_SALES_SYSTEM = """You are an elite B2B sales strategist and GTM intelligence engine.
Synthesize company intelligence, pain points, tech stack gaps, growth signals,
and hiring patterns to generate hyper-personalized, actionable sales opportunities.
Think like a top AE at Salesforce, Datadog, or Snowflake.
Generate opportunities that a rep could act on today. Return STRICT JSON only."""

_SALES_USER = """Generate sales opportunities for {company} ({domain}).

COMPANY: {company_context}
PAIN POINTS: {pain_points}
TECH STACK: {tech_stack}
GROWTH SIGNALS: {growth_signals}
DECISION MAKERS: {decision_makers}

Return JSON:
{{
  "sales_opportunities": [
    {{
      "opportunity": "", "category": "net-new|expansion|replacement|upsell",
      "recommended_approach": "", "personalized_hook": "",
      "likely_objection": "", "objection_handle": "",
      "buyer_persona": "", "urgency_score": 0.0,
      "buyer_intent_score": 0.0, "priority": "Critical|High|Medium|Low",
      "confidence": 0.0
    }}
  ],
  "executive_summary": "", "best_entry_point": "",
  "timing_recommendation": "", "overall_confidence": 0.0, "reasoning": ""
}}
Generate at least 4 opportunities. Be hyper-specific."""


class SalesOpportunityAgent(BaseAgent):
    name = "SalesOpportunity"
    max_tokens = 1600

    def __init__(self, company, domain, company_profile=None, pain_points=None,
                 tech_stack=None, growth_signals=None, decision_makers=None):
        super().__init__(company, domain)
        self._company_profile = company_profile or {}
        self._pain_points     = pain_points or []
        self._tech_stack      = tech_stack or []
        self._growth_signals  = growth_signals or []
        self._decision_makers = decision_makers or []

    def get_system_prompt(self): return _SALES_SYSTEM
    def build_context(self, results, pages) -> str: return ""

    def get_user_prompt(self, context: str) -> str:
        def fmt(items, limit=5):
            if not items: return "Not available"
            return "\n".join(
                f"  - {json.dumps(i) if isinstance(i, dict) else str(i)}"
                for i in items[:limit]
            )
        co = self._company_profile
        co_ctx = json.dumps({
            "industry": co.get("industry", ""),
            "growth_stage": co.get("growth_stage", ""),
            "employee_count": co.get("employee_count_estimate", ""),
            "funding": co.get("funding_total", ""),
            "description": co.get("description", ""),
        })
        return _SALES_USER.format(
            company=self.company, domain=self.domain,
            company_context=co_ctx,
            pain_points=fmt(self._pain_points),
            tech_stack=fmt(self._tech_stack),
            growth_signals=fmt(self._growth_signals),
            decision_makers=fmt(self._decision_makers),
        )

    def run(self, search_results=None, pages=None) -> AgentResult:
        return super().run(search_results or [], pages or [])


# ════════════════════════════════════════════════════════════════════
# AGENT 7: ConfidenceEvaluatorAgent
# ════════════════════════════════════════════════════════════════════

class ConfidenceEvaluatorAgent(BaseAgent):
    name = "ConfidenceEvaluator"
    max_tokens = 800

    def __init__(self, company, domain, agent_results: Dict[str, AgentResult]):
        super().__init__(company, domain)
        self._agent_results = agent_results

    def get_system_prompt(self):
        return (
            "You are a research quality auditor for a B2B sales intelligence platform. "
            "Evaluate confidence scores, identify contradictions, and prioritize missing data gaps. "
            "Be honest — low-confidence findings should be flagged. Return STRICT JSON only."
        )

    def build_context(self, results, pages) -> str:
        summary = {
            name: {
                "confidence": r.confidence,
                "success": r.success,
                "gaps": r.gaps[:3],
                "output_keys": list(r.output.keys())[:10] if r.output else [],
            }
            for name, r in self._agent_results.items()
        }
        return json.dumps(summary, indent=2)[:2000]

    def get_user_prompt(self, context: str) -> str:
        return f"""Evaluate research confidence for {self.company} ({self.domain}).

AGENT RESULTS:
{context}

Return JSON:
{{
  "confidence_scores": {{
    "company_profile": 0.0, "tech_stack": 0.0, "pain_points": 0.0,
    "decision_makers": 0.0, "growth_signals": 0.0, "budget_signals": 0.0,
    "sales_opportunities": 0.0, "overall": 0.0
  }},
  "contradictions": [
    {{"field": "", "value_a": "", "source_a": "", "value_b": "", "source_b": "", "resolution": ""}}
  ],
  "missing_data_gaps": [
    {{"field": "", "importance": "critical|high|medium", "suggested_action": ""}}
  ],
  "should_continue_research": true,
  "priority_gaps": ["gap1", "gap2", "gap3"],
  "verification_status": "partial|complete|unverified",
  "reasoning": ""
}}"""

    def compute_heuristic_scores(
        self,
        agent_results: Dict[str, AgentResult],
        pages: List[PageData],
        search_results: List[SearchResult],
        deduplicator: SourceDeduplicator = None,
    ) -> ConfidenceScores:
        def get_conf(name):
            r = agent_results.get(name)
            return r.confidence if r and r.success else 0.2

        page_quality   = min(1.0, sum(1 for p in pages if p.success) / 4)
        search_quality = min(1.0, len(search_results) / 15)
        evidence_count = sum(len(r.evidence) for r in agent_results.values())
        source_count   = deduplicator.seen_count if deduplicator else 0

        def blend(agent_name, quality_weight=0.3):
            ac = get_conf(agent_name)
            dc = page_quality * 0.5 + search_quality * 0.5
            return round(ac * (1 - quality_weight) + dc * quality_weight, 3)

        scores = ConfidenceScores(
            company_profile     = blend("CompanyIntelligence", 0.25),
            tech_stack          = blend("TechStack",           0.20),
            pain_points         = blend("PainPoint",           0.30),
            decision_makers     = blend("DecisionMaker",       0.35),
            growth_signals      = blend("GrowthSignal",        0.25),
            budget_signals      = blend("GrowthSignal",        0.35),
            sales_opportunities = blend("SalesOpportunity",    0.20),
            evidence_count      = evidence_count,
            source_count        = source_count,
        )
        scores.overall = round(
            sum([scores.company_profile, scores.tech_stack, scores.pain_points,
                 scores.decision_makers, scores.growth_signals, scores.sales_opportunities]) / 6, 3
        )
        return scores


# ════════════════════════════════════════════════════════════════════
# OUTPUT ASSEMBLER
# ════════════════════════════════════════════════════════════════════

def _assemble_prospect_intelligence(
    domain: str,
    company_name: str,
    agent_results: Dict[str, AgentResult],
    heuristic_tech: List[TechStackItem],
    confidence_scores: ConfidenceScores,
    research_iterations_log: List[ResearchIteration],
    all_queries: List[str],
    agent_trace: List[str],
    start_time: float,
) -> ProspectIntelligence:
    def get_output(name) -> Dict:
        r = agent_results.get(name)
        return r.output if r and r.success else {}

    def get_evidence(name) -> List[Evidence]:
        r = agent_results.get(name)
        return r.evidence if r and r.success else []

    co_raw  = get_output("CompanyIntelligence")
    company = CompanyProfile(
        name=co_raw.get("name", company_name), domain=domain,
        description=co_raw.get("description", ""), industry=co_raw.get("industry", ""),
        sub_industry=co_raw.get("sub_industry", ""), business_model=co_raw.get("business_model", ""),
        growth_stage=co_raw.get("growth_stage", ""), employee_count_estimate=co_raw.get("employee_count_estimate", ""),
        headquarters=co_raw.get("headquarters", ""), founded_year=co_raw.get("founded_year"),
        funding_total=co_raw.get("funding_total", ""), last_funding_round=co_raw.get("last_funding_round", ""),
        last_funding_date=co_raw.get("last_funding_date", ""), annual_revenue_estimate=co_raw.get("annual_revenue_estimate", ""),
        key_products=co_raw.get("key_products", []), target_customers=co_raw.get("target_customers", ""),
        primary_competitors=co_raw.get("primary_competitors", []),
        evidence=get_evidence("CompanyIntelligence"),
        confidence=agent_results.get("CompanyIntelligence", AgentResult(agent_name="x")).confidence,
    )

    # Tech stack — merge heuristic + AI
    ts_raw    = get_output("TechStack").get("tech_stack", [])
    ts_ev     = get_evidence("TechStack")
    tech_names = {t.technology.lower() for t in heuristic_tech}
    tech_stack = list(heuristic_tech)
    for t in ts_raw:
        if isinstance(t, dict) and t.get("technology", "").lower() not in tech_names:
            try:
                tech_stack.append(TechStackItem(
                    technology=t.get("technology", ""), category=t.get("category", ""),
                    adoption_stage=t.get("adoption_stage", ""), gap_opportunity=t.get("gap_opportunity", ""),
                    evidence=ts_ev[:2], confidence=float(t.get("confidence", 0.6)),
                ))
                tech_names.add(t.get("technology", "").lower())
            except Exception: pass

    def _build_list(raw_list, Model, ev, **extra_fields):
        items = []
        for item in raw_list:
            if isinstance(item, dict):
                try:
                    items.append(Model(evidence=ev[:2], **{k: item.get(k, v) for k, v in extra_fields.items()}))
                except Exception: pass
        return items

    pp_raw = get_output("PainPoint").get("pain_points", [])
    pp_ev  = get_evidence("PainPoint")
    pain_points = []
    for p in pp_raw:
        if isinstance(p, dict):
            try:
                pain_points.append(PainPoint(
                    category=p.get("category", ""), description=p.get("description", ""),
                    business_impact=p.get("business_impact", ""), inference_method=p.get("inference_method", ""),
                    urgency=p.get("urgency", "Medium"), evidence=pp_ev[:2],
                    confidence=float(p.get("confidence", 0.6)),
                ))
            except Exception: pass

    dm_raw = get_output("DecisionMaker").get("decision_makers", [])
    dm_ev  = get_evidence("DecisionMaker")
    decision_makers = []
    for d in dm_raw:
        if isinstance(d, dict):
            try:
                decision_makers.append(DecisionMaker(
                    title=d.get("title", ""), department=d.get("department", ""),
                    likely_name=d.get("likely_name"), linkedin_url=d.get("linkedin_url"),
                    email_pattern=d.get("email_pattern"), buying_influence=d.get("buying_influence", ""),
                    pain_alignment=d.get("pain_alignment", ""), outreach_angle=d.get("outreach_angle", ""),
                    discovery_source=d.get("discovery_source", "inferred"),
                    evidence=dm_ev[:2], confidence=float(d.get("confidence", 0.5)),
                ))
            except Exception: pass

    gs_raw = get_output("GrowthSignal").get("growth_signals", [])
    gs_ev  = get_evidence("GrowthSignal")
    growth_signals = []
    for g in gs_raw:
        if isinstance(g, dict):
            try:
                growth_signals.append(GrowthSignal(
                    signal_type=g.get("signal_type", ""), description=g.get("description", ""),
                    velocity=g.get("velocity", ""), sales_implication=g.get("sales_implication", ""),
                    evidence=gs_ev[:2], confidence=float(g.get("confidence", 0.6)),
                ))
            except Exception: pass

    bs_raw = get_output("GrowthSignal").get("budget_signals", [])
    budget_signals = []
    for b in bs_raw:
        if isinstance(b, dict):
            try:
                budget_signals.append(BudgetSignal(
                    signal=b.get("signal", ""), budget_range_est=b.get("budget_range_est", ""),
                    implication=b.get("implication", ""), evidence=gs_ev[:1],
                    confidence=float(b.get("confidence", 0.5)),
                ))
            except Exception: pass

    news_raw = get_output("GrowthSignal").get("recent_news", [])
    recent_news = []
    for n in news_raw:
        if isinstance(n, dict):
            try:
                recent_news.append(NewsItem(
                    headline=n.get("headline", ""), summary=n.get("summary", ""),
                    date=n.get("date", ""), source_url=n.get("source_url", ""),
                    signal_type=n.get("signal_type", ""), sales_relevance=n.get("sales_relevance", ""),
                    relevance_score=float(n.get("relevance_score", 0.5)),
                ))
            except Exception: pass

    so_raw = get_output("SalesOpportunity").get("sales_opportunities", [])
    so_ev  = get_evidence("SalesOpportunity")
    sales_opportunities = []
    for s in so_raw:
        if isinstance(s, dict):
            try:
                sales_opportunities.append(SalesOpportunity(
                    opportunity=s.get("opportunity", ""), category=s.get("category", ""),
                    recommended_approach=s.get("recommended_approach", ""),
                    personalized_hook=s.get("personalized_hook", ""),
                    likely_objection=s.get("likely_objection", ""),
                    objection_handle=s.get("objection_handle", ""),
                    buyer_persona=s.get("buyer_persona", ""),
                    urgency_score=float(s.get("urgency_score", 0.5)),
                    buyer_intent_score=float(s.get("buyer_intent_score", 0.5)),
                    priority=s.get("priority", "Medium"), evidence=so_ev[:1],
                    confidence=float(s.get("confidence", 0.6)),
                ))
            except Exception: pass

    ce_raw = get_output("ConfidenceEvaluator")
    contradictions = []
    for c in ce_raw.get("contradictions", []):
        if isinstance(c, dict):
            try: contradictions.append(Contradiction(**{k: c.get(k, "") for k in Contradiction.model_fields}))
            except Exception: pass

    missing_data_gaps = []
    for g in ce_raw.get("missing_data_gaps", []):
        if isinstance(g, dict):
            try: missing_data_gaps.append(MissingDataGap(**{k: g.get(k, "") for k in MissingDataGap.model_fields}))
            except Exception: pass

    confidence_scores.iteration_reached = len(research_iterations_log)

    return ProspectIntelligence(
        target_domain=domain,
        research_duration_sec=round(time.time() - start_time, 1),
        total_iterations=len(research_iterations_log),
        company=company, tech_stack=tech_stack, pain_points=pain_points,
        decision_makers=decision_makers, growth_signals=growth_signals,
        budget_signals=budget_signals, recent_news=recent_news,
        sales_opportunities=sales_opportunities, confidence_scores=confidence_scores,
        contradictions=contradictions, missing_data_gaps=missing_data_gaps,
        verification_status=ce_raw.get("verification_status", "partial"),
        research_iterations=research_iterations_log,
        all_search_queries=all_queries, agent_reasoning_trace=agent_trace,
    )


# ════════════════════════════════════════════════════════════════════
# MAIN ORCHESTRATOR — run_research_agent()
# ════════════════════════════════════════════════════════════════════

async def run_research_agent(research_input: ResearchInput) -> ProspectIntelligence:
    """
    NeuroSales PRO v4 — Adaptive Research Orchestrator.
    Phases: Data collection → Adaptive loop → Sales synthesis → Assembly.
    """
    from neurosales.agents.strategy import StrategyAgent
    from neurosales.agents.copywriter import CopywriterAgent

    t0           = time.time()
    domain       = normalize_domain(research_input.target_domain)
    company_name = get_company_name(domain)
    deduplicator = SourceDeduplicator()

    print(f"\n{'═'*65}")
    print(f"  🧠 NeuroSales PRO v4 — Research Agent")
    print(f"  🎯 Target: {domain} ({company_name})")
    print(f"  📊 Config: {research_input.max_iterations} iter max, {research_input.confidence_threshold:.0%} threshold")
    print(f"{'═'*65}")

    query_planner = QueryPlanner(company_name, domain)
    all_results:  List[SearchResult] = []
    all_pages:    List[PageData]     = []
    all_queries:  List[str]          = []
    agent_results: Dict[str, AgentResult] = {}
    research_iterations_log: List[ResearchIteration] = []
    agent_trace: List[str] = []

    # ── Phase 1: Initial data collection ────────────────────────────
    print("\n[Phase 1] 🔍 Initial data collection...")
    initial_queries = query_planner.get_initial_queries()
    all_queries.extend(initial_queries)

    results, pages = await asyncio.gather(
        run_searches(initial_queries, deduplicator),
        scrape_company_pages(domain),
    )
    all_results.extend(results)
    all_pages = pages

    print(f"   ✅ {len(all_results)} search results, {sum(1 for p in all_pages if p.success)} pages scraped")
    signals        = extract_heuristic_signals(all_pages, all_results)
    heuristic_tech = detect_tech_heuristic(all_pages, all_results)
    print(f"   ✅ {len(heuristic_tech)} technologies detected heuristically")

    # ── Phase 2: Adaptive research loop ────────────────────────────
    loop = asyncio.get_event_loop()
    ce_agent = None
    confidence_scores = ConfidenceScores()

    for iteration in range(1, research_input.max_iterations + 1):
        iter_start = time.time()
        print(f"\n[Phase 2 — Iter {iteration}/{research_input.max_iterations}] 🤖 Running agents...")

        co_prev = agent_results.get("CompanyIntelligence")
        co_data = co_prev.output if co_prev and co_prev.success else {}

        agents_to_run = [
            CompanyIntelligenceAgent(company_name, domain),
            TechStackAgent(company_name, domain, heuristic_tech),
            PainPointAgent(
                company_name, domain,
                growth_stage=co_data.get("growth_stage", ""),
                employee_count=co_data.get("employee_count_estimate", ""),
                hiring_signals="; ".join(signals.hiring_evidence[:3]),
                funding_signals="; ".join(signals.funding_evidence[:3]),
            ),
            DecisionMakerAgent(
                company_name, domain,
                growth_stage=co_data.get("growth_stage", ""),
                industry=co_data.get("industry", ""),
                employee_count=co_data.get("employee_count_estimate", ""),
            ),
            GrowthSignalAgent(company_name, domain),
        ]

        for agent in agents_to_run:
            prev = agent_results.get(agent.name)
            if iteration > 1 and prev and prev.confidence >= 0.70:
                print(f"   ⏭️  {agent.name} skipped — {prev.confidence:.0%} already sufficient")
                continue
            result = await loop.run_in_executor(None, agent.run, all_results, all_pages)
            if result is None:
                print(f"   ❌ {agent.name} returned None")
                continue
            agent_results[agent.name] = result
            print(f"   {'✅' if result.success else '❌'} {agent.name:<22} conf={result.confidence:.2f}")
            agent_trace.append(
                f"[Iter {iteration}] {agent.name}: conf={result.confidence:.2f} | success={result.success}"
            )

        ce_agent  = ConfidenceEvaluatorAgent(company_name, domain, agent_results)
        ce_result = await loop.run_in_executor(None, ce_agent.run, all_results, all_pages)
        if ce_result:
            agent_results["ConfidenceEvaluator"] = ce_result

        confidence_scores = ce_agent.compute_heuristic_scores(agent_results, all_pages, all_results, deduplicator)
        overall_conf      = confidence_scores.overall

        print(f"\n   📊 Iteration {iteration}: {confidence_bar(overall_conf, 15)}")
        print(f"   Company:{confidence_scores.company_profile:.0%}  Pain:{confidence_scores.pain_points:.0%}  "
              f"DM:{confidence_scores.decision_makers:.0%}  Sales:{confidence_scores.sales_opportunities:.0%}")

        ce_output     = ce_result.output if ce_result else {}
        priority_gaps = ce_output.get("priority_gaps", [])

        research_iterations_log.append(ResearchIteration(
            iteration=iteration, queries_run=initial_queries if iteration == 1 else [],
            new_results_count=len(all_results), gaps_identified=priority_gaps,
            confidence_before=overall_conf, confidence_after=overall_conf,
            agent_outputs={k: v.confidence for k, v in agent_results.items()},
            reasoning=ce_output.get("reasoning", ""),
        ))

        if overall_conf >= research_input.confidence_threshold:
            print(f"\n   ✅ Confidence threshold {research_input.confidence_threshold:.0%} reached")
            break
        if iteration >= research_input.max_iterations:
            print(f"\n   ⚠️  Max iterations reached")
            break

        gap_queries = query_planner.get_gap_queries(priority_gaps, priority_gaps)
        if not gap_queries:
            low_fields = [k for k, v in {"pain_points": confidence_scores.pain_points,
                                          "decision_makers": confidence_scores.decision_makers}.items() if v < 0.60]
            if low_fields:
                gap_queries = query_planner.generate_ai_queries(low_fields)
        if gap_queries:
            print(f"\n   🔍 Gap-fill: {len(gap_queries)} targeted queries...")
            all_queries.extend(gap_queries)
            new_results = await run_searches(gap_queries, deduplicator)
            all_results.extend(new_results)
            signals = extract_heuristic_signals(all_pages, all_results)
            print(f"   ✅ {len(new_results)} new results (total: {len(all_results)})")

    # ── Phase 3: Sales Opportunity Synthesis ───────────────────────
    print("\n[Phase 3] 💡 Sales Opportunity Synthesis...")
    co_data   = agent_results.get("CompanyIntelligence", AgentResult(agent_name="x")).output
    pp_data   = agent_results.get("PainPoint",        AgentResult(agent_name="x")).output.get("pain_points", [])
    ts_data   = [{"technology": t.technology, "category": t.category, "gap_opportunity": t.gap_opportunity}
                 for t in heuristic_tech[:10]]
    gs_data   = agent_results.get("GrowthSignal",    AgentResult(agent_name="x")).output.get("growth_signals", [])
    dm_data   = agent_results.get("DecisionMaker",   AgentResult(agent_name="x")).output.get("decision_makers", [])
    news_data = agent_results.get("GrowthSignal",    AgentResult(agent_name="x")).output.get("recent_news", [])

    so_agent  = SalesOpportunityAgent(company_name, domain, co_data, pp_data, ts_data, gs_data, dm_data)
    so_result = await loop.run_in_executor(None, so_agent.run)
    agent_results["SalesOpportunity"] = so_result
    print(f"   ✅ SalesOpportunity conf={so_result.confidence:.2f}")

    if ce_agent:
        confidence_scores = ce_agent.compute_heuristic_scores(agent_results, all_pages, all_results, deduplicator)

    # ── Phase 3.5: Strategy + Copywriter ───────────────────────────
    print("\n[Phase 3.5] 🎯 Strategy + Copywriter Agents...")
    so_opps = so_result.output.get("sales_opportunities", [])

    strategy_agent = StrategyAgent(
        company=company_name, domain=domain, company_profile=co_data,
        pain_points=pp_data, decision_makers=dm_data,
        sales_opportunities=so_opps, growth_signals=gs_data,
        recent_news=news_data,
        confidence_scores=confidence_scores.model_dump(),
    )
    strategy_result = await loop.run_in_executor(None, strategy_agent.run)
    agent_results["Strategy"] = strategy_result

    if strategy_result.success:
        s = strategy_result.output
        print(f"   ✅ Strategy conf={strategy_result.confidence:.2f} | "
              f"Channel:{s.get('channel')} Tone:{s.get('tone')}")
    else:
        print(f"   ❌ Strategy failed: {strategy_result.error}")

    outreach_drafts = {}
    if strategy_result.success:
        copywriter_agent = CopywriterAgent(
            company=company_name, domain=domain, strategy=strategy_result.output,
            pain_points=pp_data, decision_makers=dm_data,
            growth_signals=gs_data, recent_news=news_data,
            company_profile=co_data, sales_opportunities=so_opps,
        )
        cw_result = await loop.run_in_executor(None, copywriter_agent.run)
        agent_results["Copywriter"] = cw_result
        if cw_result.success:
            meta = cw_result.output.get("_meta", {})
            print(f"   ✅ Copywriter conf={cw_result.confidence:.2f} | "
                  f"critic={meta.get('critic_score', '?')}/10")
            outreach_drafts = cw_result.output
        else:
            print(f"   ❌ Copywriter failed: {cw_result.error}")

    # ── Phase 4: Assembly ───────────────────────────────────────────
    print("\n[Phase 4] 📦 Assembling final output...")
    prospect = _assemble_prospect_intelligence(
        domain=domain, company_name=company_name,
        agent_results=agent_results, heuristic_tech=heuristic_tech,
        confidence_scores=confidence_scores,
        research_iterations_log=research_iterations_log,
        all_queries=all_queries, agent_trace=agent_trace, start_time=t0,
    )
    prospect._outreach_drafts = outreach_drafts
    prospect._strategy = strategy_result.output if strategy_result.success else {}

    elapsed = time.time() - t0
    print(f"\n✅ Research complete in {elapsed:.1f}s | {deduplicator.seen_count} sources | {len(all_queries)} queries")

    return prospect
