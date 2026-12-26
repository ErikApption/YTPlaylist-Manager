# syntax=docker/dockerfile:1
FROM python:3.12-slim

ARG POETRY_VERSION=2.3.4

ENV PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    POETRY_VIRTUALENVS_CREATE=false \
    POETRY_NO_INTERACTION=1 \
    # config.yaml, client_secret.json and token.json live in this mounted directory.
    YTPLAYLIST_DATA_DIR=/data \
    # No browser inside the container: sign in beforehand (see README).
    YTPLAYLIST_INTERACTIVE_AUTH=0 \
    STREAMLIT_SERVER_ADDRESS=0.0.0.0 \
    STREAMLIT_SERVER_PORT=8501 \
    STREAMLIT_SERVER_HEADLESS=true \
    STREAMLIT_SERVER_RUN_ON_SAVE=false \
    STREAMLIT_BROWSER_GATHER_USAGE_STATS=false

RUN pip install --no-cache-dir "poetry==${POETRY_VERSION}"

WORKDIR /app

# Dependencies first, so this layer is cached until the lock file changes.
COPY pyproject.toml poetry.lock README.md ./
RUN poetry install --only main --no-root

COPY src ./src
COPY .streamlit ./.streamlit
# Host file modes are not preserved reliably; make everything readable for the non-root user.
RUN chmod -R a+rX /app && poetry install --only main

# Run as a non-root user. Mount /data writable for this user (token refresh writes there).
RUN useradd --create-home --uid 1000 app && mkdir /data && chown app /data
USER app
VOLUME /data

EXPOSE 8501 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request as u; u.urlopen('http://localhost:8501/_stcore/health', timeout=3)"

ENTRYPOINT ["ytplaylist-manager"]
CMD ["run"]
