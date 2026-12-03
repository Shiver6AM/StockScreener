# Backend image (API, worker, migrations). Multi-arch: linux/amd64 and linux/arm64.
FROM python:3.12-slim AS base

RUN pip install --no-cache-dir uv==0.11.32

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH="/opt/venv/bin:$PATH"

WORKDIR /app

# Dependencies first (cached layer)
COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

# FinBERT news sentiment: CPU-only PyTorch + Hugging Face Transformers (arm64 and amd64).
# Kept outside uv.lock so the PyTorch CPU index doesn't affect other dependencies.
# Build with --build-arg INSTALL_FINBERT=0 for a smaller image (lexicon sentiment only).
ARG INSTALL_FINBERT=1
RUN if [ "$INSTALL_FINBERT" = "1" ]; then \
      uv pip install --python /opt/venv/bin/python --no-cache \
        --index-url https://download.pytorch.org/whl/cpu --extra-index-url https://pypi.org/simple \
        torch==2.5.1 transformers==4.46.3; \
    fi

COPY backend/ ./
# --inexact keeps torch/transformers (installed above, outside uv.lock): a plain
# `uv sync` removes every package the lockfile doesn't list.
RUN uv sync --frozen --no-dev --inexact
RUN if [ "$INSTALL_FINBERT" = "1" ]; then \
      python -c "import torch, transformers; print('FinBERT deps OK', torch.__version__)"; \
    fi

RUN useradd --create-home --uid 1000 app && mkdir -p /home/app/.cache/huggingface /data/research \
    && chown -R app /home/app/.cache /data/research
ENV HF_HOME=/home/app/.cache/huggingface
USER app

EXPOSE 8000
CMD ["uvicorn", "stockscreener.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
