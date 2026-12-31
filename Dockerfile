FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

# Create non-root user matching TrueNAS's default 'apps' user (568)
RUN groupadd -g 568 apps && \
    useradd -u 568 -g 568 -m appuser

WORKDIR /app

RUN pip install --no-cache-dir "actualpy>=0.13.0"

COPY --chown=568:568 importer.py .

USER 568:568

CMD ["python", "importer.py"]
