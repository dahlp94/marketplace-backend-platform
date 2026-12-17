FROM python:3.13.18-slim-trixie AS builder

COPY --from=ghcr.io/astral-sh/uv:0.13.7 /uv /bin/uv

# Use the interpreter shipped in this image. Do not download Python, and do not
# consult a managed interpreter that a host .python-version file might select.
ENV UV_PYTHON=/usr/local/bin/python3 \
    UV_PYTHON_DOWNLOADS=never \
    UV_NO_MANAGED_PYTHON=1 \
    UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1 \
    UV_PROJECT_ENVIRONMENT=/opt/venv

WORKDIR /build

# Install locked runtime dependencies before the project sources are copied so
# application edits reuse this layer. The cache mount stays on the builder.
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=pyproject.toml,target=/build/pyproject.toml \
    --mount=type=bind,source=uv.lock,target=/build/uv.lock \
    uv sync --locked --no-dev --no-install-project --no-managed-python

COPY pyproject.toml uv.lock README.md ./
COPY src ./src

RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-editable --no-managed-python

FROM python:3.13.18-slim-trixie AS runtime

RUN groupadd --gid 10001 marketplace \
    && useradd \
        --uid 10001 \
        --gid marketplace \
        --home-dir /home/marketplace \
        --create-home \
        --shell /usr/sbin/nologin \
        --no-log-init \
        marketplace \
    && rm -rf /usr/local/lib/python3.13/site-packages/pip \
        /usr/local/lib/python3.13/site-packages/pip-*.dist-info \
    && rm -f /usr/local/bin/pip /usr/local/bin/pip3 /usr/local/bin/pip3.13

# Keep the virtual environment at the absolute path recorded by the builder.
# Root ownership leaves the installation readable and not writable by the runtime user.
COPY --from=builder --chown=root:root /opt/venv /opt/venv

ENV PATH="/opt/venv/bin:${PATH}" \
    HOME=/home/marketplace \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

USER marketplace

WORKDIR /home/marketplace

EXPOSE 8000

CMD ["uvicorn", "marketplace.main:app", "--host", "0.0.0.0", "--port", "8000"]
