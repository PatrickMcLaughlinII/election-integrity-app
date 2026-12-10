# Optional container image. The Windows PowerShell route in README.md needs no Docker.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    EIA_DB=/data/eia.sqlite3 EIA_BACKUP_DIR=/data/backups EIA_LOG_DIR=/data/logs
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
RUN useradd --create-home --uid 10001 eia && mkdir -p /data && chown -R eia:eia /data /app \
    && chmod +x docker-entrypoint.sh
USER eia
VOLUME ["/data"]
EXPOSE 5000

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:5000/health', timeout=4).status == 200 else 1)"

ENTRYPOINT ["./docker-entrypoint.sh"]
CMD ["python", "-m", "eia", "serve", "--host", "0.0.0.0", "--port", "5000"]
