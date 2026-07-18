"""
neurosales/agents/prospect_agent/pipeline.py
─────────────────────────────────────────────
The Prospect Intelligence Agent — full async pipeline.

Uses the existing neurosales/core/llm.py (OpenRouter-backed) and
neurosales/tools/scraper.py for web scraping.

Pipeline stages (concurrent where safe):
  1. Scrape website (Firecrawl + httpx fallback)
  2a. Company profile extraction   ┐
  2b. Tech stack detection         ├── concurrent
  2c. Growth signals               ┘
  3a. Pain point inference         ┐
  3b. Competitor analysis          ├── concurrent
  4a. Buyer personas               ┐
  4b. Opportunity scoring          ├── concurrent
  4c. Sales opportunities          ┘
  5.  Strategic summary + insights + actions
  6.  Normalise + confidence + assemble
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from datetime import datetime
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup
from tenacity import retry, stop_after_attempt, wait_exponential

from neurosales.core.config import settings
from neurosales.core.llm import async_openai_client, safe_json_parse

from .prompts import (
    COMPANY_PROFILE_PROMPT, COMPETITORS_PROMPT, GROWTH_SIGNALS_PROMPT,
    KEY_INSIGHTS_PROMPT, NEXT_ACTIONS_PROMPT, OPPORTUNITIES_PROMPT,
    PAIN_POINTS_PROMPT, PERSONAS_PROMPT, SCORING_PROMPT, SUMMARY_PROMPT,
    SYSTEM_ANALYST, TECH_STACK_PROMPT,
)
from .schemas import (
    AIReadiness, BusinessModel, BuyerPersona, CompanyProfile, CompanySize,
    Competitor, ConfidenceScores, GrowthSignal, GrowthStage, OpportunityScore,
    PainPoint, PainSeverity, ProspectProfile, ProspectRequest, RunMeta,
    SalesOpportunity, ScrapedPage, ScrapedSite, TechItem,
)

import logging
logger = logging.getLogger("NeuroSales.ProspectAgent")

# ── Page type classifier ───────────────────────────────────────────────────

_PAGE_PATTERNS = {
    "homepage":  ["/"],
    "about":     ["/about", "/about-us", "/company", "/our-story"],
    "careers":   ["/careers", "/jobs", "/join", "/work-with-us", "/hiring"],
    "pricing":   ["/pricing", "/plans"],
    "blog":      ["/blog", "/news", "/articles", "/insights"],
    "product":   ["/product", "/products", "/platform", "/features", "/solutions"],
    "customers": ["/customers", "/case-studies", "/testimonials"],
}

def _classify(url: str) -> str:
    p = url.lower()
    for ptype, patterns in _PAGE_PATTERNS.items():
        if any(pat in p for pat in patterns):
            return ptype
    return "unknown"

# ── Tech stack rules ───────────────────────────────────────────────────────

TECH_RULES: dict[str, dict] = {
    "React":           {"cat": "frontend",  "pats": [r"react(?:\.min)?\.js", r"__react", r"data-reactroot"]},
    "Next.js":         {"cat": "frontend",  "pats": [r"/_next/static", r"__NEXT_DATA__"]},
    "Vue.js":          {"cat": "frontend",  "pats": [r"vue(?:\.min)?\.js", r"__vue__"]},
    "Angular":         {"cat": "frontend",  "pats": [r"angular(?:\.min)?\.js", r"ng-version"]},
    "Google Analytics":{"cat": "analytics", "pats": [r"google-analytics\.com", r"gtag\(", r"googletagmanager"]},
    "Segment":         {"cat": "analytics", "pats": [r"cdn\.segment\.com", r"analytics\.load"]},
    "HubSpot":         {"cat": "crm",       "pats": [r"js\.hs-scripts\.com", r"hbspt\."]},
    "Salesforce":      {"cat": "crm",       "pats": [r"salesforce\.com", r"force\.com"]},
    "Intercom":        {"cat": "crm",       "pats": [r"widget\.intercom\.io", r"intercomSettings"]},
    "Stripe":          {"cat": "payments",  "pats": [r"js\.stripe\.com"]},
    "AWS":             {"cat": "infra",     "pats": [r"amazonaws\.com", r"cloudfront\.net"]},
    "Vercel":          {"cat": "infra",     "pats": [r"vercel\.app", r"_vercel"]},
    "Cloudflare":      {"cat": "infra",     "pats": [r"cloudflare"]},
    "Sentry":          {"cat": "devtools",  "pats": [r"browser\.sentry-cdn\.com", r"sentry\.io"]},
    "Datadog":         {"cat": "devtools",  "pats": [r"datadoghq\.com", r"DD_RUM"]},
    "Mixpanel":        {"cat": "analytics", "pats": [r"mixpanel", r"cdn\.mxpnl\.com"]},
}

JOB_KEYWORDS: dict[str, list[str]] = {
    "Kubernetes":       ["kubernetes", "k8s", "helm"],
    "Docker":           ["docker", "containeris"],
    "Terraform":        ["terraform", "infrastructure as code"],
    "Snowflake":        ["snowflake"],
    "dbt":              ["dbt", "data build tool"],
    "Kafka":            ["kafka", "confluent"],
    "Python":           ["python", "django", "flask", "fastapi"],
    "TypeScript":       ["typescript"],
    "GraphQL":          ["graphql", "apollo"],
    "PostgreSQL":       ["postgres", "postgresql"],
    "MongoDB":          ["mongodb"],
    "Redis":            ["redis", "elasticache"],
    "AWS":              ["aws", "amazon web services", "ec2", "lambda"],
    "GCP":              ["gcp", "google cloud", "bigquery"],
    "Azure":            ["azure", "microsoft azure"],
    "Machine Learning": ["machine learning", "mlops", "model training"],
    "LLM/AI":           ["llm", "large language model", "rag", "langchain", "openai"],
}


# ══════════════════════════════════════════════════════════════════════════════
# Scraping layer
# ══════════════════════════════════════════════════════════════════════════════

PRIORITY_PATHS = ["", "/about", "/about-us", "/careers", "/jobs",
                  "/pricing", "/blog", "/product", "/platform",
                  "/solutions", "/customers"]


async def _scrape_page_httpx(url: str, client: httpx.AsyncClient) -> ScrapedPage:
    """Lightweight httpx + BeautifulSoup scrape for a single page."""
    ptype = _classify(url)
    try:
        r = await client.get(url, timeout=15, follow_redirects=True)
        r.raise_for_status()
        soup = BeautifulSoup(r.text, "lxml")
        for tag in soup.find_all(["script", "style", "nav", "footer", "header"]):
            tag.decompose()
        text = re.sub(r"\s+", " ", soup.get_text(separator=" ")).strip()
        title = soup.title.string.strip() if soup.title else None
        meta  = (soup.find("meta", attrs={"name": "description"}) or {})
        mdesc = meta.get("content", "") if isinstance(meta, dict) else ""
        # Extract same-domain links
        base_dom = urlparse(url).netloc
        links = list({
            f"{urlparse(url).scheme}://{urlparse(urljoin(url, a['href'])).netloc}{urlparse(urljoin(url, a['href'])).path}"
            for a in soup.find_all("a", href=True)
            if urlparse(urljoin(url, a["href"])).netloc == base_dom
        })[:20]
        return ScrapedPage(url=url, page_type=ptype, raw_text=text[:12_000],
                           title=title, meta_desc=mdesc, links=links, scraper="httpx")
    except Exception as exc:
        logger.warning(f"scrape_failed url={url} err={str(exc)[:80]}")
        return ScrapedPage(url=url, page_type=ptype, success=False, error=str(exc)[:100], scraper="httpx")


async def _scrape_firecrawl(website: str) -> list[dict]:
    """Call Firecrawl /v1/crawl and poll for results."""
    if not settings.firecrawl_api_key:
        return []
    headers = {"Authorization": f"Bearer {settings.firecrawl_api_key}",
               "Content-Type": "application/json"}
    payload = {
        "url": website, "limit": 8,
        "scrapeOptions": {"formats": ["markdown"], "onlyMainContent": True},
        "excludePaths": ["*/legal*", "*/privacy*", "*/terms*", "*/sitemap*"],
    }
    async with httpx.AsyncClient(timeout=90) as client:
        try:
            r = await client.post("https://api.firecrawl.dev/v1/crawl",
                                  headers=headers, json=payload)
            r.raise_for_status()
            job_id = r.json().get("id")
            if not job_id:
                return []
            for _ in range(25):
                await asyncio.sleep(4)
                sr = await client.get(f"https://api.firecrawl.dev/v1/crawl/{job_id}", headers=headers)
                sr.raise_for_status()
                data = sr.json()
                if data.get("status") == "completed":
                    return data.get("data", [])
                if data.get("status") in ("failed", "cancelled"):
                    return []
        except Exception as exc:
            logger.warning(f"firecrawl_error: {exc}")
    return []


async def scrape_website(req: ProspectRequest) -> ScrapedSite:
    """Full scraping pipeline: Firecrawl primary, httpx fallback."""
    t0 = time.perf_counter()
    website = req.website
    pages: list[ScrapedPage] = []
    seen: set[str] = set()

    # Try Firecrawl first
    fc_pages = await _scrape_firecrawl(website)
    for p in fc_pages:
        meta = p.get("metadata", {})
        url  = meta.get("url") or p.get("url", "")
        if not url or url in seen:
            continue
        seen.add(url)
        md   = p.get("markdown", "") or p.get("content", "")
        text = re.sub(r"[#*`\[\]>~]", "", md)
        text = re.sub(r"\s+", " ", text).strip()
        pages.append(ScrapedPage(url=url, page_type=_classify(url),
                                 raw_text=text[:12_000], title=meta.get("title"),
                                 meta_desc=meta.get("description"), scraper="firecrawl",
                                 success=bool(text)))

    # httpx fallback for key missing pages
    target_urls = [urljoin(website, p) for p in PRIORITY_PATHS
                   if urljoin(website, p) not in seen][:8]
    if target_urls:
        headers = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                   "AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36"}
        async with httpx.AsyncClient(headers=headers, follow_redirects=True) as client:
            tasks = [_scrape_page_httpx(u, client) for u in target_urls]
            results = await asyncio.gather(*tasks, return_exceptions=True)
            for u, r in zip(target_urls, results):
                if isinstance(r, ScrapedPage) and u not in seen:
                    pages.append(r)
                    seen.add(u)

    return ScrapedSite(
        company_name=req.company_name, website=website, pages=pages,
        duration_s=round(time.perf_counter() - t0, 2),
    )


# ══════════════════════════════════════════════════════════════════════════════
# LLM helper (uses existing async_openai_client from core/llm.py)
# ══════════════════════════════════════════════════════════════════════════════

_token_log: dict[str, int] = {"total": 0, "calls": 0}

@retry(stop=stop_after_attempt(2), wait=wait_exponential(min=3, max=20))
async def _llm_json(system: str, user: str, label: str = "llm",
                    max_tokens: int = 2000) -> Any:
    """Call the LLM (via OpenRouter) and parse JSON response."""
    resp = await async_openai_client.chat.completions.create(
        model=settings.model_premium,
        messages=[{"role": "system", "content": system},
                  {"role": "user",   "content": user}],
        response_format={"type": "json_object"},
        temperature=0.1,
        max_tokens=max_tokens,
    )
    content = resp.choices[0].message.content or ""
    if resp.usage:
        _token_log["total"] += resp.usage.total_tokens
        _token_log["calls"] += 1
    logger.debug(f"llm_call label={label} tokens={getattr(resp.usage,'total_tokens',0)}")
    return safe_json_parse(content, fallback=None)

@retry(stop=stop_after_attempt(2), wait=wait_exponential(min=3, max=20))
async def _llm_text(system: str, user: str, label: str = "llm",
                    max_tokens: int = 1200) -> str:
    """Call the LLM for free-text (non-JSON) response."""
    resp = await async_openai_client.chat.completions.create(
        model=settings.model_premium,
        messages=[{"role": "system", "content": system},
                  {"role": "user",   "content": user}],
        temperature=0.25,
        max_tokens=max_tokens,
    )
    content = resp.choices[0].message.content or ""
    if resp.usage:
        _token_log["total"] += resp.usage.total_tokens
        _token_log["calls"] += 1
    return content.strip()


# ══════════════════════════════════════════════════════════════════════════════
# Extraction functions
# ══════════════════════════════════════════════════════════════════════════════

def _text_by_type(site: ScrapedSite, types: list[str], cap: int = 8000) -> str:
    parts = []
    for t in types:
        for p in site.pages:
            if p.page_type == t and p.success and p.raw_text:
                parts.append(p.raw_text)
    return " ".join(parts)[:cap]

def _all_text(site: ScrapedSite, cap: int = 10000) -> str:
    return " ".join(p.raw_text for p in site.pages if p.success)[:cap]


async def extract_company_profile(site: ScrapedSite, website: str) -> CompanyProfile:
    content = _text_by_type(site, ["homepage", "about"])
    raw = await _llm_json(SYSTEM_ANALYST,
                          COMPANY_PROFILE_PROMPT.format(
                              company_name=site.company_name,
                              content=content[:7000]),
                          label="company_profile")
    if not raw:
        return CompanyProfile(name=site.company_name, website=website, industry="Unknown")
    def se(cls, v, d):
        if not v: return d
        try: return cls(v)
        except: return next((m for m in cls if m.value.lower() == str(v).lower()), d)
    return CompanyProfile(
        name=raw.get("name") or site.company_name,
        website=website,
        industry=raw.get("industry") or "Unknown",
        sub_industry=raw.get("sub_industry"),
        business_model=se(BusinessModel, raw.get("business_model"), BusinessModel.UNKNOWN),
        size=se(CompanySize, raw.get("size"), CompanySize.UNKNOWN),
        stage=se(GrowthStage, raw.get("stage"), GrowthStage.UNKNOWN),
        headquarters=raw.get("headquarters"),
        founded=raw.get("founded"),
        employees=raw.get("employees"),
        funding_total=raw.get("funding_total"),
        last_round=raw.get("last_round"),
        description=raw.get("description"),
        tagline=raw.get("tagline"),
        products=raw.get("products") or [],
        markets=raw.get("markets") or [],
        ai_readiness=se(AIReadiness, raw.get("ai_readiness"), AIReadiness.UNKNOWN),
    )


def detect_tech_rules(site: ScrapedSite) -> list[TechItem]:
    combined = _all_text(site, 20000).lower()
    all_html  = " ".join(p.raw_text for p in site.pages if p.raw_text)
    items: list[TechItem] = []
    for name, cfg in TECH_RULES.items():
        best, evid = 0.0, []
        for pat in cfg["pats"]:
            if re.search(pat, all_html, re.IGNORECASE):
                best = max(best, 0.92)
                evid.append(f"Pattern: {pat}")
        if best > 0:
            items.append(TechItem(name=name, category=cfg["cat"],
                                  confidence=best, evidence=evid[:2], inferred=False))
    # Job keyword detection
    careers = _text_by_type(site, ["careers"]).lower()
    if careers:
        for tech, kws in JOB_KEYWORDS.items():
            matches = [kw for kw in kws if kw in careers]
            if matches:
                freq = sum(careers.count(kw) for kw in matches)
                conf = min(0.3 + freq * 0.05, 0.82)
                items.append(TechItem(name=tech, category="backend",
                                      confidence=conf,
                                      evidence=[f"Job mentions: {', '.join(matches[:2])}"],
                                      inferred=True))
    return items


async def extract_tech_stack(site: ScrapedSite, rule_detected: list[TechItem]) -> list[TechItem]:
    html_signals = " ".join(p.raw_text[:500] for p in site.pages if p.raw_text)[:3000]
    job_kws      = _text_by_type(site, ["careers"], 4000)
    detected_str = ", ".join(t.name for t in rule_detected) or "none"
    raw = await _llm_json(SYSTEM_ANALYST,
                          TECH_STACK_PROMPT.format(
                              company_name=site.company_name,
                              html_signals=html_signals,
                              job_keywords=job_kws,
                              detected=detected_str),
                          label="tech_stack")
    llm_items: list[TechItem] = []
    if isinstance(raw, list):
        for item in raw:
            if item.get("name"):
                llm_items.append(TechItem(
                    name=item["name"], category=item.get("category", "backend"),
                    confidence=float(item.get("confidence", 0.5)),
                    evidence=item.get("evidence", []), inferred=bool(item.get("inferred", True))))
    # Merge: prefer higher confidence
    merged: dict[str, TechItem] = {}
    for t in rule_detected + llm_items:
        k = t.name.lower()
        if k not in merged or t.confidence > merged[k].confidence:
            merged[k] = t
    return sorted(merged.values(), key=lambda x: x.confidence, reverse=True)


async def infer_pain_points(site: ScrapedSite, profile: CompanyProfile,
                            tech: list[TechItem]) -> list[PainPoint]:
    ctx = (f"Industry: {profile.industry}\nModel: {profile.business_model.value}\n"
           f"Size: {profile.size.value}\nStage: {profile.stage.value}\n"
           f"Products: {', '.join(profile.products[:4])}\n"
           f"Tech: {', '.join(t.name for t in tech[:8])}")
    signals = _text_by_type(site, ["homepage", "about", "pricing", "product", "customers"])
    raw = await _llm_json(SYSTEM_ANALYST,
                          PAIN_POINTS_PROMPT.format(
                              company_name=profile.name,
                              stage=profile.stage.value,
                              industry=profile.industry,
                              context=ctx, signals=signals[:5000]),
                          label="pain_points", max_tokens=2500)
    if not isinstance(raw, list):
        return []
    def se(v, d):
        try: return PainSeverity(v)
        except: return d
    return [PainPoint(
        title=i["title"], description=i.get("description",""),
        severity=se(i.get("severity"), PainSeverity.MEDIUM),
        confidence=float(i.get("confidence", 0.5)),
        reasoning=i.get("reasoning") or [],
        signals=i.get("signals") or [],
        angle=i.get("angle"))
        for i in raw if i.get("title")]


async def extract_growth_signals(site: ScrapedSite) -> list[GrowthSignal]:
    raw = await _llm_json(SYSTEM_ANALYST,
                          GROWTH_SIGNALS_PROMPT.format(
                              company_name=site.company_name,
                              careers=_text_by_type(site, ["careers"], 3000),
                              news=_text_by_type(site, ["blog"], 3000),
                              general=_text_by_type(site, ["homepage","about"], 2000)),
                          label="growth_signals")
    if not isinstance(raw, list):
        return []
    return [GrowthSignal(type=i.get("type","unknown"),
                         description=i.get("description",""),
                         strength=float(i.get("strength", 0.5)),
                         source=i.get("source","website"))
            for i in raw if i.get("description")]


async def analyze_competitors(site: ScrapedSite, profile: CompanyProfile) -> list[Competitor]:
    prod_lang = _text_by_type(site, ["homepage","product","pricing","customers"])
    raw = await _llm_json(SYSTEM_ANALYST,
                          COMPETITORS_PROMPT.format(
                              company_name=profile.name,
                              profile=profile.model_dump_json(indent=2)[:2000],
                              product_language=prod_lang[:4000]),
                          label="competitors")
    if not isinstance(raw, list):
        return []
    return sorted([Competitor(
        name=i.get("name",""), website=i.get("website"),
        positioning=i.get("positioning"), differentiation=i.get("differentiation"),
        confidence=float(i.get("confidence", 0.5)))
        for i in raw if i.get("name")],
        key=lambda c: c.confidence, reverse=True)


async def generate_personas(profile: CompanyProfile, pains: list[PainPoint],
                            tech: list[TechItem]) -> list[BuyerPersona]:
    pains_str = "\n".join(f"- {p.title} ({p.severity.value})" for p in pains[:5])
    raw = await _llm_json(SYSTEM_ANALYST,
                          PERSONAS_PROMPT.format(
                              company_name=profile.name,
                              profile_json=profile.model_dump_json(indent=2)[:2000],
                              pains=pains_str,
                              tech=", ".join(t.name for t in tech[:8])),
                          label="personas")
    if not isinstance(raw, list):
        return []
    return [BuyerPersona(
        title=i.get("title","Unknown"), department=i.get("department","Unknown"),
        seniority=i.get("seniority"),
        pain_points=i.get("pain_points") or [],
        priorities=i.get("priorities") or [],
        objections=i.get("objections") or [],
        channels=i.get("channels") or [])
        for i in raw if i.get("title")]


async def score_opportunity(profile: CompanyProfile, pains: list[PainPoint],
                            signals: list[GrowthSignal], tech: list[TechItem],
                            competitors: list[Competitor],
                            personas: list[BuyerPersona]) -> OpportunityScore:
    data = {
        "company": profile.model_dump(),
        "pain_points": [p.model_dump() for p in pains[:5]],
        "growth_signals": [s.model_dump() for s in signals[:5]],
        "tech_stack": [t.name for t in tech[:10]],
        "competitors_found": len(competitors),
    }
    raw = await _llm_json(SYSTEM_ANALYST,
                          SCORING_PROMPT.format(
                              company_name=profile.name,
                              profile_json=json.dumps(data, default=str)[:5000]),
                          label="scoring")
    def ci(v, d=50): 
        try: return max(0, min(100, int(v)))
        except: return d
    if not raw:
        raw = {}
    return OpportunityScore(
        overall=ci(raw.get("overall")),
        growth_signals=ci(raw.get("growth_signals")),
        ai_readiness=ci(raw.get("ai_readiness")),
        gtm_maturity=ci(raw.get("gtm_maturity")),
        operational_complexity=ci(raw.get("operational_complexity")),
        hiring_velocity=ci(raw.get("hiring_velocity")),
        funding_activity=ci(raw.get("funding_activity")),
        explanation=raw.get("explanation","Score computed from available signals."),
        top_angles=raw.get("top_angles") or [],
        risk_factors=raw.get("risk_factors") or [],
    )


async def generate_opportunities(profile: CompanyProfile, pains: list[PainPoint],
                                  signals: list[GrowthSignal],
                                  tech: list[TechItem]) -> list[SalesOpportunity]:
    data = {
        "company": profile.model_dump(),
        "pain_points": [p.model_dump() for p in pains[:5]],
        "growth_signals": [s.model_dump() for s in signals[:5]],
        "tech": [t.name for t in tech[:8]],
    }
    raw = await _llm_json(SYSTEM_ANALYST,
                          OPPORTUNITIES_PROMPT.format(
                              company_name=profile.name,
                              profile_json=json.dumps(data, default=str)[:5000]),
                          label="opportunities")
    if not isinstance(raw, list):
        return []
    return sorted([SalesOpportunity(
        title=i.get("title",""), description=i.get("description",""),
        angle=i.get("angle",""), urgency=i.get("urgency","medium"),
        evidence=i.get("evidence") or [],
        score=float(i.get("score", 0.5)))
        for i in raw if i.get("title")],
        key=lambda x: x.score, reverse=True)


async def generate_summary(website: str, profile: CompanyProfile,
                            pains: list[PainPoint], signals: list[GrowthSignal],
                            tech: list[TechItem], competitors: list[Competitor],
                            personas: list[BuyerPersona],
                            opportunities: list[SalesOpportunity],
                            score: OpportunityScore) -> str:
    data = {
        "company": profile.model_dump(),
        "score": score.overall,
        "pains": [{"title": p.title, "sev": p.severity.value, "angle": p.angle}
                  for p in sorted(pains, key=lambda x: x.confidence, reverse=True)[:4]],
        "signals": [{"type": s.type, "desc": s.description[:150]} for s in signals[:4]],
        "tech": [t.name for t in tech[:8]],
        "competitors": [c.name for c in competitors[:5]],
        "personas": [{"title": p.title, "priorities": p.priorities[:3]} for p in personas[:3]],
        "top_opportunities": [{"title": o.title, "angle": o.angle} for o in opportunities[:3]],
        "angles": score.top_angles,
    }
    return await _llm_text(SYSTEM_ANALYST,
                           SUMMARY_PROMPT.format(
                               company_name=profile.name,
                               profile_json=json.dumps(data, default=str)[:6000]),
                           label="summary", max_tokens=1000)


async def _safe(coro, default):
    try:
        r = await coro
        return r if r is not None else default
    except Exception as e:
        logger.warning(f"task_failed: {e}")
        return default


def _build_confidence(site: ScrapedSite, profile: CompanyProfile,
                      tech: list[TechItem], pains: list[PainPoint],
                      competitors: list[Competitor], signals: list[GrowthSignal]) -> ConfidenceScores:
    # Profile score
    p_score = sum([
        0.15 if profile.industry != "Unknown" else 0,
        0.15 if profile.business_model != BusinessModel.UNKNOWN else 0,
        0.15 if profile.size != CompanySize.UNKNOWN else 0,
        0.15 if profile.stage != GrowthStage.UNKNOWN else 0,
        0.10 if profile.description else 0,
        0.10 if profile.products else 0,
        0.10 if profile.markets else 0,
        0.10 if site.ok_pages >= 3 else 0,
    ])
    # Tech score
    t_score = min(len([t for t in tech if t.confidence >= 0.8]) * 0.10 + len(tech) * 0.04, 1.0)
    # Pain score
    pp_score = min(len(pains) * 0.08 + len([p for p in pains if p.confidence >= 0.7]) * 0.08, 1.0)
    # Competitor score
    c_score = min(len(competitors) * 0.10 + 0.20, 1.0)
    # Signals score
    sg_score = min(len(set(s.type for s in signals)) * 0.15, 1.0) if signals else 0.1
    overall = p_score*0.30 + t_score*0.15 + pp_score*0.25 + c_score*0.10 + sg_score*0.20
    volume = ("rich" if site.total_words >= 5000 and site.ok_pages >= 4
              else "partial" if site.total_words >= 1500 or site.ok_pages >= 2
              else "sparse")
    return ConfidenceScores(
        overall=round(min(overall, 1.0), 3),
        company_profile=round(p_score, 3),
        tech_stack=round(t_score, 3),
        pain_points=round(pp_score, 3),
        competitors=round(c_score, 3),
        growth_signals=round(sg_score, 3),
        data_volume=volume,
    )


# ══════════════════════════════════════════════════════════════════════════════
# Main orchestrator
# ══════════════════════════════════════════════════════════════════════════════

async def run_prospect_agent(req: ProspectRequest) -> ProspectProfile:
    """
    Execute the full Prospect Intelligence pipeline.
    Returns a ProspectProfile ready for downstream agents.
    """
    t0 = time.perf_counter()
    meta = RunMeta(started_at=datetime.utcnow())
    _token_log["total"] = 0
    _token_log["calls"] = 0

    logger.info(f"prospect_agent_start company={req.company_name} site={req.website}")

    # Stage 1: Scrape
    site = await _safe(scrape_website(req), ScrapedSite(
        company_name=req.company_name, website=req.website))
    meta.pages_scraped = site.ok_pages
    meta.pages_failed  = site.fail_pages

    if site.ok_pages == 0:
        logger.warning("No pages scraped — using minimal profile")

    # Stage 2: Parallel extraction
    rule_tech = detect_tech_rules(site)
    profile, tech, signals = await asyncio.gather(
        _safe(extract_company_profile(site, req.website),
              CompanyProfile(name=req.company_name, website=req.website, industry="Unknown")),
        _safe(extract_tech_stack(site, rule_tech), rule_tech),
        _safe(extract_growth_signals(site), []),
    )

    # Stage 3: Parallel inference
    pains, competitors = await asyncio.gather(
        _safe(infer_pain_points(site, profile, tech), []),
        _safe(analyze_competitors(site, profile), []),
    )

    # Stage 4: Parallel generation
    personas, opp_score, opportunities = await asyncio.gather(
        _safe(generate_personas(profile, pains, tech), []),
        _safe(score_opportunity(profile, pains, signals, tech, competitors, []),
              OpportunityScore(overall=40, growth_signals=40, ai_readiness=40,
                               gtm_maturity=40, operational_complexity=40,
                               hiring_velocity=40, funding_activity=40,
                               explanation="Score limited by available data.",
                               top_angles=[], risk_factors=[])),
        _safe(generate_opportunities(profile, pains, signals, tech), []),
    )

    # Stage 5: Narrative (summary + insights + actions) — concurrent
    data_compact = json.dumps({
        "company": profile.model_dump(), "score": opp_score.overall,
        "pains": [p.title for p in pains[:5]],
        "signals": [s.type for s in signals[:4]],
        "tech": [t.name for t in tech[:8]],
    }, default=str)[:4000]

    summary, insights, actions = await asyncio.gather(
        _safe(generate_summary(req.website, profile, pains, signals, tech,
                               competitors, personas, opportunities, opp_score),
              f"{profile.name} — intelligent summary pending."),
        _safe(_llm_json(SYSTEM_ANALYST,
                        KEY_INSIGHTS_PROMPT.format(
                            company_name=profile.name, profile_json=data_compact),
                        label="insights"), []),
        _safe(_llm_json(SYSTEM_ANALYST,
                        NEXT_ACTIONS_PROMPT.format(
                            company_name=profile.name,
                            score=opp_score.overall, profile_json=data_compact),
                        label="actions"), []),
    )
    key_insights = insights if isinstance(insights, list) else []
    next_actions = actions  if isinstance(actions, list)  else []

    # Stage 6: Confidence + assemble
    confidence = _build_confidence(site, profile, tech, pains, competitors, signals)
    sources = [{"url": p.url, "type": p.page_type, "words": p.word_count}
               for p in site.pages if p.success]

    meta.completed_at = datetime.utcnow()
    meta.duration_s   = round(time.perf_counter() - t0, 2)
    meta.llm_calls    = _token_log["calls"]
    meta.tokens_used  = _token_log["total"]
    meta.cost_usd     = round(_token_log["total"] / 1_000_000 * 7.5, 5)  # ~GPT-4o blended

    logger.info(f"prospect_agent_done company={profile.name} "
                f"score={opp_score.overall} duration={meta.duration_s}s "
                f"tokens={meta.tokens_used} cost=${meta.cost_usd}")

    return ProspectProfile(
        company=profile, tech_stack=tech, pain_points=pains,
        competitors=competitors, growth_signals=signals,
        personas=personas, opportunities=opportunities,
        score=opp_score, summary=summary,
        key_insights=key_insights[:7],
        next_actions=next_actions[:5],
        confidence=confidence, sources=sources, meta=meta,
    )
