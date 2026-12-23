FROM python:3.11-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1
RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates tesseract-ocr tesseract-ocr-rus tesseract-ocr-eng poppler-utils \
    util-linux antiword catdoc libarchive-tools openssh-client \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 10001 developer \
    && install -d -o developer -g developer /work/state
WORKDIR /work/backend/osint-agent
COPY backend/osint-agent/pyproject.toml ./
RUN python -c "import tomllib; p=tomllib.load(open('pyproject.toml','rb'))['project']; print(*p['dependencies'], *p['optional-dependencies']['dev'], 'debugpy>=1.8,<2', sep='\\n')" >/tmp/deps.txt \
    && python -m pip install --no-cache-dir -r /tmp/deps.txt && python -m pip check
ENV PYTHONPATH=/work/backend/osint-agent/src
RUN ln -s /work/state data
USER developer
