FROM python:3.12-slim
ARG VERSION=dev
LABEL org.opencontainers.image.title="llarrator" \
      org.opencontainers.image.version="${VERSION}" \
      org.opencontainers.image.description="Llarrator: reads your ebooks out loud"
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg poppler-utils && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY *.py LICENSE ./
COPY starter ./starter
COPY web ./web
# Books, accounts, exports and the downloaded voices all live in /data
RUN mkdir -p /data && chown 1000:1000 /data
ENV HOST=0.0.0.0 PORT=3007 LLARRATOR_DATA=/data LLARRATOR_MODELS=/data/models LLARRATOR_EXPORTS=/data/exports \
    PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
EXPOSE 3007
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
  CMD python -c "import os, urllib.request as u; u.urlopen(f'http://127.0.0.1:{os.environ[\"PORT\"]}/api/health', timeout=4)"
USER 1000:1000
CMD ["python", "-W", "ignore", "server.py"]
