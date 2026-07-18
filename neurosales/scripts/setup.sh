#!/usr/bin/env bash
# NeuroSales AI Platform — One-command dev setup
# Usage: bash scripts/setup.sh

set -e

YELLOW='\033[1;33m'
GREEN='\033[0;32m'
RED='\033[0;31m'
NC='\033[0m'

echo -e "${GREEN}"
echo "  _   _                      ____        _           "
echo " | \ | | ___ _   _ _ __ ___/ ___|  __ _| | ___  ___ "
echo " |  \| |/ _ \ | | | '__/ _ \___ \ / _\` | |/ _ \/ __|"
echo " | |\  |  __/ |_| | | | (_) |__) | (_| | |  __/\__ \\"
echo " |_| \_|\___|\__,_|_|  \___/____/ \__,_|_|\___||___/"
echo -e "${NC}"
echo "  AI-Powered Autonomous B2B Sales Intelligence Platform"
echo "  ──────────────────────────────────────────────────────"
echo ""

# Check for .env
if [ ! -f ".env" ]; then
    echo -e "${YELLOW}⚠  .env not found. Copying from .env.example...${NC}"
    cp .env.example .env
    echo -e "${RED}   ➜  Please edit .env and add your OPENROUTER_API_KEY and TAVILY_API_KEY${NC}"
    echo -e "${RED}   ➜  Then run this script again.${NC}"
    exit 1
fi

# Validate required keys
source .env 2>/dev/null || true
if [ -z "$OPENROUTER_API_KEY" ] || [[ "$OPENROUTER_API_KEY" == *"paste"* ]]; then
    echo -e "${RED}✗  OPENROUTER_API_KEY is not set in .env${NC}"
    echo "   Get one at: https://openrouter.ai/keys"
    exit 1
fi
if [ -z "$TAVILY_API_KEY" ] || [[ "$TAVILY_API_KEY" == *"paste"* ]]; then
    echo -e "${RED}✗  TAVILY_API_KEY is not set in .env${NC}"
    echo "   Get one at: https://app.tavily.com"
    exit 1
fi

echo -e "${GREEN}✓  .env looks good${NC}"

# Check Docker
if ! command -v docker &> /dev/null; then
    echo -e "${RED}✗  Docker not found. Install Docker Desktop: https://www.docker.com/products/docker-desktop${NC}"
    exit 1
fi
if ! command -v docker compose &> /dev/null; then
    echo -e "${RED}✗  Docker Compose not found. Update Docker Desktop to latest version.${NC}"
    exit 1
fi

echo -e "${GREEN}✓  Docker found${NC}"

# Build and start
echo ""
echo "Building and starting all services..."
echo "(First build may take 3-5 minutes to pull images and install dependencies)"
echo ""

docker compose up --build -d

echo ""
echo "Waiting for services to be healthy..."
sleep 8

# Health check
echo ""
echo "── Service Status ──────────────────────────────────────────"
services=(
    "API Gateway        http://localhost:8000/health"
    "Orchestrator       http://localhost:8001/health"
    "RAG Service        http://localhost:8002/health"
    "Graph Service      http://localhost:8003/health"
    "Outreach Service   http://localhost:8004/health"
    "Prospect API       http://localhost:8006/health"
)

all_ok=true
for svc in "${services[@]}"; do
    name=$(echo "$svc" | awk '{print $1, $2}')
    url=$(echo "$svc" | awk '{print $3}')
    if curl -sf "$url" > /dev/null 2>&1; then
        echo -e "  ${GREEN}✓${NC}  $name"
    else
        echo -e "  ${YELLOW}~${NC}  $name  (still starting)"
        all_ok=false
    fi
done

echo ""
echo "── Access Points ───────────────────────────────────────────"
echo "  API Gateway:      http://localhost:8000"
echo "  API Docs:         http://localhost:8000/docs"
echo "  Prospect API:     http://localhost:8006/docs"
echo "  RAG Service:      http://localhost:8002/docs"
echo "  Graph Service:    http://localhost:8003/docs"
echo "  Outreach:         http://localhost:8004/docs"
echo "  Neo4j Browser:    http://localhost:7474"
echo ""
echo "── Default Login ───────────────────────────────────────────"
echo "  POST http://localhost:8000/auth/token"
echo "  username: admin"
echo "  password: neurosales2025"
echo ""

if $all_ok; then
    echo -e "${GREEN}✓  All services up and running!${NC}"
    echo ""
    echo "Running seed scripts..."
    bash scripts/seed_all.sh
else
    echo -e "${YELLOW}⚡ Some services are still starting.${NC}"
    echo ""
    echo "Once all services are up, run:"
    echo "   bash scripts/seed_all.sh"
fi

echo ""
echo "── Quick Test ──────────────────────────────────────────────"
echo "  # Get an auth token"
echo "  curl -X POST http://localhost:8000/auth/token \\"
echo "    -d 'username=admin&password=neurosales2025'"
echo ""
echo "  # Run prospect research (replace TOKEN and DOMAIN)"
echo "  curl -X POST http://localhost:8000/api/v1/prospects/research \\"
echo "    -H 'Authorization: Bearer TOKEN' \\"
echo "    -H 'Content-Type: application/json' \\"
echo "    -d '{\"company_name\": \"Stripe\", \"website\": \"https://stripe.com\"}'"
echo ""
echo "  # Or use Swagger UI at http://localhost:8000/docs"
echo "────────────────────────────────────────────────────────────"
