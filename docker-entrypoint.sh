#!/bin/sh
# 容器以 root 启动（镜像默认 USER 是 root），这里只做一件事：
# 修正运行时才挂载进来的 /data（及可能的 relay-config 只读目录）属主，
# 然后用 gosu 降权到非特权用户 appuser 执行真正的应用进程（uvicorn）。
# 应用进程本身永远不会以 root 身份运行。
set -e

mkdir -p /data
chown -R appuser:appuser /data 2>/dev/null || true
if [ -n "${LINGGAN_NAS_MOUNT_TARGET:-/nas-storage}" ] && [ -d "${LINGGAN_NAS_MOUNT_TARGET:-/nas-storage}" ]; then
  chown -R appuser:appuser "${LINGGAN_NAS_MOUNT_TARGET:-/nas-storage}" 2>/dev/null || true
fi

exec gosu appuser "$@"
