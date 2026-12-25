FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1

WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY factory ./factory
RUN pip install --no-cache-dir .

CMD ["python", "-m", "factory"]
