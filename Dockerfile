FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

RUN pip install --no-cache-dir actualpy>=0.13.0

COPY importer.py .

CMD ["python", "importer.py"]
