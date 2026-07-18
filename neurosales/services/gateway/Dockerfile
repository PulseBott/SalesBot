FROM python:3.11-slim

WORKDIR /app

# Install gateway deps
COPY services/gateway/requirements.txt /tmp/gw_req.txt
RUN pip install --no-cache-dir -r /tmp/gw_req.txt

# Install neurosales package deps
COPY neurosales/requirements.txt /tmp/ns_req.txt
RUN pip install --no-cache-dir -r /tmp/ns_req.txt

# Copy source
COPY neurosales/ ./neurosales/
COPY services/gateway/ ./services/gateway/

CMD ["uvicorn", "services.gateway.main:app", "--host", "0.0.0.0", "--port", "8000"]
