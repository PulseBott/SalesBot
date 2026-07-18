"""
scripts/seed_graph.py
──────────────────────
Seeds the Graph service with sample company/intent data for demo purposes.

Usage:
    python scripts/seed_graph.py
    GRAPH_URL=http://localhost:8003 python scripts/seed_graph.py
"""

import os
import sys
import time
import httpx

GRAPH_URL = os.getenv("GRAPH_URL", "http://localhost:8003")


SAMPLE_COMPANIES = [
    {
        "domain": "stripe.com",
        "name": "Stripe",
        "industry": "FinTech / Payments",
        "growth_stage": "Public",
        "employee_count": "5000+",
        "funding_total": "$2.3B",
        "description": "Global payment infrastructure for the internet. Handles billions in transactions annually.",
        "icp_score": 0.91,
        "pain_urgency": 0.72,
        "intent_score": 0.85,
    },
    {
        "domain": "notion.so",
        "name": "Notion",
        "industry": "Productivity SaaS",
        "growth_stage": "Series C+",
        "employee_count": "500-1000",
        "funding_total": "$343M",
        "description": "All-in-one workspace combining notes, docs, and project management.",
        "icp_score": 0.87,
        "pain_urgency": 0.65,
        "intent_score": 0.78,
    },
    {
        "domain": "linear.app",
        "name": "Linear",
        "industry": "Developer Tools SaaS",
        "growth_stage": "Series B",
        "employee_count": "51-200",
        "funding_total": "$52M",
        "description": "Issue tracking and project management tool built for high-performance software teams.",
        "icp_score": 0.89,
        "pain_urgency": 0.70,
        "intent_score": 0.82,
    },
    {
        "domain": "vercel.com",
        "name": "Vercel",
        "industry": "Developer Infrastructure",
        "growth_stage": "Series C+",
        "employee_count": "201-500",
        "funding_total": "$313M",
        "description": "Frontend cloud platform for deploying web applications at the edge.",
        "icp_score": 0.88,
        "pain_urgency": 0.60,
        "intent_score": 0.75,
    },
]

SAMPLE_PERSONS = [
    {
        "person_id": "stripe.com:vp_engineering",
        "company_domain": "stripe.com",
        "title": "VP of Engineering",
        "department": "Engineering",
        "buying_influence": "Technical Buyer",
        "outreach_angle": "Scaling distributed systems reliability",
        "email_pattern": "{first}@stripe.com",
        "confidence": 0.82,
    },
    {
        "person_id": "notion.so:head_of_product",
        "company_domain": "notion.so",
        "title": "Head of Product",
        "department": "Product",
        "buying_influence": "Champion",
        "outreach_angle": "Enterprise feature adoption and onboarding",
        "email_pattern": "{first}@makenotion.com",
        "confidence": 0.75,
    },
    {
        "person_id": "linear.app:cto",
        "company_domain": "linear.app",
        "title": "CTO",
        "department": "Engineering",
        "buying_influence": "Economic Buyer",
        "outreach_angle": "Engineering team velocity and tooling",
        "email_pattern": "{first}@linear.app",
        "confidence": 0.88,
    },
]

SAMPLE_INTENTS = [
    {
        "intent_id": "stripe.com:pain:compliance_overhead",
        "company_domain": "stripe.com",
        "signal_type": "pain",
        "description": "Compliance engineering overhead scaling with new market entries and regulatory requirements",
        "urgency": "High",
        "urgency_score": 0.75,
        "buyer_intent_score": 0.85,
        "business_impact": "Compliance cost growing faster than revenue; manual reconciliation creates audit risk",
    },
    {
        "intent_id": "notion.so:growth:enterprise_expansion",
        "company_domain": "notion.so",
        "signal_type": "expansion",
        "description": "Aggressively expanding enterprise sales motion with dedicated enterprise CS team",
        "urgency": "High",
        "urgency_score": 0.80,
        "buyer_intent_score": 0.78,
        "business_impact": "Enterprise segment growth requires new tooling for account intelligence and onboarding",
    },
    {
        "intent_id": "linear.app:pain:developer_tooling",
        "company_domain": "linear.app",
        "signal_type": "pain",
        "description": "Internal developer experience tooling not scaling with headcount growth",
        "urgency": "Medium",
        "urgency_score": 0.55,
        "buyer_intent_score": 0.72,
        "business_impact": "Engineering velocity slowing as codebase complexity increases",
    },
    {
        "intent_id": "vercel.com:growth:hiring",
        "company_domain": "vercel.com",
        "signal_type": "hiring",
        "description": "Active hiring for senior engineers in platform, observability, and developer experience",
        "urgency": "Medium",
        "urgency_score": 0.60,
        "buyer_intent_score": 0.75,
        "business_impact": "Scaling platform to handle 10x traffic growth from new enterprise customers",
    },
]


def wait_for_graph(max_wait: int = 60) -> bool:
    print(f"Waiting for Graph service at {GRAPH_URL}...")
    for i in range(max_wait):
        try:
            r = httpx.get(f"{GRAPH_URL}/health", timeout=3)
            if r.status_code == 200:
                print(f"  ✓ Graph service ready")
                return True
        except Exception:
            pass
        time.sleep(1)
        if i % 5 == 4:
            print(f"  Still waiting... ({i+1}s)")
    return False


def seed_companies(client):
    print("\n── Seeding companies...")
    for co in SAMPLE_COMPANIES:
        r = client.post(f"{GRAPH_URL}/graph/company", json=co)
        status = "✓" if r.status_code in (200, 201) else "✗"
        print(f"  {status}  {co['name']:20s}  icp={co['icp_score']:.2f}")


def seed_persons(client):
    print("\n── Seeding decision makers...")
    for p in SAMPLE_PERSONS:
        r = client.post(f"{GRAPH_URL}/graph/person", json=p)
        status = "✓" if r.status_code in (200, 201) else "✗"
        print(f"  {status}  {p['title']:30s}  @ {p['company_domain']}")


def seed_intents(client):
    print("\n── Seeding intent signals...")
    for intent in SAMPLE_INTENTS:
        r = client.post(f"{GRAPH_URL}/graph/intent", json=intent)
        status = "✓" if r.status_code in (200, 201) else "✗"
        print(f"  {status}  {intent['signal_type']:12s}  {intent['description'][:55]}...")


def main():
    print("\n" + "─" * 60)
    print("  NeuroSales — Graph Seed Script")
    print(f"  Target: {GRAPH_URL}")
    print("─" * 60)

    if not wait_for_graph():
        print("\n✗  Graph service not reachable. Make sure Docker is running:")
        print("   docker compose up -d graph")
        sys.exit(1)

    with httpx.Client(timeout=15.0) as client:
        seed_companies(client)
        seed_persons(client)
        seed_intents(client)

        # Verify
        r = client.get(f"{GRAPH_URL}/health")
        if r.status_code == 200:
            h = r.json()
            print(f"\n── Graph state after seed:")
            print(f"   Companies : {h.get('companies', '?')}")
            print(f"   Persons   : {h.get('persons', '?')}")
            print(f"   Intents   : {h.get('intents', '?')}")
            mode = "Neo4j" if h.get("neo4j") == "ok" else "in-memory stub"
            print(f"   Backend   : {mode}")

    print("\n✓  Graph seeded. Research results will now auto-populate it.")
    print(f"   Browse top intent companies: GET {GRAPH_URL}/graph/companies/top")
    print("─" * 60 + "\n")


if __name__ == "__main__":
    main()
