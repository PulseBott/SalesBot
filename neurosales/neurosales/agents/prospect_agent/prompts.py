"""
neurosales/agents/prospect_agent/prompts.py
────────────────────────────────────────────
All GPT-4o prompt templates for the Prospect Intelligence Agent.
Uses OpenRouter as the LLM gateway (compatible with existing core/llm.py).
"""

SYSTEM_ANALYST = """\
You are an elite B2B sales intelligence analyst combining the strategic rigour of a \
McKinsey engagement manager with the commercial instincts of a top-performing Enterprise AE.

Your role: transform raw company intelligence into structured, actionable sales profiles.

RULES:
1. Return strict valid JSON only — no markdown, no prose wrappers.
2. Ground every inference in evidence from the content provided.
3. Be specific. Reject boilerplate. Generic answers are worthless.
4. Confidence scores must reflect actual evidence quality (0.0–1.0).
5. If data is insufficient for a field, use null — never hallucinate.
"""

# ── Company profile ────────────────────────────────────────────────────────

COMPANY_PROFILE_PROMPT = """\
Analyse this scraped website content for {company_name} and extract a company profile.

CONTENT:
{content}

Return JSON with EXACTLY this schema (no extra keys):
{{
  "name": "string",
  "industry": "string (specific, not generic)",
  "sub_industry": "string or null",
  "business_model": "one of: B2B SaaS | Enterprise Software | Marketplace | Fintech | Professional Services | E-Commerce | B2C | Unknown",
  "size": "one of: 1-10 | 11-50 | 51-200 | 201-1000 | 1001-5000 | 5000+ | Unknown",
  "stage": "one of: Pre-Seed | Seed | Series A | Series B | Series C+ | Growth | Public | Bootstrapped | Unknown",
  "headquarters": "City, Country or null",
  "founded": integer_or_null,
  "employees": "string like '~500' or null",
  "funding_total": "string like '$50M' or null",
  "last_round": "string like 'Series B, March 2024' or null",
  "description": "2-3 sentence factual description",
  "tagline": "official tagline or null",
  "products": ["list of main products/services"],
  "markets": ["list of target customer segments"],
  "ai_readiness": "one of: Early | Aware | Adopting | Advanced | Unknown"
}}
"""

# ── Pain points ────────────────────────────────────────────────────────────

PAIN_POINTS_PROMPT = """\
Analyse {company_name} — a {stage} {industry} company.

COMPANY CONTEXT:
{context}

SCRAPED SIGNALS:
{signals}

Infer the 5-8 most probable BUYER PAIN POINTS using chain-of-thought reasoning.

Consider: growth pressures at their stage, hiring signals, tech stack gaps, \
product terminology, classic inflection-point bottlenecks.

Return JSON array:
[
  {{
    "title": "concise pain name",
    "description": "detailed explanation",
    "severity": "low | medium | high | critical",
    "confidence": 0.0_to_1.0,
    "reasoning": ["step 1", "step 2", ...],
    "signals": ["specific signal from content"],
    "angle": "how to position your solution"
  }}
]
Order by confidence descending.
"""

# ── Tech stack ─────────────────────────────────────────────────────────────

TECH_STACK_PROMPT = """\
Analyse technical signals from {company_name}.

HTML/SCRIPT SIGNALS:
{html_signals}

JOB POSTING KEYWORDS:
{job_keywords}

ALREADY DETECTED (rule-based):
{detected}

Infer the complete technology stack. Return JSON array:
[
  {{
    "name": "technology name",
    "category": "frontend | backend | infra | crm | data | analytics | ai | devtools | security | payments",
    "confidence": 0.0_to_1.0,
    "evidence": ["evidence list"],
    "inferred": boolean
  }}
]
Cover: languages, frameworks, cloud, databases, monitoring, analytics, CRM, \
data platforms, AI/ML tools, payments.
"""

# ── Competitors ────────────────────────────────────────────────────────────

COMPETITORS_PROMPT = """\
Based on this intelligence for {company_name}:

PROFILE:
{profile}

PRODUCT LANGUAGE:
{product_language}

Identify 4-8 likely competitors (direct + indirect). Return JSON array:
[
  {{
    "name": "company name",
    "website": "url or null",
    "positioning": "how they position themselves",
    "differentiation": "how {company_name} differentiates vs them",
    "confidence": 0.0_to_1.0
  }}
]
"""

# ── Growth signals ─────────────────────────────────────────────────────────

GROWTH_SIGNALS_PROMPT = """\
Analyse content from {company_name} and extract growth signals.

CAREERS:
{careers}

NEWS/BLOG:
{news}

GENERAL:
{general}

Identify signals: hiring | funding | expansion | product_launch | press | partnership

Return JSON array:
[
  {{
    "type": "signal_type",
    "description": "specific factual description",
    "strength": 0.0_to_1.0,
    "source": "page type"
  }}
]
Only include signals with concrete evidence.
"""

# ── Buyer personas ─────────────────────────────────────────────────────────

PERSONAS_PROMPT = """\
Based on this intelligence for {company_name}:

{profile_json}

PAIN POINTS:
{pains}

TECH STACK:
{tech}

Generate 3-5 B2B buyer personas. Return JSON array:
[
  {{
    "title": "exact job title e.g. VP of Engineering",
    "department": "Engineering | Sales | Finance | Operations | Data | Product",
    "seniority": "IC | Manager | Director | VP | C-Suite",
    "pain_points": ["their specific pain points"],
    "priorities": ["their top 3-5 priorities"],
    "objections": ["likely objections to your product"],
    "channels": ["LinkedIn | Email | Conference | Partner | Webinar"]
  }}
]
Cover champion, economic buyer, and technical evaluator roles.
"""

# ── Opportunity scoring ────────────────────────────────────────────────────

SCORING_PROMPT = """\
Score the sales opportunity for {company_name}.

PROFILE:
{profile_json}

Score 6 dimensions (0-100 each), compute weighted overall:
- growth_signals (20%), ai_readiness (20%), operational_complexity (20%)
- gtm_maturity (15%), hiring_velocity (15%), funding_activity (10%)

Rubric: 80-100=exceptional trigger, 60-79=strong, 40-59=moderate, 20-39=weak, <20=minimal

Return JSON:
{{
  "overall": int,
  "growth_signals": int,
  "ai_readiness": int,
  "gtm_maturity": int,
  "operational_complexity": int,
  "hiring_velocity": int,
  "funding_activity": int,
  "explanation": "2-3 sentence explanation",
  "top_angles": ["3 specific actionable sales angles"],
  "risk_factors": ["2-3 factors that could slow a deal"]
}}
"""

# ── Sales opportunities ────────────────────────────────────────────────────

OPPORTUNITIES_PROMPT = """\
Based on the full intelligence profile for {company_name}:

{profile_json}

Generate 4-6 specific SALES OPPORTUNITIES. Return JSON array:
[
  {{
    "title": "specific opportunity name",
    "description": "detailed description",
    "angle": "exact conversation hook",
    "urgency": "low | medium | high",
    "evidence": ["signals that justify this"],
    "score": 0.0_to_1.0
  }}
]
Be specific. Reject generic angles like "they could benefit from AI."
"""

# ── Strategic summary ──────────────────────────────────────────────────────

SUMMARY_PROMPT = """\
Write a strategic intelligence brief for {company_name}. 

TONE: McKinsey consultant meets top Enterprise AE. Specific, incisive, no filler.

INTELLIGENCE:
{profile_json}

Write 400-600 words covering:
1. WHAT THEY DO — precise, not marketing
2. BUSINESS MODEL — how they make money
3. GROWTH TRAJECTORY — where they are and heading
4. CRITICAL PAIN POINTS — top 3 operational pains
5. SALES OPPORTUNITY — strongest angle to lead with
6. BUYER MAP — who to call, in what order
7. COMPETITIVE CONTEXT — pressures creating urgency
8. RECOMMENDED APPROACH — specific, sequenced outreach

Return plain text only (no JSON, no markdown headers).
"""

# ── Key insights ───────────────────────────────────────────────────────────

KEY_INSIGHTS_PROMPT = """\
Based on this intelligence for {company_name}:

{profile_json}

Generate 5-7 KEY INSIGHTS — non-obvious, actionable takeaways for a senior AE.
Each must be: specific, evidence-based, and imply what to do next.

Return JSON array of strings only.
"""

# ── Next actions ───────────────────────────────────────────────────────────

NEXT_ACTIONS_PROMPT = """\
Based on this intelligence for {company_name} (score: {score}/100):

{profile_json}

Generate 4-5 NEXT ACTIONS for the sales team, priority-ordered.
Each action: specific (who, what, channel), time-bound, intelligence-grounded.

Return JSON array of strings only.
"""
