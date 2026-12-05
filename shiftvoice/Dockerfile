FROM python:3.11-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8080

RUN apt-get update && apt-get install -y --no-install-recommends \
    libsndfile1 \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --shell /bin/bash shiftvoice

COPY requirements.txt requirements-postgres.txt ./
RUN pip install --no-cache-dir -r requirements.txt -r requirements-postgres.txt

COPY --chown=shiftvoice:shiftvoice backend/ ./backend/
COPY --chown=shiftvoice:shiftvoice data/ ./data/
COPY --chown=shiftvoice:shiftvoice frontend/ ./frontend/

USER shiftvoice

EXPOSE 8080

CMD ["uvicorn", "backend.app.main:app", "--host", "0.0.0.0", "--port", "8080"]
