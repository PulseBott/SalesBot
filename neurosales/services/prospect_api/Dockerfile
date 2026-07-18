FROM python:3.11-slim

WORKDIR /app

# Install neurosales package deps
COPY neurosales/requirements.txt /tmp/ns_req.txt
RUN pip install --no-cache-dir -r /tmp/ns_req.txt

# Install FastAPI
RUN pip install --no-cache-dir \
    fastapi>=0.111.0 \
    uvicorn[standard]>=0.29.0

COPY neurosales/ ./neurosales/
COPY services/prospect_api/ ./services/prospect_api/

CMD ["uvicorn", "services.prospect_api.main:app", "--host", "0.0.0.0", "--port", "8006"]
