"""板块上下文补识别：行情 industry 为空时东财补名 + 前列成分反查。

腾讯/新浪/网易报价不带行业；仅东财有 f127/f100。seed/eval 走腾讯时
板块强度会恒「未识别」。本模块不替换整份行情，只补板块名与排名条目。
"""
from __future__ import annotations

import time
from typing import Any, Dict, List, Optional, Tuple

from tea.core import logger as logger_mod, utils
from tea.data.errors import MarketError
from tea.data.providers.eastmoney import EM_UT, parse_quote as _parse_em_quote

# code → (industry, mono_ts)；短缓存避免盘中反复打东财单票
_INDUSTRY_CACHE: Dict[str, Tuple[str, float]] = {}
# code → (bk_or_name_key, mono_ts)；成分反查命中缓存
_MEMBER_HIT_CACHE: Dict[str, Tuple[str, float]] = {}


def _industry_ttl(market: Any) -> float:
    return float(market.cfg.get("market.industry_resolve_cache_sec", 600) or 600)


def resolve_industry(market: Any, code: str) -> str:
    """单独拉东财单票行业名；失败返回空串。不改动既有 quote 缓存。"""
    code = utils.norm_code(code)
    if len(code) != 6:
        return ""
    ttl = _industry_ttl(market)
    hit = _INDUSTRY_CACHE.get(code)
    now = time.monotonic()
    if hit and (now - hit[1]) <= ttl:
        return hit[0]
    industry = ""
    try:
        mkt = utils.market_of(code)
        with market._emd_scope("quote_retries", 1):
            data = market.f.get_json(market.cfg.get("market.quote_url"), {
                "secid": f"{mkt}.{code}",
                "fields": market.cfg.get("market.quote_fields"),
                "invt": 2, "fltt": 2, "ut": EM_UT,
            }, host_pool="cdn_hosts_quote").get("data") or {}
        if data:
            industry = str(_parse_em_quote(code, mkt, data).get("industry") or "").strip()
    except Exception as exc:
        logger_mod.get_logger("data").debug(
            "东财补行业失败 code=%s: %s", code, exc)
        industry = ""
    _INDUSTRY_CACHE[code] = (industry, now)
    return industry


def find_sector_by_member(market: Any, code: str) -> Tuple[Optional[dict], List[dict]]:
    """在排名前列板块成分里反查 code；返回 (排名条目, 成分列表)。"""
    code = utils.norm_code(code)
    if len(code) != 6:
        return None, []
    ttl = _industry_ttl(market)
    now = time.monotonic()
    cached = _MEMBER_HIT_CACHE.get(code)
    try:
        sectors = market.get_sector_ranking() or []
    except MarketError:
        return None, []
    top_n = max(1, int(market.cfg.get("market.member_backup_top_sectors", 10) or 10))
    if cached and (now - cached[1]) <= ttl:
        key = cached[0]
        for s in sectors[:top_n]:
            if s.get("bk") == key or s.get("name") == key:
                try:
                    members = market.get_sector_members(s["bk"])
                except MarketError:
                    members = []
                if any(m.get("code") == code for m in members):
                    return s, members
                break
    for s in sectors[:top_n]:
        bk = s.get("bk")
        if not bk:
            continue
        try:
            members = market.get_sector_members(bk)
        except MarketError:
            continue
        if any(m.get("code") == code for m in members):
            _MEMBER_HIT_CACHE[code] = (str(bk), now)
            return s, members
    return None, []


def resolve_sector_entry(market: Any, quote: dict,
                         prefer: Optional[str] = None
                         ) -> Tuple[Optional[dict], List[dict], str]:
    """板块条目解析链：prefer → quote.industry → 东财补名 → 成分反查。

    返回 (entry, members_hint, industry_used)。
    members_hint 仅成分反查路径预取；名称路径由调用方按需拉成分。
    """
    code = utils.norm_code(str(quote.get("code") or ""))
    name = str(prefer or quote.get("industry") or "").strip()
    fetched = False
    if not name and code:
        name = resolve_industry(market, code)
        fetched = bool(name)
    entry = market.find_sector(name) if name else None
    if entry:
        return entry, [], name
    if code:
        entry, members = find_sector_by_member(market, code)
        if entry:
            used = str(entry.get("name") or name or "")
            if fetched and name and not used:
                used = name
            return entry, members, used or name
    return None, [], name


def clear_caches() -> None:
    """自测隔离用。"""
    _INDUSTRY_CACHE.clear()
    _MEMBER_HIT_CACHE.clear()
