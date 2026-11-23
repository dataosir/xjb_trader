"""跨进程的数据源健康冷却表。

launchd 每分钟新起一个进程，Fetcher 内存里的死节点与 ChainedProvider 的熔断
带不过去：上一分钟刚确认挂掉的东财，下一分钟又从第一个节点开始重撞一遍。
这里把失败按 host / source|method / endpoint 落到 data/market_health.json，
冷却期内直接绕开；任一成功立即清除记录。

只记录「本次是否需要绕开」，不参与评分，也不改变任何业务口径。
"""
from __future__ import annotations

import threading
import time
from typing import Optional

from tea.config.config_store import Config
from tea.core import utils

_LOCK = threading.RLock()
#: path → 已加载的 dict。进程生命周期很短，读一次即可；写入同步更新内存与磁盘。
_CACHE: dict = {}


def path(cfg: Config) -> str:
    return cfg.data_file("market_health_file")


def load(cfg: Config) -> dict:
    p = path(cfg)
    with _LOCK:
        data = _CACHE.get(p)
        if data is None:
            data = utils.read_json(p, default=None) or {}
            data.setdefault("hosts", {})
            data.setdefault("sources", {})
            data.setdefault("endpoints", {})
            _CACHE[p] = data
        return data


def save(cfg: Config) -> None:
    p = path(cfg)
    with _LOCK:
        data = _CACHE.get(p)
        if data is None:
            return
        data["updated_at"] = utils.now().strftime("%Y-%m-%d %H:%M:%S")
        utils.write_json(p, data)


def cooldown_sec(cfg: Config) -> float:
    try:
        return max(0.0, float(cfg.get("market.health_cooldown_min", 30) or 0)) * 60.0
    except (TypeError, ValueError):
        return 1800.0


def is_cooling(cfg: Config, kind: str, key: str, now: Optional[float] = None) -> bool:
    """该 host/source/endpoint 是否仍在冷却期。冷却时长 <= 0 时永久关闭。"""
    try:
        if cooldown_sec(cfg) <= 0:
            return False
        rec = load(cfg).get(kind, {}).get(str(key)) or {}
        return float(rec.get("until") or 0) > (now if now is not None else time.time())
    except Exception:  # 假 cfg / 测试替身：健康表只是锦上添花，不能拖垮取数
        return False


def mark(cfg: Config, kind: str, key: str, ok: bool, reason: str = "",
         ttl_sec: Optional[float] = None) -> bool:
    """记录一次成功/失败；返回状态是否发生变化（变了才落盘）。

    `ttl_sec` 可覆盖全局冷却：clist 这种「换节点就能通」的接口用短冷却，
    不该跟源级故障一样封半小时。
    """
    try:
        with _LOCK:
            data = load(cfg)
            bucket = data.setdefault(kind, {})
            key = str(key)
            if ok:
                if key in bucket:
                    bucket.pop(key)
                    save(cfg)
                    return True
                return False
            now = time.time()
            prev = bucket.get(key) or {}
            cooldown = cooldown_sec(cfg) if ttl_sec is None else max(0.0, float(ttl_sec))
            bucket[key] = {
                "until": now + cooldown,
                "last_fail_at": utils.now().strftime("%Y-%m-%d %H:%M:%S"),
                "fails": int(prev.get("fails") or 0) + 1,
                "reason": reason[:120] if reason else prev.get("reason") or "",
            }
            save(cfg)
            return True
    except Exception:
        return False


def forget_all(cfg: Config) -> None:
    """清空冷却表（用户主动重试时用）。"""
    with _LOCK:
        _CACHE[path(cfg)] = {"hosts": {}, "sources": {}, "endpoints": {}}
        save(cfg)
