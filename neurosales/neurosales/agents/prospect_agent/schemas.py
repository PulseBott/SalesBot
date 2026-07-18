"""
neurosales/agents/prospect_agent/schemas.py
────────────────────────────────────────────
Pydantic v2 schemas for the Prospect Intelligence Agent.
Designed to integrate with the existing NeuroSales schema layer.
"""

from __future__ import annotations
from datetime import datetime
from enum import Enum
from typing import Any, Optional
from uuid import UUID, uuid4
from pydantic import AnyHttpUrl, BaseModel, Field, field_validator, model_validator


# ── Enums ──────────────────────────────────────────────────────────────────

class BusinessModel(str, Enum):
    B2B_SAAS      = "B2B SaaS"
    ENTERPRISE    = "Enterprise Software"
    MARKETPLACE   = "Marketplace"
    FINTECH       = "Fintech"
    SERVICES      = "Professional Services"
    ECOMMERCE     = "E-Commerce"
    B2C           = "B2C"
    UNKNOWN       = "Unknown"

class GrowthStage(str, Enum):
    PRE_SEED     = "Pre-Seed"
    SEED         = "Seed"
    SERIES_A     = "Series A"
    SERIES_B     = "Series B"
    SERIES_C_PLUS= "Series C+"
    GROWTH       = "Growth"
    PUBLIC       = "Public"
    BOOTSTRAPPED = "Bootstrapped"
    UNKNOWN      = "Unknown"

class CompanySize(str, Enum):
    STARTUP      = "1-10"
    SMALL        = "11-50"
    SMB          = "51-200"
    MID_MARKET   = "201-1000"
    ENTERPRISE   = "1001-5000"
    LARGE        = "5000+"
    UNKNOWN      = "Unknown"

class AIReadiness(str, Enum):
    EARLY        = "Early"
    AWARE        = "Aware"
    ADOPTING     = "Adopting"
    ADVANCED     = "Advanced"
    UNKNOWN      = "Unknown"

class PainSeverity(str, Enum):
    LOW          = "low"
    MEDIUM       = "medium"
    HIGH         = "high"
    CRITICAL     = "critical"


# ── Input ──────────────────────────────────────────────────────────────────

class ProspectRequest(BaseModel):
    """Input to the Prospect Intelligence pipeline."""
    company_name: str = Field(..., min_length=1, max_length=255)
    website:      str = Field(..., description="Company website URL")
    linkedin_url: Optional[str] = None
    context:      Optional[str] = Field(None, max_length=1000)
    priority:     int = Field(default=5, ge=1, le=10)

    @field_validator("website", mode="before")
    @classmethod
    def _fix_url(cls, v: str) -> str:
        v = v.strip().rstrip("/")
        if not v.startswith(("http://", "https://")):
            v = f"https://{v}"
        return v


# ── Scraped data (internal) ────────────────────────────────────────────────

class ScrapedPage(BaseModel):
    url:         str
    page_type:   str   # homepage | about | careers | pricing | blog | product
    raw_text:    str   = ""
    title:       Optional[str] = None
    meta_desc:   Optional[str] = None
    links:       list[str]     = Field(default_factory=list)
    scraper:     str   = "httpx"
    success:     bool  = True
    error:       Optional[str] = None
    word_count:  int   = 0

    @model_validator(mode="after")
    def _wc(self) -> "ScrapedPage":
        self.word_count = len(self.raw_text.split())
        return self


class ScrapedSite(BaseModel):
    company_name:   str
    website:        str
    pages:          list[ScrapedPage] = Field(default_factory=list)
    total_words:    int = 0
    ok_pages:       int = 0
    fail_pages:     int = 0
    duration_s:     float = 0.0

    @model_validator(mode="after")
    def _stats(self) -> "ScrapedSite":
        self.ok_pages   = sum(1 for p in self.pages if p.success)
        self.fail_pages = sum(1 for p in self.pages if not p.success)
        self.total_words= sum(p.word_count for p in self.pages if p.success)
        return self


# ── Intelligence components ────────────────────────────────────────────────

class TechItem(BaseModel):
    name:       str
    category:   str   # frontend|backend|infra|crm|data|analytics|ai|devtools|payments
    confidence: float = Field(..., ge=0.0, le=1.0)
    evidence:   list[str] = Field(default_factory=list)
    inferred:   bool = False

class PainPoint(BaseModel):
    title:       str
    description: str
    severity:    PainSeverity
    confidence:  float = Field(..., ge=0.0, le=1.0)
    reasoning:   list[str] = Field(default_factory=list)
    signals:     list[str] = Field(default_factory=list)
    angle:       Optional[str] = None

class GrowthSignal(BaseModel):
    type:        str   # hiring|funding|expansion|product_launch|press|partnership
    description: str
    strength:    float = Field(..., ge=0.0, le=1.0)
    source:      str

class Competitor(BaseModel):
    name:            str
    website:         Optional[str] = None
    positioning:     Optional[str] = None
    differentiation: Optional[str] = None
    confidence:      float = Field(..., ge=0.0, le=1.0)

class BuyerPersona(BaseModel):
    title:       str
    department:  str
    seniority:   Optional[str] = None
    pain_points: list[str] = Field(default_factory=list)
    priorities:  list[str] = Field(default_factory=list)
    objections:  list[str] = Field(default_factory=list)
    channels:    list[str] = Field(default_factory=list)

class SalesOpportunity(BaseModel):
    title:       str
    description: str
    angle:       str
    urgency:     str   # low|medium|high
    evidence:    list[str] = Field(default_factory=list)
    score:       float = Field(..., ge=0.0, le=1.0)


# ── Scoring ────────────────────────────────────────────────────────────────

class OpportunityScore(BaseModel):
    overall:              int = Field(..., ge=0, le=100)
    growth_signals:       int = Field(..., ge=0, le=100)
    ai_readiness:         int = Field(..., ge=0, le=100)
    gtm_maturity:         int = Field(..., ge=0, le=100)
    operational_complexity: int = Field(..., ge=0, le=100)
    hiring_velocity:      int = Field(..., ge=0, le=100)
    funding_activity:     int = Field(..., ge=0, le=100)
    explanation:          str
    top_angles:           list[str] = Field(default_factory=list)
    risk_factors:         list[str] = Field(default_factory=list)

class ConfidenceScores(BaseModel):
    overall:         float = Field(..., ge=0.0, le=1.0)
    company_profile: float = Field(..., ge=0.0, le=1.0)
    tech_stack:      float = Field(..., ge=0.0, le=1.0)
    pain_points:     float = Field(..., ge=0.0, le=1.0)
    competitors:     float = Field(..., ge=0.0, le=1.0)
    growth_signals:  float = Field(..., ge=0.0, le=1.0)
    data_volume:     str   # sparse|partial|rich


# ── Company profile ────────────────────────────────────────────────────────

class CompanyProfile(BaseModel):
    name:             str
    website:          str
    industry:         str
    sub_industry:     Optional[str] = None
    business_model:   BusinessModel = BusinessModel.UNKNOWN
    size:             CompanySize   = CompanySize.UNKNOWN
    stage:            GrowthStage   = GrowthStage.UNKNOWN
    headquarters:     Optional[str] = None
    founded:          Optional[int] = None
    employees:        Optional[str] = None
    funding_total:    Optional[str] = None
    last_round:       Optional[str] = None
    description:      Optional[str] = None
    tagline:          Optional[str] = None
    products:         list[str] = Field(default_factory=list)
    markets:          list[str] = Field(default_factory=list)
    ai_readiness:     AIReadiness = AIReadiness.UNKNOWN


# ── Pipeline metadata ──────────────────────────────────────────────────────

class RunMeta(BaseModel):
    run_id:         UUID  = Field(default_factory=uuid4)
    started_at:     datetime = Field(default_factory=datetime.utcnow)
    completed_at:   Optional[datetime] = None
    duration_s:     Optional[float] = None
    pages_scraped:  int = 0
    pages_failed:   int = 0
    llm_calls:      int = 0
    tokens_used:    int = 0
    cost_usd:       float = 0.0
    warnings:       list[str] = Field(default_factory=list)
    version:        str = "1.0.0"


# ── Final output ───────────────────────────────────────────────────────────

class ProspectProfile(BaseModel):
    """
    The complete Prospect Intelligence output.
    Consumed by Strategy, Copywriter, and Follow-up agents.
    """
    company:          CompanyProfile
    tech_stack:       list[TechItem]       = Field(default_factory=list)
    pain_points:      list[PainPoint]      = Field(default_factory=list)
    competitors:      list[Competitor]     = Field(default_factory=list)
    growth_signals:   list[GrowthSignal]   = Field(default_factory=list)
    personas:         list[BuyerPersona]   = Field(default_factory=list)
    opportunities:    list[SalesOpportunity] = Field(default_factory=list)
    score:            OpportunityScore
    summary:          str
    key_insights:     list[str]            = Field(default_factory=list)
    next_actions:     list[str]            = Field(default_factory=list)
    confidence:       ConfidenceScores
    sources:          list[dict]           = Field(default_factory=list)
    meta:             RunMeta

    def to_context(self) -> dict[str, Any]:
        """Compact context for downstream agents — minimises token usage."""
        return {
            "company": {
                "name":     self.company.name,
                "industry": self.company.industry,
                "model":    self.company.business_model.value,
                "size":     self.company.size.value,
                "stage":    self.company.stage.value,
                "ai":       self.company.ai_readiness.value,
            },
            "tech":  [{"name": t.name, "cat": t.category, "conf": round(t.confidence, 2)}
                      for t in self.tech_stack if t.confidence > 0.5][:12],
            "pains": [{"title": p.title, "sev": p.severity.value, "angle": p.angle}
                      for p in sorted(self.pain_points, key=lambda x: x.confidence, reverse=True)[:5]],
            "score": self.score.overall,
            "angles": self.score.top_angles[:3],
            "persona": self.personas[0].model_dump() if self.personas else None,
            "summary": self.summary[:800],
        }
