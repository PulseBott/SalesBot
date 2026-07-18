FROM python:3.11-slim

WORKDIR /app

# Install graph service deps
COPY services/graph/requirements.txt /tmp/graph_req.txt
RUN pip install --no-cache-dir -r /tmp/graph_req.txt

# Install neurosales package deps
COPY neurosales/requirements.txt /tmp/ns_req.txt
RUN pip install --no-cache-dir -r /tmp/ns_req.txt

# Copy source
COPY neurosales/ ./neurosales/
COPY services/graph/ ./services/graph/

CMD ["uvicorn", "services.graph.main:app", "--host", "0.0.0.0", "--port", "8003"]
