"""限流 / 会话状态存储抽象。

目前的实现仍是“进程内内存字典”，和拆分前 main.py 里的 `_RATE` 行为完全一致（单进程、
重启即清空、后台定期清理过期桶）。这里只是把读写行为封装成一个小接口：

    rate_ok(bucket, ip, limit, window) -> bool   # 判断并记录一次命中

未来如果要多进程 / 多实例共享限流状态（比如 uvicorn --workers > 1，或者以后拆成多个容器），
只需要把下面 `_InMemoryRateStore` 换成 Redis 或 SQLite 实现，上层调用方（main.py / routers/*)
不用改一行——都是调 `rate_ok()`。下面留了一个 SQLite 版本的骨架函数 `_sqlite_rate_ok`，
展示大致形状，默认不启用。
"""
import sqlite3
import time
from pathlib import Path


class _InMemoryRateStore:
    """和拆分前 main.py 里的 _RATE 字典行为完全一致：{"bucket|ip": [命中时间戳, ...]}，
    带自动过期清理，防止公网长期运行时无限增长。"""

    def __init__(self, max_keys: int = 2000, prune_interval: float = 600.0):
        self._data: dict[str, list[float]] = {}
        self._last_prune: float = 0.0
        self._max_keys = max_keys
        self._prune_interval = prune_interval

    def _prune(self, now: float, window: int) -> None:
        if len(self._data) > self._max_keys or (now - self._last_prune > self._prune_interval and len(self._data) > 100):
            self._last_prune = now
            stale = [k for k, v in list(self._data.items()) if not v or (now - v[-1]) >= window]
            for k in stale:
                self._data.pop(k, None)

    def get(self, key: str, window: int) -> list[float]:
        now = time.time()
        hits = self._data.get(key, [])
        return [x for x in hits if now - x < window]

    def incr(self, key: str, now: float | None = None) -> None:
        now = now if now is not None else time.time()
        hits = self._data.get(key, [])
        hits.append(now)
        self._data[key] = hits

    def prune(self, window: int) -> None:
        self._prune(time.time(), window)


# 默认实现：维持拆分前的现状（进程内内存字典），不改变任何行为。
_store = _InMemoryRateStore()


def rate_ok(bucket: str, ip: str, limit: int, window: int = 3600) -> bool:
    """带自动过期清理的内存限流：防止公网长期运行时 _RATE 字典无限增长。
    和原 main.py 里的 `_rate_ok` 行为完全相同，只是实现搬到了这个模块、换了存储接口。
    """
    now = time.time()
    _store.prune(window)
    key = f"{bucket}|{ip}"
    hits = _store.get(key, window)
    if len(hits) >= limit:
        # 回写裁过期后的列表，和原实现一致（避免 get() 的拷贝丢失清理效果）
        _store._data[key] = hits
        return False
    _store.incr(key, now)
    return True


# 向后兼容：main.py 原来的私有名字，拆分期间路由模块可以直接当作平替来用。
_rate_ok = rate_ok


# ---------- 预留：SQLite 实现骨架（多进程共享限流状态时启用） ----------
# 想要多个 uvicorn worker / 多个容器实例共享同一份限流计数时，把 app/main.py（或各 routers）
# 里 `from .rate_store import rate_ok` 的来源换成这里的 SQLiteRateStore 实例即可，调用方签名不变。

class SQLiteRateStore:
    """骨架实现，未接入主流程。思路：一张 (bucket, ip, ts) 的表，rate_ok 时先删过期行再数当前行数。
    SQLite 对高频写入不是最优选择（会有文件锁开销），正式接多进程场景更推荐 Redis；
    这里只是给出一个不依赖额外服务、便于本地验证的最小实现样例。
    """

    def __init__(self, db_path: Path):
        self.db_path = db_path
        self._ensure_schema()

    def _conn(self) -> sqlite3.Connection:
        return sqlite3.connect(str(self.db_path), timeout=5)

    def _ensure_schema(self) -> None:
        with self._conn() as c:
            c.execute(
                "CREATE TABLE IF NOT EXISTS rate_hits (bucket TEXT NOT NULL, ip TEXT NOT NULL, ts REAL NOT NULL)"
            )
            c.execute("CREATE INDEX IF NOT EXISTS idx_rate_hits_key ON rate_hits(bucket, ip, ts)")

    def rate_ok(self, bucket: str, ip: str, limit: int, window: int = 3600) -> bool:
        now = time.time()
        cutoff = now - window
        with self._conn() as c:
            c.execute("DELETE FROM rate_hits WHERE bucket = ? AND ip = ? AND ts < ?", (bucket, ip, cutoff))
            (count,) = c.execute(
                "SELECT COUNT(*) FROM rate_hits WHERE bucket = ? AND ip = ?", (bucket, ip)
            ).fetchone()
            if count >= limit:
                return False
            c.execute("INSERT INTO rate_hits (bucket, ip, ts) VALUES (?, ?, ?)", (bucket, ip, now))
            return True
