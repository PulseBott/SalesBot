"""
main.py
────────
NeuroSales PRO v4 — Entry point.

Usage:
    python main.py                         # runs default target
    python main.py --domain stripe.com     # custom target
    python main.py --domain stripe.com --iterations 2 --threshold 0.65
"""

import argparse
import asyncio
import json
from datetime import datetime

from neurosales.agents.orchestration import run_full_pipeline_with_orchestration
from neurosales.agents.research import run_research_agent
from neurosales.schemas.models import ResearchInput
from neurosales.utils import print_full_report, print_outreach_report


def parse_args():
    parser = argparse.ArgumentParser(description="NeuroSales PRO v4 — B2B Sales Intelligence")
    parser.add_argument("--domain",     default="stripe.com",  help="Target company domain")
    parser.add_argument("--iterations", default=3,  type=int,  help="Max research iterations (1-4)")
    parser.add_argument("--threshold",  default=0.72, type=float, help="Confidence threshold (0-1)")
    parser.add_argument("--mode",       default="full",
                        choices=["research", "full"],
                        help="research = research only | full = research + strategy + copy + orchestration")
    parser.add_argument("--export",     action="store_true",   help="Export result to JSON file")
    return parser.parse_args()


async def main():
    args = parse_args()

    config = ResearchInput(
        target_domain=args.domain,
        max_iterations=args.iterations,
        confidence_threshold=args.threshold,
    )

    if args.mode == "full":
        result = await run_full_pipeline_with_orchestration(config)
        prospect = result["prospect_intelligence"]
    else:
        prospect = await run_research_agent(config)

    # Print reports
    print_outreach_report(prospect)
    print_full_report(prospect)

    # Export to JSON if requested
    if args.export:
        slug  = prospect.target_domain.replace(".", "_")
        ts    = datetime.now().strftime("%Y%m%d_%H%M%S")
        fname = f"neurosales_{slug}_{ts}.json"
        data  = prospect.model_dump()
        with open(fname, "w") as f:
            json.dump(data, f, indent=2, default=str)
        print(f"\n💾 Exported to: {fname}")
        print(f"   • {len(prospect.pain_points)} pain points")
        print(f"   • {len(prospect.decision_makers)} decision makers")
        print(f"   • {len(prospect.sales_opportunities)} sales opportunities")
        print(f"   • {prospect.total_sources_examined} sources examined")


if __name__ == "__main__":
    asyncio.run(main())
