FROM python:3.12-slim-bookworm AS base
ARG WITH_NLP=false
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 HOME=/tmp
WORKDIR /app
COPY services/inference/requirements*.txt ./
RUN pip install --no-cache-dir -r requirements.txt && \
    if [ "$WITH_NLP" = true ]; then \
        pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu torch==2.8.0 && \
        pip install --no-cache-dir -r requirements-nlp.txt; \
    fi && pip check
COPY expert/worker/telemetry.py expert/worker/
COPY services/inference/app.py services/inference/research.py services/inference/schemas.py services/inference/
FROM base AS tests
COPY services/inference/tests/ services/inference/tests/
RUN pip install --no-cache-dir pytest==8.4.2 && \
    python -B -m pytest -q -p no:cacheprovider services/inference/tests && touch /tmp/validated
FROM base AS runtime
COPY --from=tests /tmp/validated /app/.inference-validated
USER 10001:10001
EXPOSE 8100
CMD ["python", "-m", "uvicorn", "services.inference.app:app", "--host", "0.0.0.0", "--port", "8100", "--no-access-log", "--no-proxy-headers"]
