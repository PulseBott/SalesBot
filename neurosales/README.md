# NeuroSales AI Platform

**AI-Powered Autonomous B2B Sales Intelligence Platform**

Combines deep prospect research, multi-agent pipeline orchestration, email copywriting, and outreach automation into a single platform.

---

## Architecture

```
┌─────────────────────────────────────────────────────────────────┐
│  API Gateway :8000  (JWT auth, rate limiting, routing, WS)      │
└────────┬────────────────────────────────────────────────────────┘
         │ proxies to
    ┌────┼──────────────────────────────────────────────┐
    │    │                                              │
    ▼    ▼                ▼            ▼       ▼        ▼
:8001       :8006      :8002       :8003    :8004    
Orchestrator  Prospect   RAG        Graph   Outreach  
(Celery+Redis) API       (Pinecone) (Neo4j) (Email)   
    │
    ▼
Celery Worker (background agent jobs)
    │
    ├── Research Agent     (Tavily + scraping)
    ├── Strategy Agent     (Neo4j graph queries)
    ├── Copywriter Agent   (RAG + LLM)
    └── Orchestration Agent (scheduling + CRM sync)
```

## Services

| Service | Port | Description |
|---------|------|-------------|
| API Gateway | 8000 | Entry point, JWT auth, WebSocket streaming |
| Agent Orchestrator | 8001 | LangGraph pipeline, Celery task queue |
| RAG Service | 8002 | Pinecone vector store for email templates |
| Graph Service | 8003 | Neo4j buyer intent knowledge graph |
| Outreach Service | 8004 | Email delivery (SendGrid/Resend) |
| Prospect API | 8006 | Standalone prospect intelligence pipeline |

---

## Quick Start

### Prerequisites

- Docker Desktop installed and running
- `OPENROUTER_API_KEY` from [openrouter.ai](https://openrouter.ai/keys)
- `TAVILY_API_KEY` from [app.tavily.com](https://app.tavily.com)

### 1. Configure

```bash
cp .env.example .env
# Edit .env and fill in your API keys
```

### 2. Start Everything

```bash
bash scripts/setup.sh
```

This builds all Docker images and starts all services. First run takes 3–5 min.

### 3. Access

| URL | Description |
|-----|-------------|
| http://localhost:8000/docs | Main API docs (Swagger UI) |
| http://localhost:8006/docs | Prospect Intelligence API docs |
| http://localhost:7474 | Neo4j browser |

---

## Running Locally (without Docker)

If you want to run just the core intelligence pipeline without Docker:

```bash
cd neurosales

# Install dependencies
pip install -r requirements.txt

# Set up environment
cp .env.example .env
# Edit .env with your keys

# Run the CLI pipeline
python main.py --domain stripe.com --mode full

# Or research only
python main.py --domain notion.so --mode research --export
```

### CLI Options

| Flag | Default | Description |
|------|---------|-------------|
| `--domain` | stripe.com | Target company domain |
| `--mode` | full | `research` or `full` (research + strategy + copy + orchestration) |
| `--iterations` | 3 | Max research iterations (1–4) |
| `--threshold` | 0.72 | Confidence threshold before stopping research |
| `--export` | false | Export result to JSON file |

---

## API Usage

### Authentication

```bash
# Get JWT token
curl -X POST http://localhost:8000/auth/token \
  -d 'username=admin&password=neurosales2025'

# Response: {"access_token": "eyJ...", "token_type": "bearer", "expires_in": 86400}
```

Default credentials: `admin` / `neurosales2025`  
*(Change these in `services/gateway/main.py` FAKE_USERS_DB before production)*

### Run Prospect Research

```bash
TOKEN="your-jwt-token"

# Synchronous (waits for full result, ~30–90s)
curl -X POST http://localhost:8000/api/v1/prospects/research \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"company_name": "Notion", "website": "https://www.notion.so"}'

# Async (returns immediately, poll for status)
curl -X POST http://localhost:8000/api/v1/prospects/research/async \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"company_name": "Linear", "website": "https://linear.app"}'

# Poll status
curl http://localhost:8000/api/v1/prospects/research/jobs/{job_id} \
  -H "Authorization: Bearer $TOKEN"
```

### Run Full Agent Pipeline (Research + Strategy + Copy + Outreach)

```bash
# Start pipeline
curl -X POST http://localhost:8000/api/v1/research \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"domain": "stripe.com", "mode": "full", "max_iterations": 3}'

# Response: {"job_id": "uuid"}

# Stream live progress via WebSocket
wscat -c ws://localhost:8000/ws/{job_id}

# Or poll status
curl http://localhost:8000/api/v1/research/{job_id} \
  -H "Authorization: Bearer $TOKEN"
```

### Send Email

```bash
curl -X POST http://localhost:8000/api/v1/outreach/send \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "to_email": "cto@example.com",
    "to_name": "John Smith",
    "subject": "Quick question about your data pipeline",
    "body_text": "Hi John, ...",
    "campaign_id": "my-campaign-1"
  }'
```

---

## API Keys You Need

| Key | Required | Where to get |
|-----|----------|-------------|
| `OPENROUTER_API_KEY` | **Yes** | [openrouter.ai/keys](https://openrouter.ai/keys) |
| `TAVILY_API_KEY` | **Yes** | [app.tavily.com](https://app.tavily.com) |
| `FIRECRAWL_API_KEY` | No (recommended) | [firecrawl.dev](https://www.firecrawl.dev/app/api-keys) |
| `PINECONE_API_KEY` | No (RAG falls back to in-memory) | [app.pinecone.io](https://app.pinecone.io) |
| `RESEND_API_KEY` or `SENDGRID_API_KEY` | No (email logs locally) | [resend.com](https://resend.com) |

---

## Useful Commands

```bash
# View all service logs
docker compose logs -f

# View specific service logs
docker compose logs -f gateway
docker compose logs -f celery_worker

# Stop everything
docker compose down

# Rebuild after code changes
docker compose up --build -d

# Shell into a container
docker compose exec gateway bash
```

---

## Project Structure

```
neurosales/
├── neurosales/              ← Core Python package
│   ├── core/
│   │   ├── config.py        ← Pydantic settings (env vars)
│   │   └── llm.py           ← OpenRouter LLM client
│   ├── agents/
│   │   ├── prospect_agent/  ← Standalone prospect pipeline (NEW)
│   │   │   ├── pipeline.py  ← Full async scrape+extract pipeline
│   │   │   ├── prompts.py   ← All LLM prompt templates
│   │   │   └── schemas.py   ← Pydantic schemas
│   │   ├── research.py      ← 7-agent research pipeline
│   │   ├── strategy.py      ← Sales strategy agent
│   │   ├── copywriter.py    ← Email copywriter agent
│   │   └── orchestration.py ← Outreach orchestration agent
│   ├── schemas/models.py    ← Shared Pydantic schemas
│   ├── tools/
│   │   ├── search.py        ← Tavily web search
│   │   └── scraper.py       ← Website scraper
│   ├── utils.py             ← Shared utilities
│   └── main.py              ← CLI entry point
│
├── services/
│   ├── gateway/             ← API Gateway :8000
│   ├── orchestrator/        ← Agent Orchestrator + Celery :8001
│   ├── rag/                 ← RAG/Pinecone Service :8002
│   ├── graph/               ← Neo4j Graph Service :8003
│   ├── outreach/            ← Email Outreach Service :8004 (NEW)
│   └── prospect_api/        ← Prospect Intelligence API :8006 (NEW)
│
├── scripts/
│   └── setup.sh             ← One-command setup
├── docker-compose.yml
├── .env.example
└── README.md
```
