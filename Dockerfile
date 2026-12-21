########## builder: 装依赖，产物放 /install ##########
FROM python:3.12-slim AS builder
ARG APT_MIRROR=""
ARG PIP_MIRROR=""
RUN if [ -n "$APT_MIRROR" ]; then \
      sed -i "s|deb.debian.org|$APT_MIRROR|g; s|security.debian.org|$APT_MIRROR|g" /etc/apt/sources.list.d/debian.sources /etc/apt/sources.list 2>/dev/null || true; \
    fi && \
    apt-get update && apt-get install -y --no-install-recommends curl && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN if [ -n "$PIP_MIRROR" ]; then export PIP_INDEX_URL="$PIP_MIRROR"; fi && \
    pip install --no-cache-dir --prefix=/install -r requirements.txt && \
    pip install --no-cache-dir --prefix=/install yt-dlp

########## runtime: 只拷贝 site-packages + 代码，体积更小 ##########
FROM python:3.12-slim
ARG APT_MIRROR=""
RUN if [ -n "$APT_MIRROR" ]; then \
      sed -i "s|deb.debian.org|$APT_MIRROR|g; s|security.debian.org|$APT_MIRROR|g" /etc/apt/sources.list.d/debian.sources /etc/apt/sources.list 2>/dev/null || true; \
    fi && \
    apt-get update && apt-get install -y --no-install-recommends ffmpeg curl gosu && rm -rf /var/lib/apt/lists/*

# 从 builder 阶段拷贝已安装好的 Python 包（含 yt-dlp 的可执行脚本）
COPY --from=builder /install /usr/local

WORKDIR /app
COPY app ./app
COPY web ./web
COPY docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh
RUN chmod +x /usr/local/bin/docker-entrypoint.sh && \
    addgroup --system appuser && \
    adduser --system --ingroup appuser --home /home/appuser --no-create-home appuser && \
    mkdir -p /data /home/appuser && \
    chown -R appuser:appuser /app /home/appuser

ENV LINGGAN_DATA_DIR=/data \
    LINGGAN_PORT=8080 \
    LINGGAN_RELAY_SCAN_DIRS=/relay-config:/root/.cloudflared:/etc/cloudflared:/etc/frp:/etc/caddy

EXPOSE 8080
VOLUME ["/data"]

# 不在这里写 USER appuser：/data 是 VOLUME，宿主机挂载目录的属主在构建期无法预知
# （docker-compose 默认挂载 ./data，首次创建时可能是 root:root，或和宿主机 UID 不一致）。
# 用 entrypoint 以 root 身份启动、在运行时修正 /data 属主，再用 gosu 降权到 appuser 执行主进程，
# 这样既不以 root 跑应用进程，也不要求用户手动 chmod 宿主目录。
ENTRYPOINT ["/usr/local/bin/docker-entrypoint.sh"]
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080", "--proxy-headers", "--forwarded-allow-ips", "*"]
