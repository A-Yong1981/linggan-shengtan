FROM python:3.12-slim
ARG APT_MIRROR=""
ARG PIP_MIRROR=""
RUN if [ -n "$APT_MIRROR" ]; then \
      sed -i "s|deb.debian.org|$APT_MIRROR|g; s|security.debian.org|$APT_MIRROR|g" /etc/apt/sources.list.d/debian.sources /etc/apt/sources.list 2>/dev/null || true; \
    fi && \
    apt-get update && apt-get install -y --no-install-recommends ffmpeg curl && rm -rf /var/lib/apt/lists/*
RUN if [ -n "$PIP_MIRROR" ]; then export PIP_INDEX_URL="$PIP_MIRROR"; fi && \
    pip install --no-cache-dir yt-dlp
WORKDIR /app
COPY requirements.txt .
RUN if [ -n "$PIP_MIRROR" ]; then export PIP_INDEX_URL="$PIP_MIRROR"; fi && \
    pip install --no-cache-dir -r requirements.txt
COPY app ./app
COPY web ./web
ENV LINGGAN_DATA_DIR=/data \
    LINGGAN_PORT=8080 \
    LINGGAN_RELAY_SCAN_DIRS=/relay-config:/root/.cloudflared:/etc/cloudflared:/etc/frp:/etc/caddy
EXPOSE 8080
VOLUME ["/data"]
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080", "--proxy-headers", "--forwarded-allow-ips", "*"]
