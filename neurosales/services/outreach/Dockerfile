FROM python:3.11-slim

WORKDIR /app

# Install dependencies
RUN pip install --no-cache-dir \
    fastapi>=0.111.0 \
    uvicorn[standard]>=0.29.0 \
    httpx>=0.27.0 \
    pydantic>=2.6.0

COPY neurosales/ ./neurosales/
COPY services/outreach/ ./services/outreach/

CMD ["uvicorn", "services.outreach.main:app", "--host", "0.0.0.0", "--port", "8004"]
