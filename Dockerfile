FROM python:3.11.15-slim-bookworm@sha256:d29f48a31a8b408ed19272ca1e7b10ebae13b240a27e862d3d4217c528e2e0c3

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1 \
    HF_HOME=/app/.cache/huggingface

WORKDIR /app

RUN groupadd --gid 10001 app \
    && useradd --uid 10001 --gid app --no-create-home --shell /usr/sbin/nologin app

COPY requirements.txt /app/requirements.txt
RUN python -m pip install pip==26.2 setuptools==83.0.0 \
    && python -m pip install --requirement /app/requirements.txt \
    && rm -rf /usr/local/lib/python3.11/ensurepip \
        /usr/local/lib/python3.11/site-packages/pip \
        /usr/local/lib/python3.11/site-packages/pip-*.dist-info

ENV PYTHAINLP_DATA=/app/.cache/pythainlp \
    PYTHAINLP_OFFLINE=1

COPY --chown=10001:10001 src /app/src
COPY --chown=10001:10001 knowledge_base.txt /app/knowledge_base.txt
RUN mkdir -p /app/.cache && chown -R 10001:10001 /app/.cache

USER 10001:10001

EXPOSE 8000

HEALTHCHECK --interval=15s --timeout=3s --start-period=20s --retries=3 \
    CMD ["python", "-c", \
    "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health/live', timeout=2)"]

CMD ["uvicorn", "src.api.app:create_app", "--factory", "--host", "0.0.0.0", \
    "--port", "8000", "--workers", "1", "--no-server-header"]
