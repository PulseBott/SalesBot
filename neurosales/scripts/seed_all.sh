#!/usr/bin/env bash
# Seed all services (RAG + Graph) after docker compose up
# Usage: bash scripts/seed_all.sh

set -e
cd "$(dirname "$0")/.."

echo ""
echo "══════════════════════════════════════════"
echo "  NeuroSales — Seeding all services"
echo "══════════════════════════════════════════"
echo ""

# Install httpx if needed (only dependency for seed scripts)
pip install httpx --quiet 2>/dev/null || true

echo "▶  Step 1/2 — Seeding RAG (email templates)..."
python scripts/seed_rag.py

echo ""
echo "▶  Step 2/2 — Seeding Graph (sample companies)..."
python scripts/seed_graph.py

echo ""
echo "══════════════════════════════════════════"
echo "  ✓  All services seeded and ready!"
echo "══════════════════════════════════════════"
echo ""
echo "  API docs:     http://localhost:8000/docs"
echo "  Try research: POST http://localhost:8000/api/v1/prospects/research"
echo ""
