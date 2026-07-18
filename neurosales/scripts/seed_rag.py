"""
scripts/seed_rag.py
────────────────────
Seeds the RAG service with high-performing outreach templates.

Usage:
    # After docker compose up, run:
    python scripts/seed_rag.py

    # Or to target a specific RAG URL:
    RAG_URL=http://localhost:8002 python scripts/seed_rag.py
"""

import os
import sys
import time
import httpx

RAG_URL = os.getenv("RAG_URL", "http://localhost:8002")

# ── Seed templates ─────────────────────────────────────────────────────────
# Real-world high-performing outreach copy covering all channels, tones,
# industries, and sequence positions the copywriter agent will query for.

TEMPLATES = [

    # ── COLD EMAIL — SaaS — Challenger tone ─────────────────────────────
    {
        "doc_type": "outreach_email",
        "channel": "email",
        "tone": "challenger",
        "industry": "saas",
        "outcome": "booked meeting",
        "content": """Subject: Your data pipeline is costing you 3x what it should

Hi {{first_name}},

I ran your domain through our stack analyser. You're running Segment → Redshift → dbt — a reasonable setup, but one that typically adds 4-6 hours of weekly engineering overhead once you hit 50+ event types.

Most SaaS teams at {{company}}'s stage solve this one of two ways:
1. Hire a second data engineer (expensive, slow)
2. Add a thin orchestration layer that routes events automatically (fast, cheap)

Would it be worth a 20-minute call to see whether option 2 fits your architecture?

{{signature}}""",
    },
    {
        "doc_type": "outreach_email",
        "channel": "email",
        "tone": "challenger",
        "industry": "saas",
        "outcome": "replied",
        "content": """Subject: The gap in your GTM stack

Hi {{first_name}},

Companies like {{company}} usually hit a wall at 200-500 customers — not because the product isn't good, but because the outbound motion breaks. Your SDRs are still running manual research that takes 45 minutes per account.

The teams closing that gap are running AI research that takes 90 seconds.

Happy to show you exactly what that looks like — 15 minutes?

{{signature}}""",
    },

    # ── COLD EMAIL — FinTech — Consultative tone ─────────────────────────
    {
        "doc_type": "outreach_email",
        "channel": "email",
        "tone": "consultative",
        "industry": "fintech",
        "outcome": "booked meeting",
        "content": """Subject: Quick thought on your compliance overhead

Hi {{first_name}},

I noticed {{company}} recently expanded into {{market}} — congratulations on the growth.

Regulated expansion at that pace usually surfaces two bottlenecks: (1) manual KYC reconciliation across jurisdictions, and (2) audit trail fragmentation. Both are solvable with orchestration changes rather than headcount.

We've helped three FinTech firms in a similar position cut compliance engineering time by 40% in under 90 days. Would a brief conversation be worthwhile to see if the same approach fits?

Best,
{{signature}}""",
    },
    {
        "doc_type": "outreach_email",
        "channel": "email",
        "tone": "consultative",
        "industry": "fintech",
        "outcome": "replied",
        "content": """Subject: Thoughts on {{company}}'s data infrastructure

Hi {{first_name}},

Your Series B announcement mentioned scaling to 10M transactions/month by end of year. That's ambitious — and the right engineering choices in the next 90 days will determine whether you hit it cleanly or with painful re-architecture later.

I work with a handful of FinTechs at exactly this inflection point. Happy to share what the teams that scaled smoothly did differently — no pitch, just a candid 20-minute conversation.

Worth a chat?

{{signature}}""",
    },

    # ── COLD EMAIL — Healthcare / HealthTech — Value-led tone ────────────
    {
        "doc_type": "outreach_email",
        "channel": "email",
        "tone": "value_led",
        "industry": "healthcare",
        "outcome": "booked meeting",
        "content": """Subject: Reducing clinician time on documentation

Hi {{first_name}},

Documentation accounts for 30-40% of clinician time at most health systems — time that could go directly to patients.

{{company}}'s recent hiring for NLP engineers signals you're working on this problem. We've deployed documentation automation for three similar health networks and cut average charting time from 18 minutes to 6.

Would it make sense to compare notes on what's worked?

{{signature}}""",
    },

    # ── COLD EMAIL — E-Commerce — Urgency tone ───────────────────────────
    {
        "doc_type": "outreach_email",
        "channel": "email",
        "tone": "urgency",
        "industry": "ecommerce",
        "outcome": "replied",
        "content": """Subject: Q4 is 10 weeks away

Hi {{first_name}},

Most e-commerce teams don't solve their inventory prediction problem until after Q4 bruises them. By then, it's too late to change vendors.

{{company}}'s SKU count has grown ~3x in 18 months (per your category pages). At that velocity, manual demand forecasting typically costs 8-12% in overstock + 5-7% in stockouts.

I can walk you through a 2-week implementation that's caught on with teams your size. Worth a 20-minute look before the holiday crunch?

{{signature}}""",
    },

    # ── FOLLOW-UP EMAIL — Generic ─────────────────────────────────────────
    {
        "doc_type": "outreach_email",
        "channel": "email",
        "tone": "consultative",
        "industry": "saas",
        "outcome": "booked meeting",
        "content": """Subject: Re: Quick thought for {{company}}

Hi {{first_name}},

Following up on my note from last week. I know your inbox is full — I'll be brief.

One thing I didn't mention: {{company}}'s job postings show you're hiring for {{role}}. That's usually the inflection point where teams start feeling the pain I mentioned. Happy to share how two companies solved it at exactly that stage.

15 minutes this week?

{{signature}}""",
    },
    {
        "doc_type": "outreach_email",
        "channel": "email",
        "tone": "challenger",
        "industry": "saas",
        "outcome": "replied",
        "content": """Subject: Last note — thought this was worth sharing

Hi {{first_name}},

I'll stop reaching out after this — I know timing matters.

But I wanted to share one number first: the average {{company}}'s-size SaaS team loses $280K/year in engineering hours to the problem I mentioned. That's based on 47 teams we've audited this year.

If Q4 ever gets quieter and you want to validate (or disprove) that number for your team, I'm here.

{{signature}}""",
    },

    # ── LINKEDIN MESSAGE — SaaS — Consultative ──────────────────────────
    {
        "doc_type": "outreach_linkedin",
        "channel": "linkedin",
        "tone": "consultative",
        "industry": "saas",
        "outcome": "replied",
        "content": """Hi {{first_name}}, I came across {{company}} while researching growth-stage SaaS teams investing in data infrastructure. Your approach to {{product_area}} is interesting — we've been working on similar problems with a few companies at your stage. Would love to swap notes if you have 15 minutes.""",
    },
    {
        "doc_type": "outreach_linkedin",
        "channel": "linkedin",
        "tone": "challenger",
        "industry": "saas",
        "outcome": "booked meeting",
        "content": """Hi {{first_name}} — quick question: does {{company}} have a single source of truth for prospect data, or are your AEs still stitching together LinkedIn, Clearbit, and CRM notes manually? We solved that exact problem for three companies your size this quarter. Happy to share what worked.""",
    },
    {
        "doc_type": "outreach_linkedin",
        "channel": "linkedin",
        "tone": "value_led",
        "industry": "fintech",
        "outcome": "replied",
        "content": """Hi {{first_name}}, I noticed {{company}} is expanding its API partner ecosystem — impressive growth. We've helped a couple of FinTechs at your stage build the compliance automation layer that expansion requires without growing the compliance team proportionally. Worth a quick chat?""",
    },

    # ── CASE STUDY — SaaS (for RAG context) ─────────────────────────────
    {
        "doc_type": "case_study",
        "channel": "email",
        "tone": "consultative",
        "industry": "saas",
        "outcome": "closed",
        "content": """Customer: Series B SaaS company, 150 employees, $12M ARR, 3-person data team.
Challenge: Engineering spent 30+ hours/week on manual data pipeline maintenance. GTM team lacked real-time account intelligence — AEs were going into calls blind.
Solution: Deployed AI research pipeline across 500 ICP accounts. Automated prospect enrichment reduced research time from 45 min to 90 seconds per account.
Result: 34% increase in qualified meetings booked in 60 days. Engineering saved 25 hours/week. Sales cycle shortened by 18 days on average.
Winning angle: Framed as engineering leverage, not a sales tool. Spoke to the CTO first, not the VP Sales.""",
    },
    {
        "doc_type": "case_study",
        "channel": "email",
        "tone": "challenger",
        "industry": "fintech",
        "outcome": "closed",
        "content": """Customer: Series C FinTech, 400 employees, expanding to 3 new markets.
Challenge: Compliance team overwhelmed with jurisdiction-specific KYC rules. Manual review taking 4 business days per application.
Solution: Automated intent signal monitoring + compliance workflow orchestration across jurisdictions.
Result: KYC turnaround reduced from 4 days to 6 hours. Compliance headcount held flat through 3x transaction volume growth.
Winning angle: ROI framed as avoiding 2 compliance hires ($280K/year) while handling 3x volume.""",
    },

    # ── PAIN SIGNALS (for rag retrieval context) ─────────────────────────
    {
        "doc_type": "pain_signal",
        "channel": "email",
        "tone": "consultative",
        "industry": "saas",
        "outcome": "identified",
        "content": """Pain: Engineering bottleneck on data pipelines. Indicators: 3+ data engineering job postings, Segment+Redshift stack, growing event volume. Business impact: Slows product analytics, delays GTM decisions, high opportunity cost per engineer hour.""",
    },
    {
        "doc_type": "pain_signal",
        "channel": "email",
        "tone": "consultative",
        "industry": "saas",
        "outcome": "identified",
        "content": """Pain: Slow manual prospect research killing SDR productivity. Indicators: SDR/AE hiring surge, Salesforce+HubSpot in stack, Series B+ funding. Business impact: AEs spending 40% of time on research vs selling. 45-min research per account at scale is unsustainable.""",
    },
    {
        "doc_type": "pain_signal",
        "channel": "linkedin",
        "tone": "challenger",
        "industry": "fintech",
        "outcome": "identified",
        "content": """Pain: Compliance overhead scaling linearly with revenue. Indicators: Hiring compliance analysts, multi-jurisdiction expansion, regulatory mentions in press. Business impact: Compliance cost growing faster than revenue. Manual reconciliation creates audit risk.""",
    },
]


def wait_for_rag(max_wait: int = 60) -> bool:
    """Wait for RAG service to be ready."""
    print(f"Waiting for RAG service at {RAG_URL}...")
    for i in range(max_wait):
        try:
            r = httpx.get(f"{RAG_URL}/health", timeout=3)
            if r.status_code == 200:
                print(f"  ✓ RAG service ready")
                return True
        except Exception:
            pass
        time.sleep(1)
        if i % 5 == 4:
            print(f"  Still waiting... ({i+1}s)")
    return False


def seed(templates: list) -> dict:
    stats = {"ok": 0, "fail": 0, "errors": []}
    with httpx.Client(timeout=30.0) as client:
        for i, tpl in enumerate(templates):
            try:
                r = client.post(f"{RAG_URL}/rag/ingest", json=tpl)
                if r.status_code in (200, 201):
                    stats["ok"] += 1
                    doc_id = r.json().get("doc_id", "?")
                    print(f"  [{i+1:02d}/{len(templates)}] ✓  {tpl['doc_type']:25s}  {tpl['channel']:10s}  {tpl['industry']:12s}  id={doc_id[:12]}")
                else:
                    stats["fail"] += 1
                    stats["errors"].append(f"{tpl['doc_type']}: HTTP {r.status_code} — {r.text[:80]}")
                    print(f"  [{i+1:02d}/{len(templates)}] ✗  {tpl['doc_type']} → HTTP {r.status_code}")
            except Exception as e:
                stats["fail"] += 1
                stats["errors"].append(str(e))
                print(f"  [{i+1:02d}/{len(templates)}] ✗  {tpl['doc_type']} → {e}")
    return stats


def main():
    print("\n" + "─" * 60)
    print("  NeuroSales — RAG Seed Script")
    print(f"  Target: {RAG_URL}")
    print("─" * 60 + "\n")

    if not wait_for_rag():
        print("\n✗  RAG service not reachable. Make sure Docker is running:")
        print("   docker compose up -d rag")
        sys.exit(1)

    print(f"\nIngesting {len(TEMPLATES)} templates...\n")
    stats = seed(TEMPLATES)

    print("\n" + "─" * 60)
    print(f"  Done.  ✓ {stats['ok']} ingested   ✗ {stats['fail']} failed")
    if stats["errors"]:
        print("\n  Errors:")
        for e in stats["errors"]:
            print(f"    • {e}")
    print("─" * 60)

    if stats["ok"] == 0:
        print("\n⚠  No templates were ingested.")
        print("   If OPENROUTER_API_KEY is not set, the RAG service runs in stub mode.")
        print("   Templates are stored in-memory and will still work for demo.")
    else:
        print(f"\n✓  RAG is seeded. The copywriter agent will now retrieve examples.")
        print(f"   Query the store: POST {RAG_URL}/rag/query")


if __name__ == "__main__":
    main()
