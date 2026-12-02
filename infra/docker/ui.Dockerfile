# Streamlit dashboard image. Multi-arch: linux/amd64 and linux/arm64.
FROM python:3.12-slim

RUN pip install --no-cache-dir uv==0.11.32

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH="/opt/venv/bin:$PATH"

WORKDIR /app
COPY ui/pyproject.toml ui/uv.lock ./
RUN uv sync --frozen --no-dev

COPY ui/streamlit/ ./streamlit/
COPY ui/.streamlit/ ./.streamlit/

RUN useradd --create-home --uid 1000 app
USER app

EXPOSE 8501
CMD ["streamlit", "run", "streamlit/app.py", "--server.address=0.0.0.0", "--server.port=8501", "--browser.gatherUsageStats=false"]
