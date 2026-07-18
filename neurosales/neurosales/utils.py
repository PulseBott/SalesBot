"""
neurosales/utils.py
────────────────────
Shared utilities: domain normalization, evidence builders,
confidence helpers, display functions.
"""

import hashlib
import re
from datetime import datetime, timezone

import tldextract

from neurosales.schemas.models import ConfidenceScores, Evidence, ProspectIntelligence


# ── Domain helpers ───────────────────────────────────────────────────

def normalize_domain(raw: str) -> str:
    raw = raw.strip().lower()
    raw = re.sub(r"^https?://", "", raw)
    raw = re.sub(r"^www\.", "", raw)
    raw = raw.split("/")[0].split(":")[0].split("?")[0]
    ext = tldextract.extract(raw)
    return f"{ext.domain}.{ext.suffix}" if ext.domain and ext.suffix else raw


def get_company_name(domain: str) -> str:
    return tldextract.extract(domain).domain.replace("-", " ").replace("_", " ").title()


def url_hash(url: str) -> str:
    return hashlib.md5(url.encode()).hexdigest()[:8]


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def truncate(text: str, max_chars: int = 300) -> str:
    if not text:
        return ""
    return text[:max_chars].strip() + ("…" if len(text) > max_chars else "")


# ── Evidence builder ─────────────────────────────────────────────────

def make_evidence(
    url: str = "",
    source_type: str = "web_search",
    excerpt: str = "",
    weight: float = 1.0,
) -> Evidence:
    return Evidence(
        source_url=url,
        source_type=source_type,
        excerpt=truncate(excerpt, 200),
        retrieval_ts=now_iso(),
        weight=weight,
    )


# ── Confidence helpers ───────────────────────────────────────────────

def confidence_band(score: float) -> str:
    if score >= 0.75:
        return "HIGH"
    if score >= 0.50:
        return "MEDIUM"
    if score >= 0.25:
        return "LOW"
    return "WEAK"


def confidence_bar(score: float, width: int = 20) -> str:
    filled = int(score * width)
    bar    = "█" * filled + "░" * (width - filled)
    icon   = "🟢" if score >= 0.75 else "🟡" if score >= 0.50 else "🔴"
    return f"{icon} [{bar}] {score:.0%}"


# ── Display / dashboard ──────────────────────────────────────────────

def print_confidence_report(scores: ConfidenceScores) -> None:
    print("\n" + "━" * 60)
    print("  📊 CONFIDENCE REPORT")
    print("━" * 60)
    fields = [
        ("Company Profile",  scores.company_profile),
        ("Tech Stack",       scores.tech_stack),
        ("Pain Points",      scores.pain_points),
        ("Decision Makers",  scores.decision_makers),
        ("Growth Signals",   scores.growth_signals),
        ("Budget Signals",   scores.budget_signals),
        ("Sales Opps",       scores.sales_opportunities),
        ("OVERALL",          scores.overall),
    ]
    for label, score in fields:
        if label == "OVERALL":
            print("─" * 60)
        print(f"  {label:<18} {confidence_bar(score)}")
    print("━" * 60)
    print(f"  Sources examined: {scores.source_count} | Evidence: {scores.evidence_count}")
    print(f"  Research iterations: {scores.iteration_reached}")
    print("━" * 60)


def print_full_report(p: ProspectIntelligence) -> None:
    co  = p.company
    sep = lambda title: print(f"\n{'═'*65}\n  {title}\n{'═'*65}")

    sep("🏢 COMPANY PROFILE")
    for label, val in [
        ("Name",       co.name),
        ("Domain",     co.domain),
        ("Industry",   co.industry),
        ("Sub-ind",    co.sub_industry),
        ("Model",      co.business_model),
        ("Stage",      co.growth_stage),
        ("Employees",  co.employee_count_estimate),
        ("HQ",         co.headquarters),
        ("Founded",    str(co.founded_year) if co.founded_year else ""),
        ("Funding",    co.funding_total),
        ("Customers",  co.target_customers),
    ]:
        if val:
            print(f"  {label:<14}: {val}")
    if co.description:
        print(f"\n  {co.description}")
    if co.primary_competitors:
        print(f"\n  Competitors: {', '.join(co.primary_competitors[:5])}")

    sep("🔬 TECH STACK")
    for t in sorted(p.tech_stack, key=lambda x: -x.confidence)[:15]:
        gap = f" | Gap: {t.gap_opportunity[:60]}" if t.gap_opportunity else ""
        print(f"  {t.technology:<22} {t.category:<18} {confidence_bar(t.confidence, 10)}{gap}")

    sep("🎯 PAIN POINTS")
    urg_order = {"Critical": 0, "High": 1, "Medium": 2, "Low": 3}
    icons     = {"Critical": "🔴", "High": "🟠", "Medium": "🟡", "Low": "🟢"}
    for i, pp in enumerate(sorted(p.pain_points, key=lambda x: urg_order.get(x.urgency, 4)), 1):
        icon = icons.get(pp.urgency, "⚪")
        print(f"  {i}. {icon} [{pp.urgency}] [{pp.category}] {pp.description}")
        if pp.business_impact:
            print(f"     💰 Impact: {pp.business_impact[:100]}")
        print(f"     🔎 Via: {pp.inference_method} | {confidence_bar(pp.confidence, 8)}")

    sep("👥 DECISION MAKERS")
    for dm in p.decision_makers:
        name = f" ({dm.likely_name})" if dm.likely_name else " (inferred)"
        li   = f" | {dm.linkedin_url}" if dm.linkedin_url else ""
        em   = f" | email: {dm.email_pattern}" if dm.email_pattern else ""
        print(f"  • {dm.title}{name} [{dm.department}]")
        print(f"    Influence: {dm.buying_influence} | Source: {dm.discovery_source}{li}{em}")
        print(f"    Hook: {dm.outreach_angle[:100]}\n")

    sep("📈 GROWTH SIGNALS")
    for g in p.growth_signals:
        print(f"  🚀 [{g.signal_type}] {g.description}")
        print(f"     Velocity: {g.velocity} | Sales: {g.sales_implication[:100]}")

    sep("💡 SALES OPPORTUNITIES")
    for i, opp in enumerate(
        sorted(p.sales_opportunities, key=lambda x: urg_order.get(x.priority, 4)), 1
    ):
        icon = icons.get(opp.priority, "⚪")
        print(f"  {i}. {icon} [{opp.priority}] {opp.opportunity} [{opp.category}]")
        print(f"     Hook:     {opp.personalized_hook[:120]}")
        print(f"     Approach: {opp.recommended_approach[:120]}")
        print(
            f"     Buyer: {opp.buyer_persona} | Urgency: {opp.urgency_score:.0%} "
            f"| Intent: {opp.buyer_intent_score:.0%}"
        )
        print()

    if p.missing_data_gaps:
        sep("⚠️  MISSING DATA GAPS")
        for g in p.missing_data_gaps[:5]:
            print(f"  [{g.importance.upper()}] {g.field}: {g.suggested_action}")

    print_confidence_report(p.confidence_scores)

    sep("🔄 AGENT REASONING TRACE")
    for line in p.agent_reasoning_trace:
        print(f"  {line}")

    print(f"\n  ⏱️  Duration:   {p.research_duration_sec}s")
    print(f"  🌐 Sources:    {p.total_sources_examined}")
    print(f"  🔁 Iterations: {p.total_iterations}")
    print(f"  ✅ Verified:   {p.verification_status}")


def print_outreach_report(prospect: ProspectIntelligence) -> None:
    strategy = getattr(prospect, "_strategy", {})
    drafts   = getattr(prospect, "_outreach_drafts", {})

    if not strategy:
        print("⚠️  No strategy output found.")
        return
    if not drafts:
        print("⚠️  No outreach drafts found.")
        return

    channel = strategy.get("channel", "email")
    dm      = strategy.get("recommended_decision_maker", {})
    timing  = strategy.get("timing", {})
    meta    = drafts.get("_meta", {})

    print("\n" + "═" * 65)
    print("  ✉️  NEUROSALES OUTREACH REPORT")
    print("═" * 65)
    print(f"\n🎯 STRATEGY")
    print(f"   Company  : {prospect.company.name} ({prospect.target_domain})")
    print(f"   Channel  : {channel}")
    print(f"   Tone     : {strategy.get('tone')} — {strategy.get('tone_rationale','')[:80]}")
    print(f"   Timing   : {timing.get('recommended_day')} {timing.get('recommended_time')}")
    print(f"   Urgency  : {timing.get('urgency_window')}")
    print(f"   Target   : {dm.get('title')} ({dm.get('buying_influence')})")
    print(f"   Top pain : {strategy.get('top_pain_to_address','')[:80]}")
    print(f"   Rationale: {strategy.get('rationale','')[:120]}")

    print(f"\n📝 COPY QUALITY")
    print(f"   Critic score: {meta.get('critic_score', '?')}/10  Iterations: {meta.get('iterations', 1)}")
    for k, v in meta.get("critic_scores", {}).items():
        bar = "█" * int(v) + "░" * (10 - int(v))
        print(f"   {k:<20}: {bar} {v}/10")

    def _email(e: dict):
        print(f"\n── EMAIL {'─'*50}")
        print(f"   Subject : {e.get('subject_line','')}")
        print(f"\n   {e.get('body','')}")

    def _linkedin(li: dict):
        print(f"\n── LINKEDIN {'─'*48}")
        print(f"   Connection note:\n   {li.get('connection_request_note','')}")
        print(f"\n   Follow-up DM:\n   {li.get('follow_up_dm','')}")

    def _cold_call(cc: dict):
        print(f"\n── COLD CALL {'─'*47}")
        print(f"   Opener    : {cc.get('opener','')}")
        print(f"   Hook      : {cc.get('hook','')}")
        print(f"   Pivot Q   : {cc.get('pivot_question','')}")
        print(f"   Voicemail : {cc.get('voicemail','')}")

    if channel == "multi-touch":
        _email(drafts.get("email", {}))
        _linkedin(drafts.get("linkedin", {}))
        _cold_call(drafts.get("cold_call", {}))
        print(f"\n── SEQUENCE {'─'*48}")
        print(f"   First touch : {drafts.get('recommended_first_touch','?')}")
        print(f"   Cadence     : {drafts.get('sequence_suggestion','?')}")
    elif channel == "email":
        _email(drafts)
    elif channel == "linkedin":
        _linkedin(drafts)
    elif channel == "cold_call":
        _cold_call(drafts)

    print("\n" + "═" * 65)
