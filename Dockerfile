FROM python:3.12.10-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app \
    PORT=8000

WORKDIR /app

COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY pyproject.toml package.json Makefile README.md SUBMISSION.md /app/
COPY src /app/src
COPY tests /app/tests
COPY data /app/data

EXPOSE 8000

# Default evaluation entrypoint: runs all 32 pytest tests + CLI valuation/elasticity/benchmark pipeline.
# For interactive Tactile 3D PWA hosting, override with: uvicorn src.api:app --host 0.0.0.0 --port 8000
CMD ["python", "src/main.py"]
