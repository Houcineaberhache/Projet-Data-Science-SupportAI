# RAG & LLM Generation Service (FastAPI)
#
# Build from repository root:
#   docker build -f ml/rag/Dockerfile -t supportai-rag .

FROM python:3.11-slim

WORKDIR /app

RUN groupadd -g 10001 appgroup && \
    useradd -u 10001 -g appgroup -s /bin/sh -m appuser

COPY ml/rag/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY --chown=appuser:appgroup ml/rag ./ml/rag
COPY --chown=appuser:appgroup ml/retrieval/__init__.py ml/retrieval/config.py ml/retrieval/language.py ./ml/retrieval/

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

USER appuser

EXPOSE 8000

HEALTHCHECK --interval=10s --timeout=5s --start-period=10s --retries=5 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/health')"

CMD ["uvicorn", "ml.rag.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
