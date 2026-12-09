
# Retrieval service: BM25 + Dense + Hybrid search.
# Build context: repository root.

# Stage 1: Dependencies, model and vector index
FROM python:3.11-slim AS builder

WORKDIR /app

RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

COPY ml/retrieval/requirements-serve.txt .

RUN pip install --no-cache-dir torch \
    --index-url https://download.pytorch.org/whl/cpu \
    && pip install --no-cache-dir -r requirements-serve.txt

ENV HF_HOME=/opt/hf \
    RETRIEVAL_CHROMA_PATH=/opt/index

RUN mkdir -p /opt/hf /opt/index

COPY ml/retrieval ./ml/retrieval

COPY data/processed/extracted/documents.jsonl \
    ./data/processed/extracted/documents.jsonl

COPY data/source_manifest.csv \
    ./data/source_manifest.csv

RUN python -m ml.retrieval.build_index


# Stage 2: Runtime
FROM python:3.11-slim AS runner

WORKDIR /app

# Create a non-root user and group
RUN groupadd -g 10001 appgroup && \
    useradd -m -u 10001 -g appgroup appuser

COPY --from=builder /opt/venv /opt/venv

COPY --from=builder --chown=appuser:appgroup /app /app

COPY --from=builder --chown=appuser:appgroup /opt/hf /opt/hf

COPY --from=builder --chown=appuser:appgroup /opt/index /opt/index

ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    HF_HOME=/opt/hf \
    HF_HUB_OFFLINE=1 \
    RETRIEVAL_CHROMA_PATH=/opt/index \
    RETRIEVAL_UPLOADS_PATH=/data/uploads

# Persistent storage for runtime documents
RUN mkdir -p /data/uploads && \
    chown -R appuser:appgroup /data

USER appuser

EXPOSE 8000

HEALTHCHECK --interval=10s --timeout=5s --start-period=60s --retries=5 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/health')"

CMD ["uvicorn", "ml.retrieval.api:app", "--host", "0.0.0.0", "--port", "8000"]
