"""结构化日志配置（P2 新增）。标准库 logging，输出到 stdout，格式含时间/级别/模块名，
Docker / systemd 等场景下直接被日志收集器按行采集即可，不引入额外依赖。

用法：在进程启动时调用一次 configure_logging()（main.py 已经这么做了）；
业务模块里用 `logging.getLogger(__name__)` 拿 logger，然后该记日志的地方正常记。
"""
import logging
import os
import sys

_CONFIGURED = False


class _PlainFormatter(logging.Formatter):
    """简单、人类可读的单行格式：时间 | 级别 | 模块名 | 消息。
    如果以后要接 ELK / Loki 之类，也可以在这里换成 JSON 格式，调用方不用改。
    """

    def format(self, record: logging.LogRecord) -> str:
        base = super().format(record)
        return base


_FMT = "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s"
_DATEFMT = "%Y-%m-%d %H:%M:%S"


def configure_logging(level: str | None = None) -> None:
    """配置 root logger，输出到 stdout。重复调用是安全的（只配置一次）。
    日志级别可用环境变量 LINGGAN_LOG_LEVEL 覆盖，默认 INFO。
    """
    global _CONFIGURED
    if _CONFIGURED:
        return
    lvl_name = (level or os.environ.get("LINGGAN_LOG_LEVEL", "INFO")).strip().upper()
    lvl = getattr(logging, lvl_name, logging.INFO)

    root = logging.getLogger()
    root.setLevel(lvl)

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(_PlainFormatter(_FMT, datefmt=_DATEFMT))
    root.handlers = [handler]

    # uvicorn 自己也会注册 handler，避免同一条日志被打两遍
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        logging.getLogger(name).handlers = []
        logging.getLogger(name).propagate = True

    _CONFIGURED = True
