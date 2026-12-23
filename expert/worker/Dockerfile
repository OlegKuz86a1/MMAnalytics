FROM python:3.12-slim-bookworm AS base
ARG WITH_NLP=false
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONPATH=/app/backend/osint-agent/src HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 HOME=/tmp
WORKDIR /app
COPY expert/worker/requirements*.txt ./
RUN pip install --no-cache-dir -r requirements.txt && \
    if [ "$WITH_NLP" = true ]; then \
        pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu torch==2.8.0 && \
        pip install --no-cache-dir -r requirements-nlp.txt; \
    fi && pip check
COPY backend/osint-agent/src/osint_agent/__init__.py backend/osint-agent/src/osint_agent/editorial.py backend/osint-agent/src/osint_agent/event_log.py backend/osint-agent/src/osint_agent/
COPY backend/osint-agent/src/osint_agent/pitchdeck/ backend/osint-agent/src/osint_agent/pitchdeck/
COPY expert/gateway/src/main/resources/demo/*.pdf expert/gateway/src/main/resources/demo/
COPY expert/worker/*.py expert/worker/
FROM base AS tests
COPY expert/worker/tests/ expert/worker/tests/
RUN pip install --no-cache-dir pytest==8.4.2 && \
    python -B -m pytest -q -p no:cacheprovider expert/worker/tests && touch /tmp/validated
FROM base AS runtime
COPY --from=tests /tmp/validated /app/.worker-validated
USER 10001:10001
EXPOSE 8000
CMD ["python", "-m", "uvicorn", "expert.worker.app:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log", "--no-proxy-headers"]
