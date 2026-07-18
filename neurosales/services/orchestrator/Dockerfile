FROM python:3.11-slim

WORKDIR /app

# Install orchestrator deps
COPY services/orchestrator/requirements.txt /tmp/orch_req.txt
RUN pip install --no-cache-dir -r /tmp/orch_req.txt

# Install neurosales package deps
COPY neurosales/requirements.txt /tmp/ns_req.txt
RUN pip install --no-cache-dir -r /tmp/ns_req.txt

# Copy source
COPY neurosales/ ./neurosales/
COPY services/orchestrator/ ./services/orchestrator/

# Default: run the FastAPI server
# Override command in docker-compose to run celery worker
CMD ["uvicorn", "services.orchestrator.main:app", "--host", "0.0.0.0", "--port", "8001"]
