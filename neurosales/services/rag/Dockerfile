FROM python:3.11-slim

WORKDIR /app

COPY services/rag/requirements.txt /tmp/rag_req.txt
RUN pip install --no-cache-dir -r /tmp/rag_req.txt

COPY neurosales/requirements.txt /tmp/ns_req.txt
RUN pip install --no-cache-dir -r /tmp/ns_req.txt

COPY neurosales/ ./neurosales/
COPY services/rag/ ./services/rag/

CMD ["uvicorn", "services.rag.main:app", "--host", "0.0.0.0", "--port", "8002"]
