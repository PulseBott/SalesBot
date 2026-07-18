"""
neurosales/schemas/models.py
─────────────────────────────
All Pydantic models for the NeuroSales PRO v4 platform.
Single source of truth — import from here everywhere.
"""

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


# ── Enums ────────────────────────────────────────────────────────────

class ConfidenceLevel(str, Enum):
    HIGH   = "high"    # 0.75–1.0
    MEDIUM = "medium"  # 0.50–0.74
    LOW    = "low"     # 0.25–0.49
    WEAK   = "weak"    # 0.0–0.24


class UrgencyLevel(str, Enum):
    CRITICAL = "Critical"
    HIGH     = "High"
    MEDIUM   = "Medium"
    LOW      = "Low"


# ── Evidence layer ───────────────────────────────────────────────────

class Evidence(BaseModel):
    """A single piece of evidence supporting a claim."""
    source_url:   str   = ""
    source_type:  str   = ""   # web_search | scraped_page | job_posting | review | news
    excerpt:      str   = ""   # relevant snippet (max 200 chars)
    retrieval_ts: str   = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    recency_days: Optional[int] = None
    weight:       float = 1.0  # source quality weight (0–2.0)


# ── Core intelligence models ─────────────────────────────────────────

class CompanyProfile(BaseModel):
    name:                    str          = ""
    domain:                  str          = ""
    description:             str          = ""
    industry:                str          = ""
    sub_industry:            str          = ""
    business_model:          str          = ""
    growth_stage: str | None = None
    employee_count_estimate: str          = ""
    headquarters:            str          = ""
    founded_year:            Optional[int]= None
    funding_total:           str          = ""
    last_funding_round:      str          = ""
    last_funding_date:       str          = ""
    annual_revenue_estimate: str          = ""
    key_products:            List[str]    = []
    target_customers:        str          = ""
    primary_competitors:     List[str]    = []
    evidence:                List[Evidence] = []
    confidence:              float        = 0.0


class DecisionMaker(BaseModel):
    title:            str            = ""
    department:       str            = ""
    likely_name:      Optional[str]  = None
    linkedin_url:     Optional[str]  = None
    email_pattern:    Optional[str]  = None
    buying_influence: str            = ""
    pain_alignment:   str            = ""
    outreach_angle:   str            = ""
    discovery_source: str            = ""
    evidence:         List[Evidence] = []
    confidence:       float          = 0.0


class PainPoint(BaseModel):
    category:         str            = ""
    description:      str            = ""
    business_impact:  str            = ""
    inference_method: str            = ""
    urgency:          str            = UrgencyLevel.MEDIUM
    evidence:         List[Evidence] = []
    confidence:       float          = 0.0


class TechStackItem(BaseModel):
    technology:      str            = ""
    category:        str            = ""
    version:         Optional[str]  = None
    adoption_stage:  str            = ""
    gap_opportunity: str            = ""
    evidence:        List[Evidence] = []
    confidence:      float          = 0.0


class GrowthSignal(BaseModel):
    signal_type:       str            = ""
    description:       str            = ""
    velocity:          str            = ""
    sales_implication: str            = ""
    evidence:          List[Evidence] = []
    confidence:        float          = 0.0


class BudgetSignal(BaseModel):
    signal:           str            = ""
    budget_range_est: str            = ""
    implication:      str            = ""
    evidence:         List[Evidence] = []
    confidence:       float          = 0.0


class NewsItem(BaseModel):
    headline:       str   = ""
    summary:        str   = ""
    date:           str   = ""
    source_url:     str   = ""
    signal_type:    str   = ""
    sales_relevance: str  = ""
    relevance_score: float = 0.0


class SalesOpportunity(BaseModel):
    opportunity:          str            = ""
    category:             str            = ""
    recommended_approach: str            = ""
    personalized_hook:    str            = ""
    likely_objection:     str            = ""
    objection_handle:     str            = ""
    buyer_persona:        str            = ""
    urgency_score:        float          = 0.0
    buyer_intent_score:   float          = 0.0
    priority:             str            = UrgencyLevel.MEDIUM
    evidence:             List[Evidence] = []
    confidence:           float          = 0.0


class Contradiction(BaseModel):
    field:      str = ""
    value_a:    str = ""
    source_a:   str = ""
    value_b:    str = ""
    source_b:   str = ""
    resolution: str = ""


class MissingDataGap(BaseModel):
    field:            str = ""
    importance:       str = ""
    suggested_action: str = ""


class ConfidenceScores(BaseModel):
    company_profile:     float = 0.0
    tech_stack:          float = 0.0
    pain_points:         float = 0.0
    decision_makers:     float = 0.0
    growth_signals:      float = 0.0
    budget_signals:      float = 0.0
    sales_opportunities: float = 0.0
    overall:             float = 0.0
    evidence_count:      int   = 0
    source_count:        int   = 0
    iteration_reached:   int   = 0


class ResearchIteration(BaseModel):
    iteration:         int
    queries_run:       List[str]       = []
    new_results_count: int             = 0
    gaps_identified:   List[str]       = []
    confidence_before: float           = 0.0
    confidence_after:  float           = 0.0
    agent_outputs:     Dict[str, Any]  = {}
    reasoning:         str             = ""


class ProspectIntelligence(BaseModel):
    """Full production output schema for NeuroSales PRO v4."""
    # Metadata
    schema_version:         str   = "4.0"
    research_timestamp:     str   = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    target_domain:          str   = ""
    research_duration_sec:  float = 0.0
    total_iterations:       int   = 0
    total_sources_examined: int   = 0

    # Core intelligence
    company:             CompanyProfile      = Field(default_factory=CompanyProfile)
    tech_stack:          List[TechStackItem] = []
    pain_points:         List[PainPoint]     = []
    decision_makers:     List[DecisionMaker] = []
    growth_signals:      List[GrowthSignal]  = []
    budget_signals:      List[BudgetSignal]  = []
    recent_news:         List[NewsItem]      = []
    sales_opportunities: List[SalesOpportunity] = []

    # Quality & verification
    confidence_scores:   ConfidenceScores    = Field(default_factory=ConfidenceScores)
    contradictions:      List[Contradiction] = []
    missing_data_gaps:   List[MissingDataGap]= []
    verification_status: str                 = ""

    # Research trace
    research_iterations:   List[ResearchIteration] = []
    all_search_queries:    List[str]                = []
    agent_reasoning_trace: List[str]                = []

    class Config:
        extra = "allow"   # allows _outreach_drafts, _strategy dynamic attrs


# ── Orchestration schemas ─────────────────────────────────────────────

class ReplyClass(str, Enum):
    POSITIVE       = "positive"
    NEUTRAL        = "neutral"
    NEGATIVE       = "negative"
    INTERESTED     = "interested"
    NOT_INTERESTED = "not_interested"
    MEETING_INTENT = "meeting_intent"
    OBJECTION      = "objection"
    UNSUBSCRIBE    = "unsubscribe"
    BOUNCE         = "bounce"
    NO_REPLY       = "no_reply"


class ProspectStatus(str, Enum):
    COLD         = "cold"
    CONTACTED    = "contacted"
    ENGAGED      = "engaged"
    REPLIED      = "replied"
    MEETING_SET  = "meeting_set"
    NURTURE      = "nurture"
    DISQUALIFIED = "disqualified"
    UNSUBSCRIBED = "unsubscribed"


class EmailSequence(BaseModel):
    prospect_id:      str
    emails:           List[Dict[str, Any]] = []
    current_step:     int   = 0
    last_sent_at:     str   = ""
    engagement_score: float = 0.0


class ProspectEngagementSignals(BaseModel):
    opens:         int = 0
    clicks:        int = 0
    replies:       int = 0
    last_activity: str = ""
    reply_text:    str = ""


class CRMHistory(BaseModel):
    status:                ProspectStatus = ProspectStatus.COLD
    previous_interactions: List[str]      = []
    meetings_booked:       int            = 0


class OrchestrationOutput(BaseModel):
    send_times:           List[str]
    trigger_rules:        List[str]
    crm_tasks:            List[str]
    pause_conditions:     List[str]
    reply_classification: ReplyClass = ReplyClass.NO_REPLY
    next_action:          str
    risk_score:           float

    class Config:
        extra = "allow"


class OrchestrationRequest(BaseModel):
    sequence: EmailSequence
    signals:  ProspectEngagementSignals
    crm:      CRMHistory
    timezone: str = "UTC"


# ── Research input ────────────────────────────────────────────────────

class ResearchInput(BaseModel):
    target_domain:        str
    contact_email:        Optional[str] = None
    max_iterations:       int           = Field(default=3, ge=1, le=4)
    confidence_threshold: float         = Field(default=0.72)
