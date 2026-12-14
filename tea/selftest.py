"""selftest.py — 离线自测：不联网，用假行情验证核心公式与门禁是否与规格对齐。

每一项断言都在测试内按规格文档独立重算一遍，再和引擎输出比对，
所以它能抓住"实现和规格分叉"的问题，而不只是"代码没崩"。

    python -m tea selftest
"""
from __future__ import annotations

import contextlib
import datetime as _dt
import io as io_mod
import os
import sys
import tempfile
import threading
from typing import Any, Dict, List, Optional

from .analysis import (expectancy as exp_mod, followthrough as ft_mod,
                       identity as ident_mod, sentiment as sent_mod)
from .config import config_store, email_setup, notify_setup as notify_setup_mod
from .config.config_store import Config
from .core import logger as logger_mod, paths, utils
from .data import Market, MarketError, indicators
from .data.fetcher import Fetcher
from .core import notify as notify_mod
from .portfolio import (alert_feed as alert_feed_mod, plan as plan_mod, portfolio,
                        position_alert as pos_alert_mod, watch_pool as wp_mod)
from .runtime import runner as runner_mod
from .screening import gates, preflight, screener as screener_mod, seed_report, veto as veto_mod

TARGET = "600123"
TARGET_NAME = "测试光伏"
HOT_BK = "BK0001"
HOT_NAME = "光伏设备"


# ==================================================================== 断言框架

class Suite:
    def __init__(self, verbose: bool = True):
        self.verbose = verbose
        self.passed = 0
        self.failed: List[str] = []
        self.section = ""

    def head(self, title: str) -> None:
        self.section = title
        if self.verbose:
            print(f"\n── {title} " + "─" * max(0, 46 - len(title)))

    def ok(self, name: str, cond: bool, detail: str = "") -> bool:
        if cond:
            self.passed += 1
            if self.verbose:
                print(f"  ✓ {name}" + (f"　{detail}" if detail else ""))
        else:
            self.failed.append(f"[{self.section}] {name} — {detail}")
            print(f"  ✗ {name}　{detail}")
        return bool(cond)

    def eq(self, name: str, got: Any, want: Any, tol: Optional[float] = None) -> bool:
        if tol is not None and isinstance(got, (int, float)) and isinstance(want, (int, float)):
            cond = abs(got - want) <= tol
        else:
            cond = got == want
        return self.ok(name, cond, f"got={got} want={want}")

    def report(self) -> int:
        total = self.passed + len(self.failed)
        print("\n" + "=" * 56)
        print(f"自测结果：{self.passed}/{total} 通过")
        for f in self.failed:
            print(f"  ✗ {f}")
        print("=" * 56)
        return 0 if not self.failed else 1


# ==================================================================== 假行情

def _end_dates(n: int) -> List[str]:
    """生成 n 根日K的日期，最后一根落在最近一个交易日（交易日即今天）。

    日期只是 kline 的标签（指标只用 OHLC），不要求每根都是真实交易日；这里用
    「从最近交易日往前数 n 天」，保证最后一根是「今日最近数据」，让
    compute_indicators 的 kline_stale 判定为 False（与真实盘中/盘后一致）。
    """
    end = utils.parse_date(utils.latest_trading_day_str())
    return [(end - _dt.timedelta(days=n - 1 - i)).strftime("%Y-%m-%d") for i in range(n)]


def _klines(n: int = 30, start: float = 10.0, step: float = 0.06,
            half_range: float = 0.008) -> List[dict]:
    """构造温和上行的日 K：MA5≥MA10≥MA20，且 ATR 可算。"""
    dates = _end_dates(n)
    out = []
    for i in range(n):
        close = round(start + step * i, 4)
        out.append({
            "date": dates[i],
            "open": round(close * (1 - half_range / 2), 4),
            "close": close,
            "high": round(close * (1 + half_range), 4),
            "low": round(close * (1 - half_range), 4),
            "volume": 1000000 + i * 1000,
            "amount": 12000000.0,
        })
    return out


def _flat_klines(n: int = 30, level: float = 20.0) -> List[dict]:
    dates = _end_dates(n)
    return [{"date": dates[i], "open": level, "close": level,
             "high": level * 1.005, "low": level * 0.995,
             "volume": 100000, "amount": 1000000.0} for i in range(n)]


def _quote(code: str, name: str, price: float, chg: float, industry: str, **kw) -> dict:
    q = {
        "code": code, "mkt": utils.market_of(code), "name": name, "price": price,
        "high": kw.get("high", round(price * 1.01, 2)),
        "low": kw.get("low", round(price * 0.96, 2)),
        "open": kw.get("open", round(price * 0.97, 2)),
        "volume": 1000000, "amount_yi": kw.get("amount_yi", 15.0),
        "vol_ratio": kw.get("vol_ratio", 1.8), "turnover": kw.get("turnover", 8.5),
        "chg_pct": chg, "chg_amt": round(price * chg / (100 + chg), 4),
        "pre_close": round(price / (1 + chg / 100.0), 4),
        "cap_yi": kw.get("cap_yi", 120.0), "float_cap_yi": kw.get("cap_yi", 120.0),
        "industry": industry, "board": utils.board_of(code),
        "limit_up_pct": utils.limit_up_pct(code, name),
        "is_st": utils.is_st(name), "ts": "2026-08-02 14:10:00",
    }
    return q


SECTORS = [
    {"bk": HOT_BK, "name": HOT_NAME, "chg": 6.50, "up_n": 62, "down_n": 3},
    {"bk": "BK0002", "name": "储能", "chg": 4.20, "up_n": 40, "down_n": 8},
    {"bk": "BK0003", "name": "化工", "chg": 3.60, "up_n": 55, "down_n": 20},
    {"bk": "BK0004", "name": "半导体", "chg": 3.10, "up_n": 60, "down_n": 25},
    {"bk": "BK0005", "name": "汽车零部件", "chg": 3.00, "up_n": 50, "down_n": 22},
    {"bk": "BK0006", "name": "医药", "chg": 2.10, "up_n": 45, "down_n": 30},
    {"bk": "BK0007", "name": "银行", "chg": 0.80, "up_n": 20, "down_n": 12},
    {"bk": "BK0008", "name": "房地产", "chg": -0.50, "up_n": 10, "down_n": 40},
]


def _members(bk: str) -> List[dict]:
    """板块成分股：BK0001 里 2 家涨停 + 目标股排第 3（板块内前 10%）。"""
    if bk == HOT_BK:
        rows = [
            {"code": "600111", "name": "涨停一号", "chg": 9.95, "turnover": 12.0, "cap_yi": 90.0},
            {"code": "600222", "name": "涨停二号", "chg": 9.90, "turnover": 11.0, "cap_yi": 80.0},
            {"code": TARGET, "name": TARGET_NAME, "chg": 5.20, "turnover": 8.5, "cap_yi": 120.0},
        ]
        for i in range(27):
            rows.append({"code": f"6005{i:02d}", "name": f"跟风{i:02d}",
                         "chg": round(2.90 - i * 0.09, 2), "turnover": 5.0,
                         "cap_yi": 70.0 + i})
    elif bk == "BK0007":
        # 19 只填充股涨幅都高于 600999，保证 600999 排在末位（板块内后 50%）
        rows = [{"code": f"6013{i:02d}", "name": f"银行{i:02d}", "chg": round(2.0 - i * 0.04, 2),
                 "turnover": 1.0, "cap_yi": 900.0} for i in range(19)]
        rows.append({"code": "600999", "name": "测试银行", "chg": 1.00,
                     "turnover": 0.8, "cap_yi": 800.0})
    else:
        rows = [{"code": f"6{bk[-1]}{i:04d}", "name": f"{bk}成分{i:02d}",
                 "chg": round(2.50 - i * 0.20, 2), "turnover": 4.0, "cap_yi": 60.0}
                for i in range(12)]
    rows.sort(key=lambda x: x["chg"], reverse=True)
    for i, m in enumerate(rows, 1):
        m["rank"] = i
    return rows


class FakeMarket(Market):
    """离线行情：只覆盖网络方法，指标/板块上下文仍走真实实现。"""

    def __init__(self, cfg: Config):
        super().__init__(cfg)
        self.quotes: Dict[str, dict] = {
            TARGET: _quote(TARGET, TARGET_NAME, 12.00, 5.20, HOT_NAME,
                           high=12.10, low=11.50, open=11.60),
            "600999": _quote("600999", "测试银行", 20.00, 1.00, "银行",
                             high=20.2, low=19.8, cap_yi=800.0, vol_ratio=0.9,
                             turnover=0.8, amount_yi=3.0),
        }
        self.index = {"point": 3200.0, "chg_pct": 0.85, "ma20": 3150.0, "ma20_above": True,
                      "ma20_bias_pct": 1.59, "ma20_slope_pct": 0.5}
        self.breadth = {"rising": 3000, "falling": 1500, "total": 4800,
                        "advance_ratio": 3000 / 4500}
        self.limit_up = {"limit_up_count": 60, "max_boards": 5, "date": utils.compact_date()}
        self._members_cache: Dict[str, List[dict]] = {}

    # -------------------------------------------------- 覆盖网络方法
    def get_quote(self, code: str) -> dict:
        code = utils.norm_code(code)
        if code in self.quotes:
            return self.quotes[code]
        for s in SECTORS:
            for m in self.get_sector_members(s["bk"]):
                if m["code"] == code:
                    q = _quote(code, m["name"], 15.0, m["chg"], s["name"],
                               cap_yi=m.get("cap_yi") or 60.0,
                               turnover=m.get("turnover") or 4.0)
                    self.quotes[code] = q
                    return q
        q = _quote(code, f"未知{code}", 10.0, 0.0, "")
        self.quotes[code] = q
        return q

    def get_klines(self, code: str, limit: Optional[int] = None,
                   secid: Optional[str] = None) -> List[dict]:
        if secid and secid.endswith("000001"):
            return _flat_klines(25, 3100.0)
        code = utils.norm_code(code or "")
        if code == "600999":
            # 阴跌走势：MA5<MA10<MA20 且现价跌破 MA20 → 触发均线扣分
            return _klines(30, 26.0, -0.20)
        return _klines()

    def get_sector_ranking(self, force: bool = False) -> List[dict]:
        out = [dict(s) for s in sorted(SECTORS, key=lambda x: x["chg"], reverse=True)]
        for i, s in enumerate(out, 1):
            s["rank"] = i
        return out

    def get_sector_members(self, bk: str) -> List[dict]:
        if bk not in self._members_cache:
            self._members_cache[bk] = _members(bk)
        return self._members_cache[bk]

    def get_index(self) -> dict:
        return dict(self.index)

    def get_breadth(self) -> dict:
        return dict(self.breadth)

    def get_limit_up_stats(self, date: Optional[str] = None) -> dict:
        return dict(self.limit_up)

    def get_sector_fund_flow_top(self, force: bool = False, topn: Optional[int] = None) -> List[dict]:
        rows = [
            {"bk": "BK1200", "name": "电力设备", "chg": 0.31,
             "main_net_inflow": 3431974656.0, "rank": 1},
            {"bk": "BK1033", "name": "电池", "chg": 1.63,
             "main_net_inflow": 2531912960.0, "rank": 2},
            {"bk": "BK1303", "name": "锂电池", "chg": 0.68,
             "main_net_inflow": 1047369216.0, "rank": 3},
        ]
        n = int(topn or 3)
        return rows[:n]


# ==================================================================== 各项检查

def check_raw_parsing(t: Suite, cfg: Config) -> None:
    """用东财真实返回的原始 payload 验证行情解析的量级。

    其余检查全走 FakeMarket，绕过了 _parse_quote / get_index，所以“fltt 缩放
    系数搞错”这类 bug 它们一条也抱不住——曾经真的没抱住。
    下面的 payload 是 fltt=2 实际抓回来的形式：已经是最终浮点数。
    """
    t.head("行情解析 · fltt=2 量级")

    # 贵州茅台某日真实返回
    raw = {"f43": 1350.6, "f44": 1355.72, "f45": 1325.77, "f46": 1330.03,
           "f50": 1.08, "f58": "贵州茅台", "f168": 0.44, "f169": -11.16, "f170": -0.82}
    q = Market._parse_quote("600519", 1, raw)
    t.eq("现价不被缩放", q["price"], 1350.6, tol=1e-6)
    t.eq("涨幅不被缩放", q["chg_pct"], -0.82, tol=1e-6)
    t.eq("最高价", q["high"], 1355.72, tol=1e-6)
    t.eq("量比", q["vol_ratio"], 1.08, tol=1e-6)
    t.eq("换手率", q["turnover"], 0.44, tol=1e-6)

    # 尺度无关的自洽断言：价格和涨幅只要有一边被缩放，这个恒等式就破。
    implied = (q["price"] / q["pre_close"] - 1) * 100
    t.eq("涨幅与昨收自洽", round(implied, 2), q["chg_pct"], tol=0.01)

    # 指数：点位来自报价、MA20 来自 K 线，两边缩放不一致时
    # ma20_above 会恒为 False，把新开仓永久锁死。
    closes = [3800.0] * 20

    class _Stub:
        stats = {"requests": 0, "errors": 0, "cache_hits": 0}

        def get_json(self, url, params, host_pool=None):
            if "klt" in params:  # K 线：日期,开,收,高,低,量,额
                return {"data": {"klines": [f"2026-07-{i + 1:02d},3790,{c},3810,3780,1,2"
                                            for i, c in enumerate(closes)]}}
            return {"data": {"f43": 3832.26, "f170": 0.72}}

    idx = Market(cfg, fetcher=_Stub()).get_index()
    t.eq("指数点位不被缩放", idx["point"], 3832.26, tol=1e-6)
    t.eq("指数涨幅不被缩放", idx["chg_pct"], 0.72, tol=1e-6)
    t.eq("MA20", idx["ma20"], 3800.0, tol=1e-6)
    t.ok("点位与 MA20 同量级", abs(idx["point"] - idx["ma20"]) / idx["ma20"] < 0.5,
         f"point={idx['point']} ma20={idx['ma20']}")
    t.ok("3832 > MA20 3800 → 在上方", idx["ma20_above"] is True)


class _FakeClist:
    """模拟东财 clist：无论 pz 填多少都只回 100 行，但 total 报真值。

    这就是真接口的行为，也正是踩过的坑：请求 pz=6000 不报错，静悄悄只给 100 行；
    叠上按涨幅降序，拿到的是涨幅榜前 100 名——看起来很正常，实际是极端偏样本。
    """

    HARD_CAP = 100

    def __init__(self, chgs: list):
        self.chgs = chgs
        self.calls: list = []
        self.stats = {"requests": 0, "errors": 0, "cache_hits": 0}

    def get_json(self, url, params, host_pool=None):
        self.calls.append(dict(params))
        self.stats["requests"] += 1
        pn = max(1, int(params.get("pn", 1)))
        pz = min(int(params.get("pz", 20)), self.HARD_CAP)
        start = (pn - 1) * pz
        rows = [{"f12": f"{600000 + i:06d}", "f14": f"股{i}", "f3": c,
                 "f8": 3.0, "f20": 1.0e10, "f104": 1, "f105": 1}
                for i, c in enumerate(self.chgs[start:start + pz], start)]
        return {"data": {"total": len(self.chgs), "diff": rows}}


def check_clist_paging(t: Suite, cfg: Config) -> None:
    """clist 翻页：精确涨跌家数 + 板块成分不被截断。

    历史 bug：配置里写 pz=6000 / 1000 / 200，以为一次拿全，实际只拿到 100 行。
    后果是涨跌比恒为 100%（取到的全是涨幅榜前 100 名），以及大板块里 3~5.5%
    的温和票全部看不见——而那正是种子扫描要找的东西。
    """
    t.head("数据层 · clist 翻页与精确涨跌家数")

    # ---- 涨跌家数：5545 只，涨 3000 / 平 45 / 跌 2500（降序）
    rising_n, flat_n, falling_n = 3000, 45, 2500
    chgs = ([round(9.99 - i * 0.003, 4) for i in range(rising_n)]
            + [0.0] * flat_n
            + [round(-0.06 - i * 0.003, 4) for i in range(falling_n)])
    fake = _FakeClist(chgs)
    br = Market(cfg, fetcher=fake).get_breadth()
    t.eq("全市场总数取 data.total", br["total"], rising_n + flat_n + falling_n)
    t.eq("上涨家数精确", br["rising"], rising_n)
    t.eq("下跌家数精确", br["falling"], falling_n)
    t.eq("平盘家数精确", br["flat"], flat_n)
    t.eq("涨跌比", round(br["advance_ratio"], 6),
         round(rising_n / (rising_n + falling_n), 6), tol=1e-6)
    t.ok("标记为精确值", br["exact"] is True)
    # 翻完 5545 只要 56 页；二分定位应该远少于此，否则就是在硬碰接口。
    t.ok("请求数远少于全量翻页", len(fake.calls) <= 15,
         f"实际 {len(fake.calls)} 次（全量需 56 次）")
    t.ok("从不声称 pz>100", all(int(c["pz"]) <= 100 for c in fake.calls),
         f"pz={sorted({int(c['pz']) for c in fake.calls})}")

    # 一个普涨日：前 100 名全是涨的。旧实现在这里会算出 100%。
    fake2 = _FakeClist([round(9.99 - i * 0.002, 4) for i in range(1200)]
                       + [round(-0.5 - i * 0.001, 4) for i in range(800)])
    br2 = Market(cfg, fetcher=fake2).get_breadth()
    t.eq("普涨日不会误报 100%", round(br2["advance_ratio"], 4), round(1200 / 2000, 4), tol=1e-4)

    # ---- 板块成分：613 只，温和票（3~5.5%）全在前 100 名之外
    member_chgs = ([round(10.0 - i * 0.02, 4) for i in range(150)]      # 前 150 名均 >7%
                   + [round(5.4 - i * 0.01, 4) for i in range(240)]     # 5.4% → 3.0%
                   + [round(0.5 - i * 0.002, 4) for i in range(223)])
    fake3 = _FakeClist(member_chgs)
    members = Market(cfg, fetcher=fake3).get_sector_members("BK1205")
    t.eq("板块成分拿全", len(members), len(member_chgs))
    t.eq("末位成分股排名", members[-1]["rank"], len(member_chgs))
    mild = [m for m in members if 3.0 <= (m["chg"] or 0) <= 5.5]
    t.ok("温和票没被首页截掉", len(mild) >= 200, f"温和票 {len(mild)} 只")
    t.ok("温和票确实在前 100 名之外", min(m["rank"] for m in mild) > 100,
         f"最靠前的温和票排 {min(m['rank'] for m in mild)}")

    # ---- 板块排名：437 个，不能停在 300（3 页 × 100）
    fake4 = _FakeClist([round(15.0 - i * 0.03, 4) for i in range(437)])
    sectors = Market(cfg, fetcher=fake4).get_sector_ranking(force=True)
    t.eq("板块排名拿全", len(sectors), 437)
    t.eq("板块总数不是 3×100", len(sectors) % 100 != 0, True)


_THS_SECTOR_HTML = """
<html><body><table class="m-table">
<thead><tr><th>序号</th><th>板块</th><th>涨跌幅</th><th>总市值</th><th>换手率</th>
<th>涨跌额</th><th>上涨家数</th><th>下跌家数</th><th>领涨股</th><th>最新价</th></tr></thead>
<tbody>
<tr><td>1</td><td><a href="/thshy/detail/code/881155/">银行</a></td><td>1.20%</td>
<td>10万亿</td><td>0.3%</td><td>+0.09</td><td>20</td><td>8</td>
<td><a>招商银行</a></td><td>36.10</td></tr>
<tr><td>2</td><td><a href="/thshy/detail/code/881101/">煤炭开采加工</a></td><td>4.55%</td>
<td>1.2万亿</td><td>1.1%</td><td>+0.52</td><td>18</td><td>5</td>
<td><a>中国神华</a></td><td>41.20</td></tr>
<tr><td>3</td><td><a href="/thshy/detail/code/881151/">机场航运</a></td><td>2.10%</td>
<td>8000亿</td><td>0.8%</td><td>+0.21</td><td>10</td><td>9</td>
<td><a>上海机场</a></td><td>36.50</td></tr>
</tbody></table></body></html>
"""


_THS_MEMBER_HTML = """
<html><body><table class="m-table">
<thead><tr><th>序号</th><th>代码</th><th>名称</th><th>现价</th><th>涨跌幅(%)</th>
<th>涨跌</th><th>涨速(%)</th><th>换手(%)</th><th>量比</th><th>振幅(%)</th>
<th>成交额</th><th>流通股</th><th>流通市值</th><th>市盈率</th></tr></thead>
<tbody>
<tr><td>1</td><td>601088</td><td>中国神华</td><td>41.20</td><td>2.15%</td><td>0.87</td>
<td>0.10%</td><td>1.02%</td><td>1.10</td><td>3.1%</td><td>9.8亿</td><td>198.7亿</td>
<td>8000亿</td><td>12.4</td></tr>
<tr><td>2</td><td>600111</td><td>北方稀土</td><td>25.31</td><td>6.32%</td><td>1.50</td>
<td>0.12%</td><td>3.21%</td><td>1.10</td><td>5.6%</td><td>18.2亿</td><td>36.1亿</td>
<td>912.3亿</td><td>45.2</td></tr>
<tr><td>3</td><td>000983</td><td>山西焦煤</td><td>12.80</td><td>5.87%</td><td>0.71</td>
<td>0.05%</td><td>2.30%</td><td>0.98</td><td>4.2%</td><td>6.1亿</td><td>58.4亿</td>
<td>747.5亿</td><td>8.7</td></tr>
<tr><td>4</td><td>600111</td><td>北方稀土</td><td>25.31</td><td>6.32%</td><td>1.50</td>
<td>0.12%</td><td>3.21%</td><td>1.10</td><td>5.6%</td><td>18.2亿</td><td>36.1亿</td>
<td>912.3亿</td><td>45.2</td></tr>
<tr><td>5</td><td>600188</td><td>兖矿能源</td><td>14.20</td><td>1.02%</td><td>0.14</td>
<td>0.01%</td><td>0.55%</td><td>0.9</td><td>1.8%</td><td>2.0亿</td><td>49.0亿</td>
<td>--</td><td>--</td></tr>
</tbody></table></body></html>
"""


class _BackupFetcher:
    """clist 全挂、同花顺 HTML 可用的抓取器（板块排名 + 成分股备源）。"""

    def __init__(self, html: str = _THS_SECTOR_HTML,
                 member_html: str = _THS_MEMBER_HTML):
        self.html = html
        self.member_html = member_html
        self.stats = {"requests": 0, "errors": 0, "cache_hits": 0}
        self.json_calls: list = []
        self.text_calls: list = []

    def get_json(self, url, params, host_pool=None):
        self.json_calls.append((url, dict(params)))
        self.stats["requests"] += 1
        self.stats["errors"] += 1
        raise MarketError("clist 不可用（自测注入）")

    def get_text(self, url, params=None, host_pool=None, encoding=None,
                 extra_headers=None):
        self.text_calls.append((url, encoding, extra_headers))
        self.stats["requests"] += 1
        if "/thshy/detail/" in str(url):
            return self.member_html
        return self.html


def check_sector_backup(t: Suite, cfg: Config) -> None:
    """板块排名备源：东财 clist 被 WAF 掐断时用同花顺行业一览表兜底。

    同花顺页面是 GBK 的 HTML 表，口径也不同（881xxx、只有涨幅前 50）。备源
    只提供排名参考：不写东财磁盘缓存、不冒充能拉成分股的东财板块。
    """
    from .data.market import parse_ths_sector_table, sector_name_key, sector_names_match

    t.head("数据层 · 板块排名备源（同花顺行业一览表）")

    rows = parse_ths_sector_table(_THS_SECTOR_HTML)
    t.eq("备源解析行数", len(rows), 3)
    t.eq("按涨幅重新排序", [s["name"] for s in rows], ["煤炭开采加工", "机场航运", "银行"])
    t.eq("重排后名次连续", [s["rank"] for s in rows], [1, 2, 3])
    t.eq("涨幅解析（去掉 % 号）", rows[0]["chg"], 4.55, tol=1e-6)
    t.eq("涨/跌家数取对列", (rows[0]["up_n"], rows[0]["down_n"]), (18, 5))
    t.eq("行业代码取自详情链接", rows[0]["bk"], "881101")
    t.eq("来源标记为同花顺", rows[0]["source"], "10jqka")

    t.ok("行业别名匹配（航空机场 ↔ 机场航运）",
         sector_names_match("航空机场", "机场航运"))
    t.eq("尾部罗马分级不计入板块名", sector_name_key("半导体Ⅱ"), "半导体")
    t.ok("不同板块不误配", not sector_names_match("银行", "煤炭开采加工"))

    cache_path = cfg.data_file("sector_cache_file")
    before = None
    if os.path.exists(cache_path):
        with open(cache_path, "rb") as fh:
            before = fh.read()

    # ---- 探测已判 clist 不可用：仍然先试备源，拿得到就用实时排名（优于昨日磁盘）
    bf = _BackupFetcher()
    mk = Market(cfg, fetcher=bf)
    mk.set_clist_down(True)
    sec = mk.get_sector_ranking(force=True)
    t.eq("clist 不可用 → 备源实时排名", [s["name"] for s in sec],
         ["煤炭开采加工", "机场航运", "银行"])
    t.ok("备源排名标记为降级（非磁盘 stale）",
         mk.sector_degraded is True and mk.sector_stale is False,
         f"degraded={mk.sector_degraded} stale={mk.sector_stale}")
    t.ok("备源不走 clist", len(bf.json_calls) == 0, f"json_calls={len(bf.json_calls)}")
    t.eq("备源请求声明 GBK", bf.text_calls[0][1] if bf.text_calls else None, "gbk")
    t.ok("备源请求带 Referer",
         (bf.text_calls[0][2] or {}).get("Referer", "").startswith("https://q.10jqka.com.cn"),
         str(bf.text_calls[:1]))

    after = None
    if os.path.exists(cache_path):
        with open(cache_path, "rb") as fh:
            after = fh.read()
    t.ok("备源结果不写东财磁盘缓存", after == before,
         f"before={len(before or b'')}B after={len(after or b'')}B")

    # ---- 实时 clist 失败：备源先于磁盘缓存接管
    bf2 = _BackupFetcher()
    mk2 = Market(cfg, fetcher=bf2)
    sec2 = mk2.get_sector_ranking(force=True)
    t.eq("实时失败 → 备源接管", sec2[0]["name"], "煤炭开采加工")
    t.ok("实时失败走备源后标记降级", mk2.sector_degraded is True)

    entry = mk2.find_sector("航空机场")
    t.eq("别名能找到同花顺板块", (entry or {}).get("bk"), "881151")

    json_before = len(bf2.json_calls)
    ctx = mk2.sector_context({"industry": "航空机场", "code": "600009"})
    t.eq("sector_context 认出备源板块", (ctx.get("found"), ctx.get("name")),
         (True, "机场航运"))
    t.eq("备源板块不拉成分股（881xxx 不是东财 bk）", len(ctx.get("members") or []), 0)
    t.eq("不拿备源代码去撞 clist", len(bf2.json_calls), json_before)
    t.ok("sector_context 透传降级标记", ctx.get("degraded") is True)

    # ---- industry 空：东财单票补名 → 仍无则前列成分反查
    from tea.data import sector_resolve as sec_res
    from .data.market import _parse_yi, parse_ths_member_table

    class _IndustryFetcher(_BackupFetcher):
        def get_json(self, url, params, host_pool=None):
            if "qt/stock/get" in str(url):
                self.json_calls.append((url, dict(params or {})))
                self.stats["requests"] += 1
                return {"data": {
                    "f127": "机场航运", "f58": "上海机场",
                    "f43": 36.5, "f170": 2.0, "f169": 0.7,
                    "f44": 37.0, "f45": 36.0, "f46": 36.0, "f47": 1000.0,
                    "f48": 1e8, "f50": 1.0, "f168": 1.0,
                    "f116": 1e10, "f117": 1e10,
                }}
            return super().get_json(url, params, host_pool=host_pool)

    sec_res.clear_caches()
    bf_ind = _IndustryFetcher()
    mk_ind = Market(cfg, fetcher=bf_ind)
    mk_ind.set_clist_down(True)
    mk_ind.get_sector_ranking(force=True)
    n_json = len(bf_ind.json_calls)
    ctx_ind = mk_ind.sector_context({"industry": "", "code": "600009"})
    t.eq("空 industry 东财补名后找到板块",
         (ctx_ind.get("found"), ctx_ind.get("name")), (True, "机场航运"))
    t.ok("东财补名发起了单票报价", len(bf_ind.json_calls) > n_json)

    sec_res.clear_caches()
    bf_skip = _IndustryFetcher()
    mk_skip = Market(cfg, fetcher=bf_skip)
    mk_skip.set_clist_down(True)
    mk_skip.get_sector_ranking(force=True)
    n_stock = len([c for c in bf_skip.json_calls if "qt/stock/get" in str(c[0])])
    mk_skip.sector_context({"industry": "机场航运", "code": "600009"})
    n_stock2 = len([c for c in bf_skip.json_calls if "qt/stock/get" in str(c[0])])
    t.eq("已有 industry 不发起东财补名", n_stock2, n_stock)

    sec_res.clear_caches()
    bf_mem = _BackupFetcher()
    mk_mem = Market(cfg, fetcher=bf_mem)
    mk_mem.set_clist_down(True)
    mk_mem.get_sector_ranking(force=True)
    ctx_mem = mk_mem.sector_context({"industry": "", "code": "600111"})
    t.eq("东财补失败后成分反查命中", ctx_mem.get("found"), True)
    t.eq("成分反查板块名", ctx_mem.get("name"), "煤炭开采加工")
    t.ok("成分反查带成员",
         any(m.get("code") == "600111" for m in (ctx_mem.get("members") or [])))

    # ---- 成分股备源：881xxx 无东财 BK，改用同花顺行业详情页首屏 20 只


    members = parse_ths_member_table(_THS_MEMBER_HTML)
    t.eq("成分页解析并去重", len(members), 4)
    t.eq("成分页按涨幅降序", [m["code"] for m in members],
         ["600111", "000983", "601088", "600188"])
    t.eq("成分页名次连续", [m["rank"] for m in members], [1, 2, 3, 4])
    t.eq("流通市值解析为亿", members[0]["cap_yi"], 912.3, tol=1e-6)
    t.eq("缺市值填 None", members[-1]["cap_yi"], None)
    t.eq("换手率去 % 号", members[0]["turnover"], 3.21, tol=1e-6)
    t.eq("成分页来源标记", members[0]["source"], "10jqka")
    t.eq("市值单位：万亿", _parse_yi("1.2万亿"), 12000.0, tol=1e-6)
    t.eq("市值单位：万", _parse_yi("5300万"), 0.53, tol=1e-6)

    bf3 = _BackupFetcher()
    mk3 = Market(cfg, fetcher=bf3)
    mem3 = mk3.get_sector_members("881101")
    t.eq("881 代码走同花顺成分页", [m["code"] for m in mem3],
         ["600111", "000983", "601088", "600188"])
    t.eq("成分页请求地址按代码填充", bf3.text_calls[0][0],
         "https://q.10jqka.com.cn/thshy/detail/code/881101/")
    t.eq("成分页请求声明 GBK", bf3.text_calls[0][1], "gbk")
    n_calls = len(bf3.text_calls)
    mk3.get_sector_members("881101")
    t.eq("成分页结果走内存缓存", len(bf3.text_calls), n_calls)

    # ---- 种子扫描：降级日改用同花顺成分股，但只作观察样本
    class _DegradedMarket:
        sector_stale = False
        sector_degraded = True

        def __init__(self):
            self.member_calls = 0

        def get_sector_ranking(self):
            return [{"bk": f"8811{i:02d}", "name": f"行业{i}", "chg": 4.55,
                     "rank": i, "up_n": 18, "down_n": 5, "source": "10jqka"}
                    for i in range(1, 13)]

        def get_sector_members(self, bk):
            self.member_calls += 1
            # rank≤8 + 涨停≥2 → 过板块硬门槛；涨幅都不在温和窗内，避免触发预审。
            return [
                {"code": "600111", "name": "北方稀土", "chg": 10.0, "turnover": 3.2,
                 "cap_yi": 912.3, "rank": 1},
                {"code": "000983", "name": "山西焦煤", "chg": 10.0, "turnover": 2.3,
                 "cap_yi": 747.5, "rank": 2},
                {"code": "601088", "name": "中国神华", "chg": 2.15, "turnover": 1.0,
                 "cap_yi": 8000.0, "rank": 3},
            ]

    dm = _DegradedMarket()
    out = screener_mod.Screener(cfg, dm).rank_sectors(io=None)
    t.eq("降级日只扫前 10 个行业（防同花顺反爬）", dm.member_calls, 10)
    t.eq("降级标记透传", out.get("degraded"), True)
    t.ok("降级样本仍给出观察板块", bool(out["top"]), str(out["top"]))
    t.eq("备源日仍给出最强板块涨幅", out["strongest_sector_chg"], 4.55, tol=1e-6)

    old_enabled = cfg.get("market.member_backup_enabled", True)
    cfg.set("market.member_backup_enabled", False)
    try:
        dm_off = _DegradedMarket()
        out_off = screener_mod.Screener(cfg, dm_off).rank_sectors(io=None)
    finally:
        cfg.set("market.member_backup_enabled", old_enabled)
    t.eq("关闭成分股备源 → 不扫成分股", dm_off.member_calls, 0)
    t.eq("关闭成分股备源 → TOP 为空", out_off["top"], [])
    t.eq("关闭时仍透传降级", out_off.get("degraded"), True)

    # 降级样本绝不变成可买：即使预审给出可买，seed_scan 也必须清零并入观察，
    # 否则 runner.seed_plan 会拿「首屏 20 只」写次日计划。
    sc = screener_mod.Screener(cfg, _DegradedMarket())
    fake_ev = {"code": "600111", "name": "北方稀土", "total_score": 80.0,
               "pass_threshold": 60.0, "price": 25.31, "triggers": [],
               "sector": {"name": "行业1"}}
    sc.preflight_outputs = lambda passed, tracer: {
        "buyable": [dict(fake_ev)], "watch": [], "near_miss": [],
        "dropped_buyable": [], "candidates": []}
    res = sc.seed_scan(sent={"stance": "进攻", "allow_new": True, "score": 70.0,
                             "index": {"point": 3200.0, "ma20": 3150.0,
                                       "ma20_bias_pct": 1.59}},
                       include_eve=False, write_trace=False)
    t.eq("降级日绝不产出可买（不写计划）", res["buyable"], [])
    t.ok("原可买候选降为观察", [w.get("code") for w in res["watch"]], ["600111"])
    t.ok("降级原因写进 notes",
         any("降级" in n for n in res.get("notes") or []), str(res.get("notes")))


def check_disk_fallback(t: Suite, cfg: Config) -> None:
    """无备源/慢源接口的磁盘兜底：实时取数失败回退最近成功值。

    东财 clist/ztpool 间歇性 RemoteDisconnected，且无备源。大盘指数降级链在网抖时
    可能超过天气单路超时；实时失败时回退磁盘缓存并标注 stale，避免「上证 —」。
    """
    t.head("数据层 · 涨跌家数/涨停池磁盘兜底")

    class _FailFetcher:
        def __init__(self):
            self.stats = {"requests": 0, "errors": 0, "cache_hits": 0}

        def get_json(self, url, params, host_pool=None):
            self.stats["requests"] += 1
            self.stats["errors"] += 1
            raise MarketError("模拟网络失败")

        def stats_line(self):
            return ""

    # 先落一份兜底缓存（模拟上一次成功取数）
    mk0 = Market(cfg)
    mk0._kv_disk_save("breadth", {"rising": 3000, "falling": 1500, "flat": 45,
                                  "total": 4545, "advance_ratio": 3000 / 4500,
                                  "exact": True})
    mk0._kv_disk_save("ztpool", {"limit_up_count": 55, "max_boards": 5,
                                 "date": "20260818", "ok": True})
    mk0._kv_disk_save("index", {"point": 3200.0, "chg_pct": 0.5, "ma20": 3150.0,
                                "ma20_above": True})

    # 实时取数全失败 → 回退兜底缓存并标注 stale
    mk = Market(cfg, fetcher=_FailFetcher())
    br = mk.get_breadth()
    t.ok("涨跌家数回退缓存且标注 stale",
         br.get("stale") is True and br.get("rising") == 3000,
         f"stale={br.get('stale')} rising={br.get('rising')}")
    zt = mk.get_limit_up_stats()
    t.ok("涨停池回退缓存且标注 stale",
         zt.get("stale") is True and zt.get("limit_up_count") == 55,
         f"stale={zt.get('stale')} count={zt.get('limit_up_count')}")
    t.ok("兜底不含 error（避免被误报为数据缺口）", zt.get("error") is None,
         f"error={zt.get('error')}")
    idx = mk.get_index()
    t.ok("大盘指数回退缓存且标注 stale",
         idx.get("stale") is True and idx.get("point") == 3200.0,
         f"stale={idx.get('stale')} point={idx.get('point')}")
    t.ok("指数磁盘兜底保留 MA20", idx.get("ma20") == 3150.0,
         f"ma20={idx.get('ma20')}")

    # 板块排名兜底：实时失败回退磁盘缓存，且标注 sector_stale（选股据此告警）
    mk0._sector_disk_save([{"bk": "BK1", "name": "农业", "chg": 8.0, "rank": 1}])
    mk3 = Market(cfg, fetcher=_FailFetcher())
    sec = mk3.get_sector_ranking()
    t.ok("板块排名回退缓存且标注 sector_stale",
         mk3.sector_stale is True and len(sec) == 1 and sec[0]["name"] == "农业",
         f"stale={mk3.sector_stale} sec={[s['name'] for s in sec]}")
    t.ok("板块排名兜底条目带 stale 标记（共振分据此归零板块强度）",
         sec[0].get("stale") is True, f"sec[0].stale={sec[0].get('stale')}")
    ctx = mk3.sector_context({"industry": "农业", "code": "000001"})
    t.ok("sector_context 透传 stale（非种子路径的共振分同样归零）",
         ctx.get("stale") is True and ctx.get("found") is True and ctx.get("name") == "农业",
         f"stale={ctx.get('stale')} found={ctx.get('found')} name={ctx.get('name')}")


class _FakeZtPool:
    """模拟涨停池：只有 good_date 那天有数据，其余日期回空池。

    真接口实测：非交易日回 `rc=0, data={tc:0, pool:[]}`（取数成功、确实没有），
    而 ut 令牌不对回 `rc=205, data=null`（取数失败）。两者必须分开，所以这里严格
    按真接口的形状返回。
    """

    def __init__(self, good_date: str, n: int, max_boards: int, rc: int = 0):
        self.good_date = good_date
        self.n = n
        self.max_boards = max_boards
        self.rc = rc
        self.dates: list = []
        self.stats = {"requests": 0, "errors": 0, "cache_hits": 0}

    def get_json(self, url, params, host_pool=None):
        self.dates.append(str(params.get("date")))
        self.stats["requests"] += 1
        if self.rc != 0:
            return {"rc": self.rc, "data": None}
        if str(params.get("date")) != self.good_date:
            return {"rc": 0, "data": {"tc": 0, "pool": []}}
        pool = [{"lbc": (self.max_boards if i == 0 else 1)} for i in range(self.n)]
        return {"rc": 0, "data": {"tc": self.n, "pool": pool}}


def check_ztpool_fallback(t: Suite, cfg: Config) -> None:
    """涨停池：非交易日得回退到上一个交易日。

    涨停池是唯一按日期取的数据源。不回退就会出现「涨停 0 家」旁边坐着
    「前5板块均涨 10%」，情绪分和周期都是拿两个日期的数据拼出来的。
    """
    import datetime as _dt

    t.head("数据层 · 涨停池回退到交易日")

    real_now = utils.now
    try:
        sunday = _dt.datetime(2026, 8, 2, 16, 30)          # 周日
        utils.now = lambda when=None, _f=sunday: _f
        t.eq("周日的上一交易日是周五",
             utils.compact_date(utils.prev_trading_day(sunday.date())), "20260731")

        zt = _FakeZtPool("20260731", 68, 5)
        st = Market(cfg, fetcher=zt).get_limit_up_stats()
        t.eq("回退到上一交易日", st["date"], "20260731")
        t.eq("涨停家数", st["limit_up_count"], 68)
        t.eq("最高连板", st["max_boards"], 5)
        t.ok("标记了 fallback", st["fallback"] is True)
        t.ok("先试当日再往前找", zt.dates[0] == "20260802", f"实际顺序 {zt.dates}")

        # 显式指定日期时不能自作主张换日子：复盘、回填都靠它拿确定的那一天。
        zt2 = _FakeZtPool("20260731", 68, 5)
        st2 = Market(cfg, fetcher=zt2).get_limit_up_stats(date="20260803")
        t.eq("指定日期不回退", st2["date"], "20260803")
        t.eq("指定日期只请求一次", len(zt2.dates), 1)

        # ut 令牌失效（rc=205, data=null）不等于「今天没有涨停」。当成 0 的后果是：
        # 情绪公式拿 0 板扣 10 分，还可能触发冰点降仓把仓位砍到 1/4——一个取数
        # 失败悄悄变成减仓指令。这是真实踩过的坑：配置里的 ut 一直是错的。
        zt3 = _FakeZtPool("20260731", 68, 5, rc=205)
        st3 = Market(cfg, fetcher=zt3).get_limit_up_stats()
        t.ok("取数失败标记 ok=False", st3["ok"] is False)
        t.ok("取数失败不假装成 0 家", st3["limit_up_count"] is None,
             f"got={st3['limit_up_count']}")
        t.ok("取数失败时连板也是 None", st3["max_boards"] is None)
        t.ok("取数失败带错误描述", bool(st3.get("error")), f"error={st3.get('error')!r}")
        t.eq("坏令牌不往前翻日期", len(zt3.dates), 1)

        # 情绪公式遇到 None 得跳过这两项，而不是当成 0 去扣分 / 降仓。
        cls = sent_mod.compute_score({"index": {}, "sectors": [],
                                      "breadth": {"advance_ratio": 0.20},
                                      "limit_up": st3}, cfg)
        t.ok("取数失败不参与最高连板扣分",
             all(d["item"] != "最高连板" for d in cls["deltas"]),
             f"deltas={[d['item'] for d in cls['deltas']]}")
        t.ok("取数失败不触发冰点降仓",
             sent_mod.classify(cls, cfg)["ice_cut"] is False)
    finally:
        utils.now = real_now


class _FlakyTransport:
    """模拟按节点丢连接的东财：dead 集合里的 host 一律抛连接异常，其余回真数据。

    复刻真实现象：`push2` / `push2his` 某些节点 RemoteDisconnected，而 `push2delay`
    这类节点是通的。用它验证抓取器会绕开坏节点、并在会话里记住它们。
    """

    def __init__(self, cfg: Config, dead: set):
        self.f = Fetcher(cfg)
        self.f.delay_base = self.f.delay_spread = self.f.delay_after_error = 0.0  # 自测不等
        self.f.show_progress = False  # 自测故意造重试，不往报告里添提示行
        self.dead = dead
        self.hits: list = []

        def fake_get(full_url):
            host = full_url.split("//", 1)[1].split("/", 1)[0]
            self.hits.append(host)
            if host in self.dead:
                raise OSError("Remote end closed connection without response")
            return '{"ok": 1}'
        self.f._do_get = fake_get  # type: ignore[assignment]

    def get_json(self, url, params, host_pool=None):
        return self.f.get_json(url, params, host_pool=host_pool)


def check_host_failover(t: Suite, cfg: Config) -> None:
    """CDN 节点故障转移：坏节点不该拖垮取数。

    真实踩坑：修好代理后仍见 push2 / push2his RemoteDisconnected，而板块（同一
    节点池）却成功——旧实现每次随机挑节点，一次操作里多个请求各自随机，
    坏运气就整段失败。现在先活后死排序、重试走不同节点、会话内记住坏节点。
    """
    t.head("数据层 · CDN 节点故障转移")
    url = cfg.get("market.clist_url")
    pool = list(cfg.get("market.cdn_hosts_quote"))
    dead = {pool[0], pool[1]}  # 三选二坏，只剩最后一个能通
    good = pool[2]

    tr = _FlakyTransport(cfg, dead)
    tr.f.retries = len(pool)                       # 本例专测「轮不同节点」，把次数放开
    # 单次请求：哪怕连撞两个坏节点，重试也应落到好节点上
    js = tr.get_json(url, {"pn": 1}, host_pool="cdn_hosts_quote")
    t.ok("绕开坏节点最终取到数据", js.get("ok") == 1, f"hits={tr.hits}")
    t.ok("好节点没被误杀", good not in tr.f._dead_hosts)
    t.ok("试过的坏节点都进了黑名单",
         all(h in tr.f._dead_hosts for h in tr.hits if h in dead),
         f"hits={tr.hits} dead_hosts={tr.f._dead_hosts}")

    # 坏节点已知时，先活后死排序应让第一次尝试就直奔好节点
    tr.f._dead_hosts = set(dead)
    tr.hits.clear()
    js2 = tr.get_json(url, {"pn": 2}, host_pool="cdn_hosts_quote")
    t.ok("坏节点已知时首选好节点", tr.hits[0] == good, f"first={tr.hits[:1]}")
    t.ok("该请求仍成功", js2.get("ok") == 1)

    # 整池全坏：不能因为都在黑名单里就放弃，仍要逐次换不同节点试
    tr_all = _FlakyTransport(cfg, set(pool))
    tr_all.f.retries = len(pool)
    tr_all.f._dead_hosts = set(pool)
    try:
        tr_all.get_json(url, {"pn": 1}, host_pool="cdn_hosts_quote")
        t.ok("全坏时抛错", False)
    except Exception:
        t.ok("全坏时抛错", True)
    t.eq("retries 够时每个节点都试到（逐次换节点而非反复撞同一个）",
         len(set(tr_all.hits)), len(pool))

    # ---- 板块成分股：东财独家、无家可降，而种子扫描要扫 30 个板块×多页。
    # 东财整体不可用时每一环都死磕到顶，总耗时就从几十秒满到几分钟。
    fetcher = Fetcher(cfg)
    fetcher.delay_base = fetcher.delay_spread = fetcher.delay_after_error = 0.0
    fetcher.show_progress = False
    fetcher.retries = 8                       # 老配置可能把全局重试钉得很高
    tries: List[str] = []

    def always_down(full_url, **kw):
        tries.append(full_url)
        raise OSError("Remote end closed connection without response")

    fetcher._do_get = always_down  # type: ignore[assignment]
    mkt = Market(cfg, fetcher=fetcher)
    member_retries = max(1, int(cfg.get("market.member_retries", 2)))  # 节点池不再抬高它
    try:
        mkt.get_sector_members("BK0001")
        t.ok("成分股全失败时报错", False)
    except MarketError:
        t.ok("成分股全失败时报错", True)
    t.eq("成分股重试单独削到 member_retries", len(tries), member_retries)
    tries.clear()
    sector_retries = max(1, int(cfg.get("market.sector_retries", 3)))
    # 本段只验东财重试预算；备源会额外发一次同花顺请求（另见板块排名备源检查）
    mkt_no_backup = Market(Config({"market": {"sector_backup_enabled": False}}),
                           fetcher=fetcher)
    try:
        mkt_no_backup.get_sector_ranking(force=True)
    except MarketError:
        pass
    t.eq("板块排名重试覆盖整条 quote 节点池（sector_retries）", len(tries), sector_retries)
    t.eq("sector_retries 作用域用完即还原为全局重试", fetcher.retries, 8)

    # 涨跌家数同样是东财独家无备源：第一个页面失败即整体失败，重试也应覆盖全节点池。
    tries.clear()
    breadth_retries = max(1, int(cfg.get("market.breadth_retries", 3)))
    try:
        mkt.get_breadth()
    except MarketError:
        pass
    t.eq("涨跌家数重试覆盖整条 quote 节点池（breadth_retries）", len(tries), breadth_retries)

    # 东财报价/K 线是主源（push2/push2his），同样走节点池；重试要覆盖各自整条池
    # （报价 3、K 线 4），别只试前两个节点就切到腾讯等备源。
    from .data.providers.eastmoney import EastmoneyProvider
    em = EastmoneyProvider(cfg, fetcher)
    tries.clear()
    try:
        em.fetch_klines("600519")
    except MarketError:
        pass
    kline_retries = max(1, int(cfg.get("market.kline_retries", 4)))
    t.eq("东财 K 线重试覆盖 kline 节点池（kline_retries）", len(tries), kline_retries)
    t.eq("kline_retries 作用域用完即还原", fetcher.retries, 8)
    tries.clear()
    try:
        em.fetch_quote("600519")
    except MarketError:
        pass
    quote_retries = max(1, int(cfg.get("market.quote_retries", 3)))
    t.eq("东财报价重试覆盖 quote 节点池（quote_retries）", len(tries), quote_retries)

    # ---- 重试次数不再被节点池大小抬高：retries=2 就只试 2 次，报错文案同步报 2。
    # 真实踩坑：旧实现取 max(retries, len(hosts))，kline 池 4 个节点把一家源的死磕
    # 拉到 4×8s，降级链要等半分钟才轮得到下家——广度该由链提供，不是节点池。
    f_cap = Fetcher(cfg)
    f_cap.delay_base = f_cap.delay_spread = f_cap.delay_after_error = 0.0
    f_cap.show_progress = False
    f_cap.retries = 2
    cap_hits: List[str] = []

    def cap_down(full_url, **kw):
        cap_hits.append(full_url)
        raise OSError("Remote end closed connection without response")

    f_cap._do_get = cap_down  # type: ignore[assignment]
    try:
        f_cap.get_json(cfg.get("market.kline_url"), {"secid": "1.600519"},
                       host_pool="cdn_hosts_kline")
        t.ok("retries=2 全失败时报错", False)
    except MarketError as exc:
        t.ok("retries=2 全失败时报错", True)
        t.ok("异常文案报真实尝试次数（非节点池大小）",
             "请求失败(2次):" in str(exc), str(exc))
    t.eq("retries=2 就只发 2 次请求（kline 池有 4 个节点）", len(cap_hits), 2)

    # ---- 首选节点记忆：同 pool_key 高频请求应优先复用上次成功的节点（少走弯路）
    tr_pref = _FlakyTransport(cfg, set())          # 全活：谁都能通
    tr_pref.get_json(url, {"pn": 1}, host_pool="cdn_hosts_quote")
    first_host = tr_pref.hits[-1]                   # 第 1 次成功落在哪个节点
    tr_pref.hits.clear()
    tr_pref.get_json(url, {"pn": 2}, host_pool="cdn_hosts_quote")
    second_first = tr_pref.hits[0]
    tr_pref.hits.clear()
    tr_pref.get_json(url, {"pn": 3}, host_pool="cdn_hosts_quote")
    third_first = tr_pref.hits[0]
    t.eq("首选记忆 · 第2次首访=第1次成功节点", second_first, first_host)
    t.eq("首选记忆 · 第3次首访=第1次成功节点", third_first, first_host)
    t.eq("首选节点已落入 _preferred_host",
         tr_pref.f._preferred_host.get("cdn_hosts_quote"), first_host)
    # 首选节点突然敲不开：失败路径应把它从偏好里清掉，不再顽固复用
    tr_pref.dead = {first_host}
    tr_pref.hits.clear()
    tr_pref.get_json(url, {"pn": 4}, host_pool="cdn_hosts_quote")
    t.ok("首选节点死亡后清掉偏好（改记新的成功节点）",
         tr_pref.f._preferred_host.get("cdn_hosts_quote") != first_host,
         f"pref={tr_pref.f._preferred_host}")

    # ---- requests 分支容错解码：生僻股名（GB2312 越界字节）不能整条 UnicodeDecodeError
    class _FakeResp:
        def __init__(self, content):
            self.content = content
            self.encoding = None

        def raise_for_status(self):
            pass

        @property
        def text(self):                            # 默认路径 strict：越界字节会崩
            return self.content.decode(self.encoding or "utf-8", "strict")

    class _FakeSession:
        trust_env = False

        def __init__(self, content):
            self._content = content

        def get(self, url_, headers=None, timeout=None, proxies=None):
            return _FakeResp(self._content)

    fdec = Fetcher(cfg)
    bad_bytes = "㵘财".encode("utf-8") + b"\xff"    # GB2312 里没有的序列 + 越界字节
    strict_crashed = False
    try:
        bad_bytes.decode("gb2312")                 # 默认 strict
    except UnicodeDecodeError:
        strict_crashed = True
    t.ok("前提成立：越界字节在 strict 下确会崩", strict_crashed)
    fdec._sess = _FakeSession(bad_bytes)
    dec = fdec._do_get("http://qt.gtimg.cn/q=sh600519", encoding="gb2312")
    t.ok("requests 分支容错解码不 crash 且保留 U+FFFD",
         isinstance(dec, str) and "\ufffd" in dec, repr(dec))

    # ---- 零请求的统计行是废话：stats_line 应返回空串让调用方跳过
    fz = Fetcher(cfg)
    t.eq("Fetcher 零请求统计行为空串", fz.stats_line(), "")
    fz.stats["requests"] = 3
    t.ok("有请求时统计行照常输出",
         fz.stats_line() != "" and "网络请求" in fz.stats_line(), fz.stats_line())

    # ---- 板块缓存 schema 版本化：结构不匹配（含旧格式无 __version__）删缓存重拉
    from .data.market import SECTOR_CACHE_SCHEMA_VERSION
    mkt_sc = Market(cfg)
    sc_path = cfg.data_file("sector_cache_file")
    utils.write_json(sc_path, {"ver": mkt_sc.SECTOR_CACHE_VER, "ts": 32503680000.0,
                               "date": "2026-08-03", "sectors": [{"bk": "BK0001"}]})
    t.ok("旧格式缓存（无 __version__）读取返回 None", mkt_sc._sector_disk_load() is None)
    t.ok("schema 不匹配触发缓存文件删除", not os.path.exists(sc_path))
    mkt_sc._sector_disk_save([{"bk": "BK0001", "name": "光伏", "chg": 1.0, "rank": 1}])
    loaded = mkt_sc._sector_disk_load()
    t.ok("v1 格式写入后正常读回 data",
         bool(loaded) and loaded[0]["bk"] == "BK0001", str(loaded))
    raw_sc = utils.read_json(sc_path)
    t.eq("落盘顶层含 __version__", raw_sc.get("__version__"), SECTOR_CACHE_SCHEMA_VERSION)
    t.ok("落盘 data 包裹原有缓存内容",
         isinstance(raw_sc.get("data"), dict) and "sectors" in raw_sc["data"], str(raw_sc))


# ============================================== 多数据源：五家的固定响应

# 五家源用贵州茅台 600519 同一天的行情做样本：价 1350.60、量 29614 手、
# 额 4.0158 亿、昨收 1362.00。各家原始单位各不相同（腾讯万元、新浪股+元、
# 网易元），换算对了才会在这个共同口径上对齐——所以除了逐字段断言，
# 还横向比一次四家报价的一致性。
_MT_PRICE, _MT_PRE = 1350.60, 1362.00
_MT_VOL_HANDS, _MT_AMOUNT_YI, _MT_CHG_PCT = 29614.0, 4.0158, -0.837

_EM_QUOTE_RAW = {
    "f43": 1350.60, "f44": 1358.00, "f45": 1345.00, "f46": 1355.00,
    "f47": 29614, "f48": 401580000.0, "f50": 0.91, "f58": "贵州茅台",
    "f100": "酿酒行业", "f116": 1696500000000.0, "f117": 1696000000000.0,
    "f168": 0.24, "f169": -11.40, "f170": -0.837,
}


def _tencent_quote_text(symbol: str) -> str:
    """qt.gtimg.cn 的 `~` 分隔行（GBK 纯文本，只能按下标取）。"""
    idx = symbol.endswith("000001") and symbol.startswith("sh")
    f = ["0"] * 55
    f[0] = "1"
    f[1], f[2] = ("上证指数", "000001") if idx else ("贵州茅台", "600519")
    if idx:
        f[3], f[4], f[32] = "3832.26", "3804.86", "0.72"
        return f'v_{symbol}="' + "~".join(f) + '";'
    f[3], f[4], f[5], f[6] = "1350.60", "1362.00", "1355.00", "29614"
    f[31], f[32], f[33], f[34] = "-11.40", "-0.84", "1358.00", "1345.00"
    f[37], f[38] = "40158", "0.24"          # 成交额万元 / 换手率
    f[44], f[45] = "16960.0", "16965.0"     # 流通市值 / 总市值（亿）
    f[46] = "9.87"                          # 市净率：拿错下标时它会冒充流通市值
    f[49] = "0.91"                          # 量比
    return f'v_{symbol}="' + "~".join(f) + '";'


def _sina_quote_text(symbol: str) -> str:
    """hq.sinajs.cn 的逗号分隔行：量是**股**、额是**元**，且不给涨跌幅。"""
    return (f'var hq_str_{symbol}="贵州茅台,1355.000,1362.000,1350.600,'
            f'1358.000,1345.000,1350.500,1350.600,2961400,401580000.000,'
            f'2026-08-03,15:00:00,00";')


#: 新浪 K 线回的是 JS 对象字面量（键不带引号），直接 json.loads 会报错。
_SINA_KLINE_JS = ('[{day:"2026-07-30",open:"1330.000",high:"1348.000",'
                  'low:"1325.000",close:"1340.000",volume:"2750000"},'
                  '{day:"2026-07-31",open:"1355.000",high:"1358.000",'
                  'low:"1345.000",close:"1350.600",volume:"2961400"}]')


def _netease_quote_text(nc: str) -> str:
    """JSONP 外壳 + 小数形式的 percent + 名为 turnover 实为成交额的字段。"""
    return ('_ntes_quote_callback({"%s":{"code":"%s","percent":-0.00837,'
            '"high":1358.0,"low":1345.0,"open":1355.0,"price":1350.6,'
            '"yestclose":1362.0,"updown":-11.4,"volume":2961400,'
            '"turnover":401580000,"name":"贵州茅台"}});' % (nc, nc))


#: 凤凰 record 行：[日期, 开, **高**, **收**, 低, 量]——全链路唯一的异类。
#: 按东财/腾讯的开/收/高/低 去读，收盘会变成 1358、最高会变成 1350.6，
#: 得出「最高 < 收盘」这种不可能的 K 线，而数值都在合理区间里、肉眼看不出来。
_IFENG_RECORD = [
    ["2026-07-30", "1330.00", "1348.00", "1340.00", "1325.00", "27500", "8.00", "0.60"],
    ["2026-07-31", "1355.00", "1358.00", "1350.60", "1345.00", "29614", "-11.40", "-0.84"],
]


class _MockSources:
    """五家源的固定响应（不联网）。fail 里的键 = 「这家这个接口挂了」。

    降级链的真正风险不在单家能不能解析，而在「前面几家挂了之后链还能不能走到底」，
    所以这个假抓取器按接口粒度注入故障，而不是整家一起开关。
    同时记下每次请求的编码与 Referer——新浪缺 Referer 会 403、腾讯不按 GBK 解会乱码，
    这两项在真网络下才暴露，离线只能验「有没有传对」。
    """

    def __init__(self, fail=()):
        self.fail = set(fail)
        self.stats = {"requests": 0, "errors": 0, "cache_hits": 0}
        self.seen: List[tuple] = []      # (接口键, encoding, Referer)

    @staticmethod
    def _key(url: str) -> str:
        u = str(url)
        if "push2his" in u:
            return "em_kline"
        if "push2.eastmoney" in u or "push2delay" in u:
            return "em_quote"
        if "qt.gtimg" in u:
            return "tencent_quote"
        if "ifzq.gtimg" in u:
            return "tencent_kline"
        if "hq.sinajs" in u:
            return "sina_quote"
        if "money.finance.sina" in u:
            return "sina_kline"
        if "126.net" in u:
            return "netease_quote"
        if "finance.ifeng" in u:
            return "ifeng_kline"
        return "unknown"

    def _serve(self, url, encoding=None, extra_headers=None) -> str:
        key = self._key(url)
        self.stats["requests"] += 1
        self.seen.append((key, encoding, (extra_headers or {}).get("Referer")))
        if key in self.fail:
            self.stats["errors"] += 1
            raise MarketError(f"{key} 不可用（自测注入）")
        return key

    def get_text(self, url, params=None, host_pool=None, encoding=None,
                 extra_headers=None):
        key = self._serve(url, encoding, extra_headers)
        if key == "tencent_quote":
            return _tencent_quote_text(str(url).split("q=")[-1])
        if key == "sina_quote":
            return _sina_quote_text(str(url).split("list=")[-1])
        if key == "sina_kline":
            return _SINA_KLINE_JS
        if key == "netease_quote":
            return _netease_quote_text(str(url).rsplit("/", 1)[-1])
        raise MarketError(f"未定义的文本接口: {url}")

    def get_json(self, url, params, host_pool=None):
        key = self._serve(url)
        if key == "em_quote":
            if str(params.get("fields")) == "f43,f170":     # 指数点位专用字段
                return {"data": {"f43": 3832.26, "f170": 0.72}}
            return {"data": dict(_EM_QUOTE_RAW)}
        if key == "em_kline":
            if "000001" in str(params.get("secid")):
                return {"data": {"klines": [f"2026-07-{i + 1:02d},3790,3800,3810,3780,1,2"
                                            for i in range(20)]}}
            return {"data": {"klines": [
                "2026-07-30,1320.00,1340.00,1348.00,1325.00,27500,368000000",
                "2026-07-31,1355.00,1350.60,1358.00,1345.00,29614,401580000"]}}
        if key == "tencent_kline":
            symbol = str(url).split("param=")[-1].split(",")[0]
            if "000001" in symbol:
                rows = [[f"2026-07-{i + 1:02d}", "3790", "3800", "3810", "3780", "1"]
                        for i in range(20)]
            else:
                rows = [["2026-07-30", "1320.00", "1340.00", "1348.00", "1325.00", "27500"],
                        ["2026-07-31", "1355.00", "1350.60", "1358.00", "1345.00", "29614"]]
            return {"data": {symbol: {"qfqday": rows}}}
        if key == "ifeng_kline":
            return {"record": [list(r) for r in _IFENG_RECORD]}
        raise MarketError(f"未定义的 JSON 接口: {url}")


class _FlakyChainTransport:
    """真抓取器 + 按域名注入故障：alive 里的域名回真数据，其余一律抛连接异常。

    _MockSources 是把整个抓取器换掉的，验不到抓取层自己的提示；这里保留真 Fetcher，
    只把最底层的 _do_get 换掉，于是重试 / 退避 / 提示节流全是真的。
    """

    def __init__(self, cfg: Config, alive: tuple = ()):
        self.alive = alive
        self.f = Fetcher(cfg)
        self.f.delay_base = self.f.delay_spread = self.f.delay_after_error = 0.0
        self.f.retry_notice_gap = 0.0   # 关掉时间节流：逐次刷屏若还在，必然现形
        self.f.show_progress = True     # 真抓取器默认就是开的
        self.tries: List[str] = []
        self.f._do_get = self._get  # type: ignore[assignment]

    def _get(self, full_url, encoding=None, extra_headers=None):
        self.tries.append(full_url)
        if not any(k in full_url for k in self.alive):
            raise OSError("Remote end closed connection without response")
        return _tencent_quote_text(str(full_url).split("q=")[-1])


def check_providers(t: Suite, cfg: Config) -> None:
    """五源降级链：字段映射、单位换算、部分能力跳过与降级顺序。

    多接几家源的风险不是「取不到数」而是「取到错数」：各家单位不同（腾讯额记万元、
    新浪量记股、网易涨幅记小数）、凤凰 K 线还把高低与收盘排成开/高/收/低。
    这类错位不报错、数值也都在合理区间里，只会把市值/ATR/乖离静静算糊。
    所以四家报价源用同一天的茅台行情喂进去，要求换算后落到同一口径。
    """
    from .data.providers import build_provider, index_double_route
    from .data.providers.netease import netease_code

    t.head("数据层 · 五源降级链")
    ALL = ["tencent", "sina", "eastmoney", "netease", "ifeng"]
    # 生产默认已改成腾讯优先；下面几段验的是「主源挂了怎么接」的链机制，
    # 用东财排头更好观察降级，与配置默认顺序无关。
    EM_FIRST = ["eastmoney", "tencent", "sina", "netease", "ifeng"]

    # ---- 默认就该全开：只包东财一家的降级链等于没有降级
    t.eq("默认源列表全开五家",
         list(config_store.DEFAULTS["market"]["data_sources"]), ALL)
    solo = build_provider(cfg, _MockSources())
    t.eq("默认配置组出五家链", [p.name for p in solo.providers], ALL)
    t.eq("同一源重试次数已削到 2", config_store.DEFAULTS["market"]["retries"], 2)

    # ---- 四家报价源各自解析同一支票，换算后必须对齐
    quotes = {}
    for src in ("eastmoney", "tencent", "sina", "netease"):
        quotes[src] = build_provider(cfg, _MockSources(), [src]).fetch_quote("600519")

    q = quotes["tencent"]
    t.eq("腾讯报价 · 名称与现价", (q["name"], q["price"]), ("贵州茅台", _MT_PRICE))
    t.eq("腾讯报价 · 成交额万→亿", q["amount_yi"], _MT_AMOUNT_YI, tol=1e-6)
    t.eq("腾讯报价 · 总市值/流通市值不取反",
         (q["cap_yi"], q["float_cap_yi"]), (16965.0, 16960.0))
    t.eq("腾讯报价 · 量比/换手率", (q["vol_ratio"], q["turnover"]), (0.91, 0.24))
    t.ok("腾讯报价 · 市净率没冒充流通市值", q["float_cap_yi"] > 100,
         f"float_cap_yi={q['float_cap_yi']}")

    q = quotes["sina"]
    t.eq("新浪报价 · 成交量股→手", q["volume"], _MT_VOL_HANDS, tol=1e-6)
    t.eq("新浪报价 · 成交额元→亿", q["amount_yi"], _MT_AMOUNT_YI, tol=1e-6)
    t.eq("新浪报价 · 涨幅按昨收算出", q["chg_pct"], _MT_CHG_PCT, tol=1e-3)
    t.ok("新浪缺的字段宁缺勿造",
         q["vol_ratio"] is None and q["turnover"] is None and q["cap_yi"] is None)

    t.eq("网易代码前缀 · 沪 0 / 深 1",
         (netease_code("sh", "600519"), netease_code("sz", "000001")),
         ("0600519", "1000001"))
    q = quotes["netease"]
    t.eq("网易报价 · 成交量股→手", q["volume"], _MT_VOL_HANDS, tol=1e-6)
    t.eq("网易报价 · turnover 是额不是换手率",
         (q["amount_yi"], q["turnover"]), (_MT_AMOUNT_YI, None))
    t.eq("网易报价 · percent 小数×100", q["chg_pct"], _MT_CHG_PCT, tol=1e-6)

    t.ok("四家报价现价一致",
         all(abs(v["price"] - _MT_PRICE) < 1e-6 for v in quotes.values()),
         str({k: v["price"] for k, v in quotes.items()}))
    t.ok("四家报价成交量同单位（手）",
         all(abs(v["volume"] - _MT_VOL_HANDS) < 1e-6 for v in quotes.values()),
         str({k: v["volume"] for k, v in quotes.items()}))
    t.ok("四家报价成交额同单位（亿）",
         all(abs(v["amount_yi"] - _MT_AMOUNT_YI) < 1e-6 for v in quotes.values()),
         str({k: v["amount_yi"] for k, v in quotes.items()}))

    # ---- K 线：凤凰的开/高/收/低 异序是最容易错且最隐蔽的一处
    kl = build_provider(cfg, _MockSources(), ["ifeng"]).fetch_klines("600519", limit=30)
    last = kl[-1]
    t.eq("凤凰 K 线 · 开/高/收/低 映射正确",
         (last["open"], last["high"], last["close"], last["low"]),
         (1355.00, 1358.00, 1350.60, 1345.00))
    t.ok("凤凰 K 线 · 最高 ≥ 收盘 ≥ 最低（错位时必破）",
         last["high"] >= last["close"] >= last["low"], str(last))
    t.eq("凤凰 K 线 · 日期升序、新的在后", last["date"], "2026-07-31")

    kl = build_provider(cfg, _MockSources(), ["sina"]).fetch_klines("600519", limit=30)
    t.eq("新浪 K 线 · JS 裸键字面量能解", len(kl), 2)
    t.eq("新浪 K 线 · 收盘与成交量（股→手）",
         (kl[-1]["close"], kl[-1]["volume"]), (1350.60, _MT_VOL_HANDS))
    kl_tx = build_provider(cfg, _MockSources(), ["tencent"]).fetch_klines("600519", limit=30)
    t.eq("腾讯 K 线 · 与东财同序（开/收/高/低）",
         (kl_tx[-1]["open"], kl_tx[-1]["close"], kl_tx[-1]["high"], kl_tx[-1]["low"]),
         (1355.00, 1350.60, 1358.00, 1345.00))

    # ---- 编码与 Referer：传错了在真网络下是乱码与 403，离线只能验有没传
    mock = _MockSources()
    build_provider(cfg, mock, ["tencent"]).fetch_quote("600519")
    t.eq("腾讯请求声明 GBK", [e for k, e, _ in mock.seen if k == "tencent_quote"], ["gbk"])
    mock = _MockSources()
    build_provider(cfg, mock, ["sina"]).fetch_quote("600519")
    _, enc, ref = mock.seen[0]
    t.eq("新浪请求声明 GB2312", enc, "gb2312")
    t.eq("新浪请求带 Referer（缺了 403）", ref, "https://finance.sina.com.cn")

    # ---- 降级：东财+腾讯挂了，报价要能走到新浪
    mock = _MockSources(fail=("em_quote", "em_kline", "tencent_quote"))
    chain = build_provider(cfg, mock, ALL)
    got = chain.fetch_quote("600519")
    t.eq("报价降级到第三级（新浪）", chain.last_source.get("quote"), "sina")
    t.eq("降级后报价仍是正确的那支票", (got["code"], got["price"]), ("600519", _MT_PRICE))
    t.eq("供数源已标记进拓取器统计", mock.stats.get("source_used"), "sina")

    # ---- 降级到第四级：网易只有报价，凤凰没报价应被静默跳过
    mock = _MockSources(fail=("em_quote", "tencent_quote", "sina_quote"))
    chain = build_provider(cfg, mock, ALL)
    got = chain.fetch_quote("600519")
    t.eq("报价降级到第四级（网易）", chain.last_source.get("quote"), "netease")
    t.eq("网易供的数也是正确的那支票", got["code"], "600519")
    ifeng = [p for p in chain.providers if p.name == "ifeng"][0]
    t.eq("凤凰无报价能力→不计失败", (ifeng.stats["skipped"], ifeng.stats["failed"]), (0, 0))

    # ---- K 线降级：三家挂了轮到凤凰，而网易（无 K 线）静默跳过
    mock = _MockSources(fail=("em_kline", "tencent_kline", "sina_kline"))
    chain = build_provider(cfg, mock, ALL)
    kl = chain.fetch_klines("600519", limit=30)
    t.eq("K 线降级到第四级（凤凰）", chain.last_source.get("klines"), "ifeng")
    t.eq("凤凰供的 K 线收盘没错位", kl[-1]["close"], 1350.60, tol=1e-6)
    nete = [p for p in chain.providers if p.name == "netease"][0]
    t.eq("网易无 K 线能力→计入跳过、不计失败",
         (nete.stats["skipped"], nete.stats["failed"]), (1, 0))
    t.eq("三家真失败才计失败", chain.stats["failed"], 3)

    # ---- 全部挂掉：错误汇总只列真失败的源，不拿「没这个能力」凑数
    mock = _MockSources(fail=("em_quote", "tencent_quote", "sina_quote", "netease_quote"))
    chain = build_provider(cfg, mock, ALL)
    try:
        chain.fetch_quote("600519")
        msg = ""
        t.ok("全部挂掉时报错", False)
    except MarketError as exc:
        msg = str(exc)
        t.ok("全部挂掉时报错", True)
    t.ok("错误汇总列齐四家真失败",
         all(s in msg for s in ("eastmoney", "tencent", "sina", "netease")), msg)
    t.ok("不把「凤凰没报价」当成失败", "ifeng" not in msg, msg)

    # ---- 指数两路取源：报价挂了还能拿 K 线兑出点位
    def _boom():
        raise MarketError("指数报价挂了")

    snap = index_double_route(_boom, lambda: [{"close": 3800.0}] * 19 + [{"close": 3832.26}])
    t.eq("指数两路 · 报价挂了用收盘兑点位", snap["point"], 3832.26, tol=1e-6)
    t.ok("指数两路 · MA20 与点位同量级",
         abs(snap["point"] - snap["ma20"]) / snap["ma20"] < 0.5, str(snap))
    try:
        index_double_route(_boom, _boom)
        t.ok("指数两路 · 两路都挂才算真失败", False)
    except MarketError:
        t.ok("指数两路 · 两路都挂才算真失败", True)

    mock = _MockSources(fail=("em_quote",))
    chain = build_provider(cfg, mock, EM_FIRST)
    snap = chain.fetch_index_snapshot()
    t.eq("指数 · 内部兑得出数就不降级", chain.last_source.get("index_snapshot"), "eastmoney")
    t.eq("指数 · K 线兑出的点位", snap["point"], 3800.0, tol=1e-6)

    mock = _MockSources(fail=("em_quote", "em_kline"))
    chain = build_provider(cfg, mock, ALL)
    snap = chain.fetch_index_snapshot()
    t.eq("指数 · 东财两路全挂才降级到腾讯",
         chain.last_source.get("index_snapshot"), "tencent")
    t.eq("指数 · 腾讯点位不被缩放", snap["point"], 3832.26, tol=1e-6)
    t.eq("指数 · 腾讯 MA20", snap["ma20"], 3800.0, tol=1e-6)
    t.ok("指数 · 3832 > MA20 3800 → 在上方", snap["ma20_above"] is True)
    nete = [p for p in chain.providers if p.name == "netease"][0]
    t.eq("指数 · 无指数能力的源不计失败", nete.stats["failed"], 0)

    # ---- 每家每方法的超时：备源读自己的配置，不沿主源的 8s
    chain = build_provider(cfg, _MockSources(), ALL)
    by_name = {p.name: p for p in chain.providers}
    t.eq("腾讯报价超时读配置", by_name["tencent"].timeout_for("quote"), 4.0)
    t.eq("凤凰 K 线超时读配置", by_name["ifeng"].timeout_for("klines"), 5.0)
    t.eq("index_snapshot 映到 index 配置项",
         by_name["eastmoney"].timeout_for("index_snapshot"), 8.0)
    t.ok("没配置的方法回落全局超时",
         by_name["ifeng"].timeout_for("quote") == float(cfg.get("market.timeout")),
         f"got={by_name['ifeng'].timeout_for('quote')}")
    t.ok("降级摘要能说出谁供的数", "数据源" in chain.source_line(),
         chain.source_line())

    # ---- 命中统计：降级链到底有没接上，收尾要能一行说清
    mock = _MockSources(fail=("em_quote",))
    chain = build_provider(cfg, mock, EM_FIRST)
    chain.fetch_quote("600519")
    chain.fetch_klines("600519")
    t.eq("源命中计数分源统计", dict(chain.source_hit_count),
         {"tencent": 1, "eastmoney": 1})
    line = chain.provider_stats_line()
    t.ok("命中摘要报得出主备源各自供了多少",
         "东财 1" in line and "腾讯 1" in line, line)

    # ---- 切源提示：用户看到「改用腾讯」比看到「网络抖动」有信心
    mock = _MockSources(fail=("em_quote",))
    mock.show_progress = True                       # 真抓取器默认就是开的
    chain = build_provider(cfg, mock, EM_FIRST)
    buf = io_mod.StringIO()
    with contextlib.redirect_stdout(buf):
        chain.fetch_quote("600519")
    notice = buf.getvalue()
    t.ok("切源时报「谁挂了、改用谁」",
         "东财" in notice and "改用 腾讯" in notice, notice.strip() or "（无输出）")
    t.ok("切源提示不再叫「网络抖动」", "网络抖动" not in notice, notice)

    # 没能力的下家不能拿来充数：网易没 K 线，报「改用网易」是骗人
    mock = _MockSources(fail=("em_kline", "tencent_kline"))
    mock.show_progress = True
    chain = build_provider(cfg, mock, ALL)
    buf = io_mod.StringIO()
    with contextlib.redirect_stdout(buf):
        chain.fetch_klines("600519")
    notice = buf.getvalue()
    t.ok("下家只数真有这个能力的源",
         "网易" not in notice and "改用 新浪" in notice, notice)

    # 同一家源连挂多条记录（回填/扫描几十条 K 线）：切源提示只报第一次，不逐条刷
    mock = _MockSources(fail=("em_kline",))
    mock.show_progress = True
    chain = build_provider(cfg, mock, EM_FIRST)
    buf = io_mod.StringIO()
    with contextlib.redirect_stdout(buf):
        chain.fetch_klines("600519")
        chain.fetch_klines("600519")
    notice = buf.getvalue()
    t.eq("同一源连挂只报一次「改用谁」", notice.count("改用 腾讯"), 1)

    # ---- 会话熔断：东财 K 线整池挂掉后，后续 K 线直接问腾讯，不再每条白等重试
    mock = _MockSources(fail=("em_kline",))
    mock.show_progress = True
    chain = build_provider(cfg, mock, ALL)
    chain.fetch_klines("600519")          # 第一次：东财挂 → 腾讯接手
    em_kline_calls = sum(1 for k, _, _ in mock.seen if k == "em_kline")
    chain.fetch_klines("600519")          # 第二次：应跳过东财
    t.ok("熔断后不再重复打东财 K 线",
         sum(1 for k, _, _ in mock.seen if k == "em_kline") == em_kline_calls,
         f"seen={mock.seen}")
    t.eq("两次都由腾讯供数", chain.source_hit_count.get("tencent"), 2)

    # ---- 抓取层的「网络抖动」只在重试全部用尽时兜底一句：逐次重试都报是无信息
    # 重复（上层紧接着就说清了「谁挂了、改用谁」）。用户抄回来的日志里连刷 5 条
    # 「网络抖动，正在重试」就是这么来的，所以节流关掉也不得超过一条。
    tr = _FlakyChainTransport(cfg, alive=("qt.gtimg",))    # 东财全挂，腾讯接手
    chain = build_provider(cfg, tr.f, EM_FIRST)
    buf = io_mod.StringIO()
    with contextlib.redirect_stdout(buf):
        q = chain.fetch_quote("600519")
    notice = buf.getvalue()
    t.eq("抖动提示不逐次刷屏（整轮最多一条）", notice.count("网络抖动"), 1)
    t.ok("兜底提示带上域名与尝试次数",
         "eastmoney.com" in notice and "即将切换" in notice, notice.strip() or "（无输出）")
    t.ok("抖完仍由腾讯供上数",
         q["price"] == _MT_PRICE and chain.last_source.get("quote") == "tencent",
         str(chain.last_source))
    t.ok("兜底前确实经历了多次重试", len(tr.tries) > 1, f"tries={len(tr.tries)}")

    # 全部源都彻底挂掉时反过来不能全哑：它是单源 / 无可降级场景里唯一的用户反馈
    tr_dead = _FlakyChainTransport(cfg)
    chain = build_provider(cfg, tr_dead.f, ALL)
    buf = io_mod.StringIO()
    with contextlib.redirect_stdout(buf):
        try:
            chain.fetch_quote("600519")
            t.ok("全源全挂时报错", False)
        except MarketError:
            t.ok("全源全挂时报错", True)
    notice = buf.getvalue()
    t.ok("全源全挂仍至少兜底报一声", notice.count("网络抖动") >= 1,
         notice.strip() or "（无输出）")

    # ---- Market 门面确实走降级链（而不是自己直连东财）
    mock = _MockSources(fail=("em_quote", "em_kline"))
    mkt = Market(cfg, fetcher=mock, provider=build_provider(cfg, mock, ALL))
    mq = mkt.get_quote("600519")
    t.eq("Market.get_quote 走降级链", (mq["code"], mq["price"]), ("600519", _MT_PRICE))
    t.eq("Market.get_klines 走降级链", mkt.get_klines("600519")[-1]["close"],
         1350.60, tol=1e-6)
    t.eq("两项都由腾讯接手", mkt.provider.last_source.get("quote"), "tencent")

    # ---- 指数报价通、东财 K 线挂：get_index 跨源走 K 线降级链补 MA20
    mock = _MockSources(fail=("em_kline",))
    mkt = Market(cfg, fetcher=mock, provider=build_provider(cfg, mock, EM_FIRST))
    idx = mkt.get_index()
    t.eq("指数 · 报价通 K 线挂仍不整包降级",
         mkt.provider.last_source.get("index_snapshot"), "eastmoney")
    t.eq("指数 · 跨源 K 线补 MA20", idx["ma20"], 3800.0, tol=1e-6)
    t.ok("指数 · 3832 > MA20 3800 → 在上方", idx["ma20_above"] is True)
    t.eq("指数 · MA20 由腾讯 K 线补", mkt.provider.last_source.get("klines"), "tencent")

    # ---- _has_data 按 method 判有效性：半成品响应不能被当成命中
    from .data.providers.base import ChainedProvider, IDataProvider, _has_data
    t.ok("_has_data quote · 半成品无 price 判无数据",
         not _has_data({"code": "600519"}, "quote"))
    t.ok("_has_data quote · price>0 才算有数据",
         _has_data({"code": "600519", "price": _MT_PRICE}, "quote")
         and not _has_data({"code": "600519", "price": 0}, "quote"))
    t.ok("_has_data klines · 首元素 close>0 才算有",
         _has_data([{"close": 10.0}], "klines")
         and not _has_data([{"close": 0}], "klines") and not _has_data([], "klines"))
    t.ok("_has_data index · 需 point>0（指数的价位字段是 point）",
         _has_data({"point": 3200.0}, "index_snapshot")
         and not _has_data({"point": 0}, "index_snapshot"))

    class _HalfQuote(IDataProvider):
        name = "half"

        def fetch_quote(self, code: str) -> dict:
            return {"code": code}          # 半成品：非空 dict、无 error、却缺 price

    class _GoodQuote(IDataProvider):
        name = "good"

        def fetch_quote(self, code: str) -> dict:
            return {"code": code, "price": _MT_PRICE}

    chain = ChainedProvider([_HalfQuote(cfg, None), _GoodQuote(cfg, None)], cfg=cfg)
    got = chain.fetch_quote("600519")
    t.eq("半成品响应触发继续降级到下家", chain.last_source.get("quote"), "good")
    t.eq("降级后拿到有效价格", got.get("price"), _MT_PRICE)

    # ---- 网易 JSONP 空对象：fetch_quote 应 raise MarketError（而非 AttributeError），
    #      降级链应能捕获并 fallback 到下家
    from .data.providers.netease import NeteaseProvider

    class _EmptyNeteaseFetcher:
        def get_text(self, url, *a, **k):
            return "_ntes_quote_callback({});"     # 剥完外壳是空对象

    ne_empty = NeteaseProvider(cfg, _EmptyNeteaseFetcher())
    try:
        ne_empty.fetch_quote("600519")
        t.ok("网易空响应 raise MarketError", False)
    except MarketError:
        t.ok("网易空响应 raise MarketError", True)
    except AttributeError:
        t.ok("网易空响应 raise MarketError", False, "误抛 AttributeError")
    chain = ChainedProvider([NeteaseProvider(cfg, _EmptyNeteaseFetcher()),
                             _GoodQuote(cfg, None)], cfg=cfg)
    got = chain.fetch_quote("600519")
    t.eq("网易空响应后降级到下家", chain.last_source.get("quote"), "good")

    # ---- 零请求零命中的源摘要为空串（不打“网络请求 0 次”废话行）
    mock = _MockSources()                          # requests=0 / errors=0 / 无命中
    chain = build_provider(cfg, mock, ALL)
    t.eq("零请求零命中的源摘要为空串", chain.provider_stats_line(), "")

    # ---- 并行对冲：健康时只发一份；主源本会话失手后才并行问备源
    def _seen_keys(m):
        return [k for k, _, _ in m.seen]

    mock = _MockSources()
    chain = build_provider(cfg, mock, ALL)
    chain.fetch_quote("600519")
    t.eq("健康时报价只发一份（不对冲）", _seen_keys(mock).count("tencent_quote"), 1)
    t.ok("健康时不会白白多问备源", "em_quote" not in _seen_keys(mock), str(mock.seen))
    t.ok("健康时没有疑犯源", not chain._suspect, str(chain._suspect))

    mock = _MockSources(fail=("tencent_quote",))
    chain = build_provider(cfg, mock, ALL)
    chain.fetch_quote("600519")
    t.ok("主源失手记入疑犯", ("tencent", "quote") in chain._suspect, str(chain._suspect))
    t.ok("对冲方法先不熔断（下次还能并行试）",
         ("tencent", "quote") not in chain._circuit_open, str(chain._circuit_open))
    t.eq("首轮仍按链顺序降级", chain.last_source.get("quote"), "sina")

    mock.seen.clear()
    got = chain.fetch_quote("600519")
    keys = _seen_keys(mock)
    t.ok("失手后的下一次并行问主备两家",
         "tencent_quote" in keys and "em_quote" in keys, str(keys))
    t.eq("对冲时备源先回有效数据就用备源", chain.last_source.get("quote"), "eastmoney")
    t.eq("对冲结果仍正确", (got["code"], got["price"]), ("600519", _MT_PRICE))
    t.ok("备源成功不留疑犯", ("eastmoney", "quote") not in chain._suspect)

    class _P(IDataProvider):
        def __init__(self, name, delay, price=1.0, fail=False):
            super().__init__(None, None)
            self.name = name
            self._delay = delay
            self._price = price
            self._fail = fail
            self.calls = 0

        def fetch_quote(self, code):
            self.calls += 1
            import time as _time
            _time.sleep(self._delay)
            if self._fail:
                raise MarketError(f"{self.name} 挂（自测）")
            return {"code": code, "price": self._price}

    p_fast, p_back = _P("tencent", 0.05, 10.0), _P("eastmoney", 0.0, 20.0)
    chain = ChainedProvider([p_fast, p_back], cfg=cfg)
    chain._suspect.add(("tencent", "quote"))
    got = chain.fetch_quote("600519")
    t.eq("宽限期内主源先回→仍用主源", got["price"], 10.0)
    t.eq("主源按时回就不惊动备源", p_back.calls, 0)

    p_bad, p_good = _P("tencent", 0.0, 10.0, fail=True), _P("eastmoney", 0.05, 20.0)
    chain = ChainedProvider([p_bad, p_good], cfg=cfg)
    chain._suspect.add(("tencent", "quote"))
    got = chain.fetch_quote("600519")
    t.eq("主源失败时备源顶上", got["price"], 20.0)
    t.ok("主源失败仍留在疑犯（下轮继续对冲）",
         ("tencent", "quote") in chain._suspect, str(chain._suspect))

    chain = ChainedProvider([_P("tencent", 0.0, 10.0, fail=True),
                             _P("eastmoney", 0.0, 20.0, fail=True)], cfg=cfg)
    chain._suspect.add(("tencent", "quote"))
    try:
        chain.fetch_quote("600519")
        t.ok("对冲两家都挂→报错", False)
    except MarketError as exc:
        t.ok("对冲两家都挂→报错", True)
        t.ok("错误汇总列齐两家",
             "tencent" in str(exc) and "eastmoney" in str(exc), str(exc))

    # 关掉对冲：回到「失败即熔断」的老行为，不再每轮多发一份
    cfg_off = Config({"market": {"hedge_enabled": False}})
    p_off1, p_off2 = _P("tencent", 0.0, 10.0, fail=True), _P("eastmoney", 0.0, 20.0)
    chain = ChainedProvider([p_off1, p_off2], cfg=cfg_off)
    chain.fetch_quote("600519")
    t.ok("关掉对冲→失败即熔断", ("tencent", "quote") in chain._circuit_open)
    chain.fetch_quote("600519")
    t.eq("关掉对冲→熔断后不再问主源", p_off1.calls, 1)

    # ---- 代理故障不是源的锅：不熔断、不标疑犯，代理一恢复下一轮仍先问它
    class _ProxyDown(_P):
        def fetch_quote(self, code):
            self.calls += 1
            raise MarketError("ProxyError: Unable to connect to proxy "
                              "HTTPConnection(host='127.0.0.1', port=7897)")

    p_proxy, p_backup = _ProxyDown("tencent", 0.0), _P("eastmoney", 0.0, 20.0)
    chain = ChainedProvider([p_proxy, p_backup], cfg=cfg)
    got = chain.fetch_quote("600519")
    t.eq("代理故障时照常降级到下家", got["price"], 20.0)
    t.ok("代理故障不熔断源", ("tencent", "quote") not in chain._circuit_open,
         str(chain._circuit_open))
    t.ok("代理故障不标疑犯（不会触发无谓对冲）", not chain._suspect, str(chain._suspect))
    chain.fetch_quote("600519")
    t.eq("代理恢复前仍会先试主源（没被冷却）", p_proxy.calls, 2)

    # ---- 抓取器超时/重试作用域是线程本地的：并行对冲两条分支互不踩踏
    f = Fetcher(cfg)
    seen: list = []
    with f.with_timeout(1.5):
        seen.append(f.effective_timeout)
        th = threading.Thread(target=lambda: seen.append(f.effective_timeout))
        th.start()
        th.join()
    t.eq("作用域内本线程看到临时超时", seen[0], 1.5)
    t.eq("另一线程看不到本线程的超时覆盖", seen[1], f.timeout)
    t.eq("作用域结束还原", f.effective_timeout, f.timeout)


def check_sentiment(t: Suite, cfg: Config, mk: FakeMarket) -> dict:
    t.head("道 · 情绪评分（§4.2 表逐项复算）")
    t.eq("天气采集单路超时默认45s", float(cfg.get("sentiment.fetch_timeout_sec", 45)), 45.0)
    raw = {"index": mk.get_index(), "sectors": mk.get_sector_ranking(),
           "breadth": mk.get_breadth(), "limit_up": mk.get_limit_up_stats()}
    scored = sent_mod.compute_score(raw, cfg)

    # 按规格表独立重算：基准 50
    expect = 50.0
    expect += 8      # 涨跌比 66.7% ≥55%
    expect += 6      # 最高连板 5 ≥5
    expect += 12     # 上证在 MA20 上方
    expect += 8      # 上证 +0.85% ≥ +0.5%
    expect += 15 if len([s for s in SECTORS if s["chg"] >= 3.0]) >= 8 else 8   # 热点 5 个 ≥4
    avg5 = sum(s["chg"] for s in mk.get_sector_ranking()[:5]) / 5.0
    expect += -8 if avg5 >= 6 else (5 if 2 <= avg5 <= 5 else 0)
    t.eq("情绪总分", scored["score"], round(min(expect, 100.0), 1), tol=0.05)
    t.eq("涨跌比", round(scored["advance_ratio"], 4), round(3000 / 4500, 4), tol=1e-4)
    t.eq("前5板块均涨", round(scored["sector_summary"]["avg5"], 2), round(avg5, 2), tol=0.01)
    t.eq("热点板块数", scored["sector_summary"]["hot_n"],
         len([s for s in SECTORS if s["chg"] >= 3.0]))

    # 走真实门面（并行采集 + 评分 + 分类），拿到下游各模块实际消费的天气快照
    sent = sent_mod.get_sentiment(mk, cfg, force=True)
    t.eq("门面原始分 = 评分层输出", sent["raw_score"], scored["score"], tol=0.05)
    t.ok("周期/姿态", sent["cycle"] in (sent_mod.CYCLE_MAIN, sent_mod.CYCLE_CLIMAX)
         and sent["stance"] == sent_mod.STANCE_ATTACK,
         f"{sent['cycle']} / {sent['stance']} 乘数 ×{sent['base_pos_mult']}")
    t.ok("进攻姿态允许新开", bool(sent.get("allow_new")))
    t.ok("天气快照带大盘子结构（9分共振②要用）",
         (sent.get("index") or {}).get("chg_pct") is not None
         and "ma20_above" in (sent.get("index") or {}),
         f"index={sent.get('index')}")

    # §4.5 冰点降仓：最高连板 ≤3 且 涨跌比 <35% → 强制 ×0.25
    ice_raw = {"index": {"point": 3000.0, "chg_pct": -1.2, "ma20": 3150.0, "ma20_above": False},
               "sectors": [{"bk": "BKX", "name": "普跌", "chg": 0.4, "rank": 1,
                            "up_n": 1, "down_n": 50}],
               "breadth": {"advance_ratio": 0.30, "rising": 900, "falling": 2100},
               "limit_up": {"max_boards": 3, "limit_up_count": 6}}
    ice = sent_mod.classify(sent_mod.compute_score(ice_raw, cfg), cfg)
    t.eq("冰点降仓乘数", ice["base_pos_mult"], 0.25)
    t.eq("冰点周期", ice["cycle"], sent_mod.CYCLE_ICE)
    t.ok("冰点禁止新开", not ice.get("allow_new"), f"姿态 {ice['stance']}")

    # kline 单独挂：点位（quote）到手但 MA20（kline）取不到时，指数不该整块丢，
    # 且「不知道 MA20」不能被当成「在 MA20 下方」编出退潮（周期该照分走主升/发酵）。
    gap_raw = {"index": {"point": 3800.0, "chg_pct": -0.6, "ma20": None, "ma20_above": False},
               "sectors": [{"bk": f"BK{i}", "name": f"热{i}", "chg": 5.0, "rank": i,
                            "up_n": 30, "down_n": 2} for i in range(1, 8)],
               "breadth": {"advance_ratio": 0.74, "rising": 3800, "falling": 1300},
               "limit_up": {"max_boards": 6, "limit_up_count": 75}}
    gap_scored = sent_mod.compute_score(gap_raw, cfg)
    gap = sent_mod.classify(gap_scored, cfg)
    t.ok("kline 缺失时保留指数点位", (gap_scored.get("index") or {}).get("point") == 3800.0)
    t.ok("MA20 未知标为不知", gap["ma20_known"] is False)
    t.ok("MA20 未知不谎报退潮", gap["cycle"] != sent_mod.CYCLE_EBB, f"cycle={gap['cycle']}")
    t.ok("MA20 未知落防守", gap["stance"] == sent_mod.STANCE_DEFEND, f"stance={gap['stance']}")
    t.ok("MA20 未知仍允许新开", bool(gap.get("allow_new")))
    t.eq("防守+允许新开 文案", sent_mod.allow_new_label(
        {"allow_new": True, "stance": sent_mod.STANCE_DEFEND}),
        "未硬禁（防守缩手）")
    t.eq("进攻+允许新开 文案", sent_mod.allow_new_label(
        {"allow_new": True, "stance": sent_mod.STANCE_ATTACK}),
        "未硬禁")
    t.eq("禁止新开 文案", sent_mod.allow_new_label(
        {"allow_new": False, "stance": sent_mod.STANCE_EMPTY}),
        "禁止")

    # MA20 下方（已知）不再单独触发防守：位置已由共振「大盘趋势」维扣分表达，
    # 这里不再对同一信号罚第二遍（否则弱势市数学上无人能过）。
    below_raw = {"index": {"point": 3150.0, "chg_pct": 0.5, "ma20": 3200.0, "ma20_above": False},
                 "sectors": [{"bk": f"BK{i}", "name": f"热{i}", "chg": 5.0, "rank": i,
                              "up_n": 30, "down_n": 2} for i in range(1, 8)],
                 "breadth": {"advance_ratio": 0.55, "rising": 2500, "falling": 2000},
                 "limit_up": {"max_boards": 5, "limit_up_count": 60}}
    below = sent_mod.classify(sent_mod.compute_score(below_raw, cfg), cfg)
    t.eq("MA20 下方（已知）不再单独触发防守", below["stance"], sent_mod.STANCE_ATTACK,
         f"stance={below['stance']} notes={below.get('notes')}")

    # 数据缺口横幅：指数超时 + 网络失败 → 醒目汇总；无缺口 → 空串
    fetch_to = int(cfg.get("sentiment.fetch_timeout_sec", 45))
    s_gap = {"errors": [f"index: 超时 {fetch_to}s", "hard: 请求失败"], "limit_up_error": None}
    gaps = sent_mod.data_gap_summary(s_gap, "网络请求 27 次｜东财 1｜失败 9")
    t.ok("指数缺口映射为大盘指数", any(g.startswith("大盘指数: 超时") for g in gaps), str(gaps))
    t.ok("网络失败进缺口汇总", any("失败 9" in g for g in gaps), str(gaps))
    t.ok("缺口横幅醒目", "⚠️" in sent_mod.format_data_gap_banner(s_gap, "网络请求 27 次｜东财 1｜失败 9"))
    t.eq("无缺口返回空串", sent_mod.format_data_gap_banner({"errors": []}, ""), "")
    t.eq("仅 HTTP 失败、无数据缺口 → 不报警",
         sent_mod.format_data_gap_banner({"errors": []}, "网络请求 70 次｜失败 12"), "")

    # 市场天气控制台语义色：热点/情绪/涨跌比等走统一 ANSI 方案
    w = dict(sent, score=51.0, stance=sent_mod.STANCE_DEFEND,
             hot_sectors=[{"name": "教育运营及其他", "chg": 6.12, "rank": 1},
                          {"name": "卫浴电器", "chg": 4.73, "rank": 2}],
             notes=["姿态=防守：情绪分 51.0 < 55"],
             errors=[], cached=False)
    w_fmt = sent_mod.format_weather(w)
    t.ok("天气屏含 ANSI 高亮", "\033[" in w_fmt, w_fmt[:200])
    t.ok("热点板块名称+涨幅均高亮",
         "教育运营及其他" in w_fmt and "+6.12%" in w_fmt and "\033[" in w_fmt,
         w_fmt.split("热点")[-1][:120])
    hot_item = sent_mod.format_hot_sector({"name": "测试", "chg": 6.12}, "console")
    t.ok("热点涨幅走 sign_color（绿）", "\033[1;32m" in hot_item, hot_item)
    t.ok("情绪分着色随分值变化",
         sent_mod.weather_score_color(75) == utils.COLOR_PROFIT
         and sent_mod.weather_score_color(45) == utils.COLOR_WARN
         and sent_mod.weather_score_color(30) == utils.COLOR_LOSS)
    t.ok("周期/姿态语义色",
         sent_mod.weather_cycle_color(sent_mod.CYCLE_ICE) == utils.COLOR_LOSS
         and sent_mod.weather_stance_color(sent_mod.STANCE_ATTACK) == utils.COLOR_PROFIT)
    t.ok("单行天气摘要复用 format_sentiment_summary",
         "\033[" in sent_mod.format_sentiment_summary(w, style="console")
         and "51.0" in sent_mod.format_sentiment_summary(w, style="console"))
    w_ff = dict(w, fund_flow_top=[
        {"name": "电力设备", "main_net_inflow": 3431974656.0},
        {"name": "电池", "main_net_inflow": 2531912960.0},
    ])
    plain_ff = sent_mod.format_weather(w_ff, style="plain")
    t.ok("天气屏含资金流向行", "资金流向：" in plain_ff and "电力设备+34.32亿" in plain_ff, plain_ff)
    t.ok("get_sentiment 带 fund_flow_top",
         isinstance(sent.get("fund_flow_top"), list) and len(sent.get("fund_flow_top") or []) >= 1,
         str(sent.get("fund_flow_top")))
    return sent


def check_probe(t: Suite, cfg: Config) -> None:
    """采集前探活：坏源跳过、结论说清故障类型、探测开销不混进采集统计。

    真实踩坑：一次采集「网络请求 24 次｜失败 24」——本机 DNS 把网易/凤凰解析到保留
    网段、Python 的 CA 库又是空的，主流程却仍按配置顺序一家家撞重试。
    """
    import socket
    import ssl
    import time
    import urllib.error
    import urllib.parse

    from .data import health as health_mod
    from .data.fetcher import classify_error
    from .data.probe import _verdict, apply_probe, probe_and_apply, probe_providers
    from .data.providers import DEFAULT_SOURCES as ALL, build_provider

    t.head("数据层 · 采集前探活")
    # 健康表是跨进程落盘的：上一轮自测留下的冷却会让本轮探测直接跳过，
    # 这里清空并临时关闭冷却，保证探活用例独立。
    old_cooldown = cfg.get("market.health_cooldown_min", 30)
    health_mod.forget_all(cfg)
    cfg.set("market.health_cooldown_min", 0)

    # ---- 故障分类：以前一律叫「网络抖动」，用户分不清该改配置还是等网络
    t.eq("gaierror → dns",
         classify_error(socket.gaierror(8, "nodename nor servname provided"))[0], "dns")
    t.eq("URLError 包一层仍认得出 dns",
         classify_error(urllib.error.URLError(socket.gaierror(8, "nomatch")))[0], "dns")
    t.eq("MarketError 包两层仍认得出 tls",
         classify_error(MarketError(
             "请求失败(2次): x -> <urlopen error [SSL: CERTIFICATE_VERIFY_FAILED] "
             "certificate verify failed: unable to get local issuer certificate>"))[0], "tls")
    t.ok("SSLCertVerificationError 实例也归 tls",
         classify_error(ssl.SSLCertVerificationError(1, "certificate verify failed"))[0] == "tls")
    t.eq("保留网段 → dns_hijack",
         classify_error(MarketError("x -> connect to 198.10.0.5:443 refused"))[0], "dns_hijack")
    t.eq("超时 → timeout", classify_error(TimeoutError("timed out"))[0], "timeout")
    t.eq("EOF/断连 → reset",
         classify_error(OSError("EOF occurred in violation of protocol"))[0], "reset")
    t.eq("ProxyError 文案 → proxy",
         classify_error(MarketError(
             "请求失败(2次): https://x -> ProxyError: Unable to connect to proxy "
             "HTTPConnection(host='127.0.0.1', port=7897): [Errno 61] Connection refused"))[0],
         "proxy")
    t.eq("全卡在代理上 → verdict=proxy",
         _verdict({"a": {"ok": False, "kind": "proxy"},
                   "b": {"ok": False, "kind": "proxy"}}), "proxy")

    # ---- 代理端口探活：Clash 关了但 proxy_pool 还指着 7897 时，本次自动直连
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    alive_port = srv.getsockname()[1]
    gone = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    gone.bind(("127.0.0.1", 0))
    dead_port = gone.getsockname()[1]
    gone.close()          # 端口空出来但没人监听：等价于 Clash 被关掉
    try:
        cfg_dead = Config({"market": {
            "proxy_pool": [f"http://127.0.0.1:{dead_port}"],
            "proxy_probe_timeout_sec": 0.3}})
        buf = io_mod.StringIO()
        with contextlib.redirect_stdout(buf):
            f_dead = Fetcher(cfg_dead)
        t.eq("不可达代理 → 本次直连", f_dead.proxies, [])
        t.eq("被剔除的代理可查询", f_dead.proxy_down, [f"http://127.0.0.1:{dead_port}"])
        t.ok("直连回退上屏提示", "不可达" in buf.getvalue() and "直连" in buf.getvalue(),
             buf.getvalue().strip() or "（无输出）")

        cfg_alive = Config({"market": {
            "proxy_pool": [f"http://127.0.0.1:{alive_port}"],
            "proxy_probe_timeout_sec": 0.3}})
        f_alive = Fetcher(cfg_alive)
        t.eq("存活代理继续使用", f_alive.proxies, [f"http://127.0.0.1:{alive_port}"])

        cfg_noprobe = Config({"market": {
            "proxy_pool": [f"http://127.0.0.1:{dead_port}"],
            "proxy_probe_enabled": False}})
        t.eq("探活可关闭（保留原代理池）", Fetcher(cfg_noprobe).proxies,
             [f"http://127.0.0.1:{dead_port}"])
    finally:
        srv.close()

    # 请求中途代理断了：CDN 节点不该被写进死名单（代理恢复后还能用）
    f_err = Fetcher(cfg)
    f_err.delay_after_error = 0.0
    f_err.show_progress = False

    def _proxy_boom(full_url, encoding=None, extra_headers=None):
        raise OSError("Unable to connect to proxy http://127.0.0.1:7897")

    f_err._do_get = _proxy_boom  # type: ignore[assignment]
    try:
        f_err.get_json("https://push2.eastmoney.com/api/qt/stock/get",
                       {"secid": "1.000001"}, "cdn_hosts_quote")
        t.ok("代理故障下请求报错", False)
    except MarketError:
        t.ok("代理故障下请求报错", True)
    t.eq("代理故障不记坏节点", f_err._dead_hosts, set())

    # ---- 报告口径：没这个接口的源不算故障，也不该摊薄「大写不可达」的分母
    t.eq("全通 → ok", _verdict({"a": {"ok": True}, "b": {"ok": True}}), "ok")
    t.eq("一家失败 → partial",
         _verdict({"a": {"ok": True}, "b": {"ok": True},
                   "c": {"ok": False, "kind": "dns"}}), "partial")
    t.eq("无接口的源不摊薄分母",
         _verdict({"a": {"ok": True}, "b": {"ok": False, "kind": "unsupported"}}), "ok")
    t.eq("过半失败 → down",
         _verdict({"a": {"ok": False, "kind": "dns"}, "b": {"ok": False, "kind": "dns"},
                   "c": {"ok": True}}), "down")

    # ---- 假抓取器：按目标域名注入故障，探活全程不联网
    class _ProbeFetcher(Fetcher):
        def __init__(self, failures: Dict[str, str]):
            super().__init__(cfg)
            self.failures = failures
            self.show_progress = False
            self.delay_base = self.delay_spread = self.delay_after_error = 0.0
            self.probed: List[str] = []

        def _do_get(self, full_url, encoding=None, extra_headers=None):
            self.probed.append(full_url)
            host = urllib.parse.urlsplit(full_url).netloc
            kind = self.failures.get(host)
            if kind == "dns":
                raise urllib.error.URLError(socket.gaierror(8, "nodename nor servname provided"))
            if kind == "hijack":
                raise OSError("connect to 198.10.0.5:443 failed")
            if kind == "reset":
                raise OSError("EOF occurred in violation of protocol")
            return _tencent_quote_text(str(full_url).split("q=")[-1])

    # 源只留「腾讯(通) + 网易(挂)」两家：探活对每家只发一次报价请求，而东财报价走
    # get_json 的节点池、新浪/网易文本各有自己的解析，混在一起验会把探活本身淹掉。
    pf = _ProbeFetcher({"api.money.126.net": "dns"})
    chain = build_provider(cfg, pf, ["tencent", "netease"])
    report = probe_providers(cfg, pf, io=None, chain=chain)
    t.eq("报告覆盖链上每家源", len(report["sources"]), 2)
    t.ok("能通的源判 ok", report["sources"]["tencent"]["ok"] is True)
    t.eq("解析不了的源判 dns", report["sources"]["netease"]["kind"], "dns")
    t.ok("只有挂掉的那家进跳过清单", report["skipped"] == ["netease"], str(report["skipped"]))
    t.eq("两家里挂一家已到半数 → down", report["verdict"], "down")
    t.ok("CDN 节点池逐个探过", len(report["hosts"].get("cdn_hosts_quote") or {}) ==
         len(cfg.get("market.cdn_hosts_quote")), str(report["hosts"].keys()))
    t.ok("节点能通时不误判成坏节点",
         all(v["ok"] for v in (report["hosts"].get("cdn_hosts_quote") or {}).values()),
         str(report["hosts"].get("cdn_hosts_quote")))
    t.eq("坏节点落地进死节点集合（坏 host 才加）", len(pf._dead_hosts), 0)

    bad_host_report = {"sources": {"tencent": {"ok": True, "kind": "ok"}},
                       "skipped": [],
                       "hosts": {"cdn_hosts_quote": {
                           "push2.eastmoney.com": {"host": "push2.eastmoney.com", "ok": False,
                                                   "kind": "reset", "hint": "连接被中断", "ms": 5}}}}
    apply_probe(pf, chain, bad_host_report)
    t.ok("坏节点确实被写进死节点集合", "push2.eastmoney.com" in pf._dead_hosts, str(pf._dead_hosts))
    order = pf._host_order("cdn_hosts_quote")
    t.ok("坏节点在节点顺序里排到最后", order[-1] == "push2.eastmoney.com", str(order))

    # ---- 落地：坏源熔断（跳过后 _try_all 不会再问它），探测请求不计进采集统计
    apply_probe(pf, chain, report)
    t.ok("坏源写进熔断", ("netease", "quote") in chain._circuit_open, str(chain._circuit_open))
    t.ok("好源不被熔断", not any(k[0] == "tencent" for k in chain._circuit_open))

    # ---- 代理故障落地：不熔断源、不写源/节点/clist 冷却，代理一恢复就能用
    proxy_report = {
        "sources": {"tencent": {"ok": False, "kind": "proxy", "hint": "代理不可用",
                                "method": "quote", "ms": 3},
                    "netease": {"ok": False, "kind": "proxy", "hint": "代理不可用",
                                "method": "quote", "ms": 3}},
        "skipped": [],
        "hosts": {"cdn_hosts_quote": {
            "push2.eastmoney.com": {"host": "push2.eastmoney.com", "ok": False,
                                    "kind": "proxy", "hint": "代理不可用", "ms": 3}}},
        "emd_clist": {"ok": False, "kind": "proxy", "hint": "代理不可用", "ms": 3},
        "verdict": "proxy"}
    cfg.set("market.health_cooldown_min", 30)
    health_mod.forget_all(cfg)
    pf5 = _ProbeFetcher({})
    chain5 = build_provider(cfg, pf5, ["tencent", "netease"])
    apply_probe(pf5, chain5, proxy_report)
    t.ok("代理故障不熔断源", not chain5._circuit_open, str(chain5._circuit_open))
    t.ok("代理故障不写源冷却",
         not health_mod.is_cooling(cfg, "sources", "tencent|quote"))
    t.ok("代理故障不写节点冷却/死名单",
         not health_mod.is_cooling(cfg, "hosts", "push2.eastmoney.com")
         and "push2.eastmoney.com" not in pf5._dead_hosts,
         str(pf5._dead_hosts))
    t.ok("代理故障不封 clist 端点",
         not health_mod.is_cooling(cfg, "endpoints", "eastmoney|clist"))
    cfg.set("market.health_cooldown_min", 0)
    health_mod.forget_all(cfg)

    # ---- 全部源都在冷却（系统性断网/死代理的遗留）→ 整轮破例重探，clist 不落下
    cfg.set("market.health_cooldown_min", 30)
    health_mod.forget_all(cfg)
    health_mod.mark(cfg, "sources", "tencent|quote", False, reason="旧失败")
    health_mod.mark(cfg, "sources", "netease|quote", False, reason="旧失败")
    health_mod.mark(cfg, "endpoints", "eastmoney|clist", False, reason="旧失败")
    pf6 = _ProbeFetcher({})
    rep6 = probe_providers(cfg, pf6, io=None,
                           chain=build_provider(cfg, pf6, ["tencent", "netease"]))
    t.ok("全源冷却时破例重探（不再返回 cooldown）",
         all(v.get("kind") != "cooldown" for v in rep6["sources"].values()),
         str(rep6["sources"]))
    t.ok("破例也覆盖 clist", rep6["emd_clist"].get("kind") != "cooldown",
         str(rep6["emd_clist"]))
    cfg.set("market.health_cooldown_min", 0)
    health_mod.forget_all(cfg)

    # ---- clist 单节点被掐 ≠ 接口不可用：换一个 CDN 节点再探
    pf7 = _ProbeFetcher({"push2.eastmoney.com": "reset"})
    rep7 = probe_providers(cfg, pf7, io=None,
                           chain=build_provider(cfg, pf7, ["tencent"]))
    t.ok("clist 首节点断连后换节点探通", rep7["emd_clist"].get("ok") is True,
         str(rep7["emd_clist"]))
    t.eq("clist 探活最多换 2 个节点", rep7["emd_clist"].get("tried"),
         ["push2.eastmoney.com", "82.push2.eastmoney.com"])
    cfg.set("market.health_cooldown_min", 30)
    health_mod.forget_all(cfg)
    pf8 = _ProbeFetcher({"push2.eastmoney.com": "reset", "82.push2.eastmoney.com": "reset"})
    chain8 = build_provider(cfg, pf8, ["tencent"])
    rep8 = probe_providers(cfg, pf8, io=None, chain=chain8)
    apply_probe(pf8, chain8, rep8, cfg)
    rec = (health_mod.load(cfg).get("endpoints") or {}).get("eastmoney|clist") or {}
    t.ok("clist 失败只写短冷却（≤3 分钟，不跟源级 30 分钟）",
         rec and float(rec.get("until") or 0) - time.time() <= 180, str(rec))
    cfg.set("market.health_cooldown_min", 0)
    health_mod.forget_all(cfg)

    # ---- 提示文案：跳过与「网络抖动」分得开
    pf2 = _ProbeFetcher({"api.money.126.net": "dns"})
    chain2 = build_provider(cfg, pf2, ["tencent", "netease"])
    before = dict(pf2.stats)
    mini = FakeMarket.__new__(FakeMarket)
    mini.f, mini.provider = pf2, chain2
    rep = probe_and_apply(cfg, mini, io=None)
    t.ok("probe_and_apply 返回报告", bool(rep), str(rep))
    t.eq("探测请求不混进采集统计", pf2.stats["requests"], before["requests"])
    t.eq("探测失败也不污染采集的错误数", pf2.stats["errors"], before["errors"])
    t.ok("探测结论可透传给天气屏", rep.get("verdict") in ("ok", "partial", "down"), str(rep))

    # ---- 关闭开关：一步都不走（排障 / 离线）
    off = Config(data={"market": {"probe_enabled": False}})
    pf3 = _ProbeFetcher({})
    mini3 = FakeMarket.__new__(FakeMarket)
    mini3.f, mini3.provider = pf3, build_provider(off, pf3, ALL)
    t.eq("probe_enabled=False 时返回空报告", probe_and_apply(off, mini3, io=None), {})
    t.eq("关闭时一个请求都不发", pf3.probed, [])

    # ---- 提示文案：跳过与「网络抖动」分得开
    class _BufIO:
        def __init__(self):
            self.lines: List[str] = []

        def say(self, text):
            self.lines.append(text)

    cap = _BufIO()
    pf4 = _ProbeFetcher({"api.money.126.net": "dns"})
    probe_providers(cfg, pf4, io=cap, chain=build_provider(cfg, pf4, ["tencent", "netease"]))
    out = "\n".join(cap.lines)
    t.ok("跳过时报出是哪家、为什么", "网易" in out and "解析" in out, out.strip() or "（无输出）")
    t.ok("探活本身不刷「网络抖动」", "网络抖动" not in out, out)

    # ---- 健康表：失败进冷却、成功即解除、落盘可跨进程复用
    cfg.set("market.health_cooldown_min", old_cooldown)
    health_mod.forget_all(cfg)
    health_mod.mark(cfg, "hosts", "h.test", False, reason="probe fail")
    t.ok("失败节点进入冷却", health_mod.is_cooling(cfg, "hosts", "h.test"))
    cfg.set("market.health_cooldown_min", 0)  # 0 = 关闭冷却（永久不绕开）
    health_mod.mark(cfg, "hosts", "h.test", False, reason="probe fail")
    t.ok("冷却关闭后不再绕开", not health_mod.is_cooling(cfg, "hosts", "h.test"))
    cfg.set("market.health_cooldown_min", old_cooldown)
    health_mod.mark(cfg, "hosts", "h.test", True)
    t.ok("成功后解除冷却", not health_mod.is_cooling(cfg, "hosts", "h.test"))
    t.ok("健康表已落盘", os.path.exists(cfg.data_file("market_health_file")))
    health_mod.forget_all(cfg)


def check_identity(t: Suite, cfg: Config, mk: FakeMarket) -> dict:
    t.head("术 · 身份判定（§6.1 / §6.4）")
    q = mk.get_quote(TARGET)
    sec = mk.sector_context(q)
    ind = mk.get_indicators(TARGET, q["price"])
    idn = ident_mod.judge(q, sec, ind, cfg)

    t.eq("板块内排名占比", round(sec["stock_rank_pct"], 3), round(3 / 30, 3), tol=1e-3)
    t.eq("板块涨停家数", sec["limit_up_count"], 2)

    # 独立复算：50 +20(内前20%) +15(板块≤10) +18(相对跟涨) +12(热板前排) +5(市值) +5(均线)
    rel = 5.20 / 6.50
    t.ok("相对跟涨系数达标", 0.42 <= rel <= 0.90, f"rel_ratio={rel:.2f}")
    raw_sum = 50 + 20 + 15 + 18 + 12 + 5 + 5
    t.eq("身份分（>100 应夹紧）", idn["score"], min(raw_sum, 100.0), tol=0.05)
    t.eq("身份层级", idn["tier"], ident_mod.TIER_LEADER)
    t.ok("热点板块判定", bool(idn["hot_sector"]), f"板块涨 {sec['chg']}% ≥6%")

    # 杂毛：后 50% -25、市值 -10、均线 -10、板块排名 +8（银行排名 7，>5 落入中档）
    q2 = mk.get_quote("600999")
    sec2 = mk.sector_context(q2)
    ind2 = mk.get_indicators("600999", q2["price"])
    idn2 = ident_mod.judge(q2, sec2, ind2, cfg)
    t.eq("杂毛身份分", idn2["score"], 50 - 25 + 8 - 10 - 10, tol=0.05)
    t.eq("杂毛层级", idn2["tier"], ident_mod.TIER_ZAMAO)
    t.ok("杂毛 flags ≥2", len(idn2["flags"]) >= 2, f"flags={idn2['flags']}")

    # §6.3 杂毛预警：门槛 6 → 7（龙头无加成时不破 6 的地板）
    th_leader = preflight.effective_threshold(idn, None, False, cfg)
    th_zamao = preflight.effective_threshold(idn2, None, False, cfg)
    t.eq("龙头门槛", th_leader["threshold"], int(cfg.s("pass_threshold", 6)))
    t.eq("杂毛门槛 +1", th_zamao["threshold"], th_leader["threshold"] + 1)
    return idn


def check_levels(t: Suite, cfg: Config, mk: FakeMarket) -> dict:
    t.head("术 · ATR 止损止盈 + 含滑点 R:R（§5.2 / §5.3）")
    q = mk.get_quote(TARGET)
    kl = mk.get_klines(TARGET)
    price = q["price"]

    # ATR(14) 独立复算：TR = max(H-L, |H-昨收|, |L-昨收|)
    trs = []
    for i in range(1, len(kl)):
        h, l, pc = kl[i]["high"], kl[i]["low"], kl[i - 1]["close"]
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    want_atr = sum(trs[-14:]) / 14.0
    got_atr = indicators.atr(kl, 14)
    t.eq("ATR(14)", round(got_atr, 6), round(want_atr, 6), tol=1e-6)

    ind = mk.get_indicators(TARGET, price)
    want_atr_pct = want_atr / price * 100.0
    t.eq("ATR%", round(ind["atr_pct"], 6), round(want_atr_pct, 6), tol=1e-6)
    t.ok("均线多头 MA5≥MA10≥MA20", bool(ind["ma_bull"]),
         f"{utils.num(ind['ma5'])}/{utils.num(ind['ma10'])}/{utils.num(ind['ma20'])}")
    t.ok("日K最后一根为今日最近数据（kline_stale=False）",
         ind.get("kline_stale") is False, f"kline_date={ind.get('kline_date')}")

    # 日K最后一根落在旧日期 → 技术指标标记 stale，供共振评分弃用
    old = indicators.compute_indicators([{**k, "date": "2020-01-02"} for k in kl], price)
    t.ok("日K最后一根为旧日期时 kline_stale=True",
         old.get("kline_stale") is True, f"kline_date={old.get('kline_date')}")

    # 布林线独立复算（N=3, K=2, 收盘 10/11/12）
    kl3 = [{"close": 10.0}, {"close": 11.0}, {"close": 12.0}]
    bb3 = indicators.bollinger(kl3, n=3, k=2.0)
    mid3 = 11.0
    std3 = (2.0 / 3.0) ** 0.5
    want_ub3 = mid3 + 2.0 * std3
    want_lb3 = mid3 - 2.0 * std3
    t.eq("布林中轨 SMA(3)", round(bb3["bb_mid"], 6), round(mid3, 6))
    t.eq("布林上轨", round(bb3["bb_upper"], 6), round(want_ub3, 6), tol=1e-6)
    t.eq("布林下轨", round(bb3["bb_lower"], 6), round(want_lb3, 6), tol=1e-6)
    bb_extra3 = indicators.bb_derived(12.0, bb3)
    want_pct_b3 = (12.0 - want_lb3) / (want_ub3 - want_lb3)
    want_bw3 = (want_ub3 - want_lb3) / mid3 * 100.0
    t.eq("%B", round(bb_extra3["bb_pct_b"], 6), round(want_pct_b3, 6), tol=1e-6)
    t.eq("布林带宽%", round(bb_extra3["bb_bandwidth"], 4), round(want_bw3, 4), tol=1e-3)
    t.ok("布林中轨=MA20", ind.get("bb_mid") is not None and ind.get("ma20") is not None
         and abs(ind["bb_mid"] - ind["ma20"]) < 1e-6,
         f"bb_mid={ind.get('bb_mid')} ma20={ind.get('ma20')}")
    t.ok("compute_indicators 含布林字段",
         ind.get("bb_upper") is not None and ind.get("bb_pct_b") is not None,
         str({k: ind.get(k) for k in ("bb_upper", "bb_lower", "bb_pct_b", "bb_bandwidth")}))
    t.ok("format_bollinger 含 UB/MB/LB",
         "UB/MB/LB" in indicators.format_bollinger(ind))

    lv = preflight.compute_levels(price, ind["atr_pct"], cfg)
    want_sl = min(utils.clamp(want_atr_pct * 1.5, 2.0, 8.0), 6.0)
    t.eq("止损% = ATR%×1.5（夹 2~8，硬顶 6）", lv["sl_pct"], round(want_sl, 2), tol=0.011)
    t.ok("止盈% ≤ 15% 上限", lv["tp_pct"] <= 15.0 + 1e-9, f"tp={lv['tp_pct']}")

    # 含滑点 odds 独立复算
    adj_entry = price * 1.005
    adj_stop = price * (1 - lv["sl_pct"] / 100.0) * 0.995
    target = price * (1 + lv["tp_pct"] / 100.0)
    want_odds = (target - adj_entry) / (adj_entry - adj_stop)
    t.eq("R:R（买入+0.5% / 止损-0.5%）", lv["odds"], round(want_odds, 2), tol=0.02)
    # min_odds 已从 3 降到 2（止损硬顶 6% + 止盈 15% 结构下 3 恒不可达），
    # 断言改为「达到当前 min_odds 且 odds_ok」。
    min_odds = float(cfg.s("min_odds", 2))
    t.ok(f"R:R ≥ {min_odds:.0f}（min_odds）且 odds_ok",
         lv["odds"] >= min_odds - 1e-9 and lv["odds_ok"], f"odds={lv['odds']}")
    t.eq("打平胜率 = 1/(1+odds)", lv["breakeven_wr"],
         round(1.0 / (1.0 + lv["odds"]), 4), tol=1e-3)
    t.ok("止损/ATR ≤ 2.5（止损结构分前提）", lv["sl_atr_mult"] <= 2.5,
         f"sl/ATR={lv['sl_atr_mult']}")

    # 反推：min_tp_for_odds 应恰好把 odds 顶到 3
    need = preflight.min_tp_for_odds(price, lv["sl_pct"], 3.0, cfg)
    chk = preflight.odds_calc(price, lv["sl_pct"], need, cfg)
    t.eq("反推最低止盈的 odds", chk["odds"], 3.0, tol=0.02)
    return lv


def check_scoring(t: Suite, cfg: Config, mk: FakeMarket, sent: dict, lv: dict) -> dict:
    t.head("术 · 9 分共振（§5.1 六维逐项）")
    q = mk.get_quote(TARGET)
    sec = mk.sector_context(q)
    ind = mk.get_indicators(TARGET, q["price"])
    sc = preflight.score_nine(q, ind, sec, sent, lv, has_news=True, cfg=cfg)
    by_no = {d["no"]: d for d in sc["dims"]}

    t.eq("①板块强度（排名1≤3 且涨停2≥2，内前10% +1 封顶2）", by_no[1]["score"], 2)
    # 大盘趋势只扣不加：119 条样本里 +1 桶 T+3 胜率 45%、-1 桶反而 67%，
    # 强趋势给 +1 分等于奖励最差的桶，所以强趋势归 0。
    t.eq("②大盘趋势（强趋势只扣不加 → 0）", by_no[2]["score"], 0)
    t.eq("③消息面（有催化）", by_no[3]["score"], 1)
    t.eq("④市值区间（120亿 ∈ 50~300）", by_no[4]["score"], 2)
    t.eq("⑤量价结构（放量上涨 + 多头，无扣分）", by_no[5]["score"], 2)
    t.eq("⑥止损结构（≤8% 且 /ATR≤2.5 且 R:R≥3）", by_no[6]["score"], 1)
    t.eq("共振总分", sc["total"], 8)
    t.eq("满分基准", sc["max"], 9)
    t.eq("有效分只数会变的四维（满分 7）", (sc["core_total"], sc["core_max"]), (6, 7))
    t.eq("门槛 6/9 换算到有效分 5/7", preflight.core_threshold(6, 9), 5)
    t.eq("门槛 7/9 换算到有效分 5/7", preflight.core_threshold(7, 9), 5)
    t.eq("消息面中性化后门槛 8/8 换算为 6/6",
         preflight.core_threshold(8, 8), 6)
    t.ok("无量价扣分项", not sc["penalties"], f"penalties={sc['penalties']}")

    # 大盘趋势缺一路数据（只有点位没有斜率）：不能当利空扣分
    sent_no_slope = dict(sent)
    idx_partial = {k: v for k, v in (sent.get("index") or {}).items()
                   if k != "ma20_slope_pct"}
    sent_no_slope["index"] = idx_partial
    sc_partial = preflight.score_nine(q, ind, sec, sent_no_slope, lv, has_news=True, cfg=cfg)
    by2_partial = {d["no"]: d for d in sc_partial["dims"]}[2]
    t.ok("大盘只缺斜率时不扣分", by2_partial["score"] >= 0, by2_partial["detail"])

    # 弱势市仍扣 -1（只扣不加不等于不扣）
    sent_weak = dict(sent)
    sent_weak["index"] = dict(sent.get("index") or {}, ma20_bias_pct=-2.0,
                              ma20_slope_pct=-0.8)
    sc_weak_sent = preflight.score_nine(q, ind, sec, sent_weak, lv, has_news=True, cfg=cfg)
    by2_weak = {d["no"]: d for d in sc_weak_sent["dims"]}[2]
    t.eq("大盘弱势仍扣 -1", by2_weak["score"], -1)

    # 消息面中性化：自动扫描无消息数据（has_news=None）→ 该维 0/0、不计分不占满分
    sc_neutral = preflight.score_nine(q, ind, sec, sent, lv, has_news=None, cfg=cfg)
    by_no_n = {d["no"]: d for d in sc_neutral["dims"]}
    t.eq("无消息数据时③消息面中性化为 0/0",
         (by_no_n[3]["score"], by_no_n[3]["max"]), (0, 0))
    t.eq("中性化后满分 9→8", sc_neutral["max"], 8)
    t.eq("中性化后总分=其余 5 维之和", sc_neutral["total"], 7)
    t.ok("中性化明细带标识",
         "中性" in by_no_n[3]["detail"] and "不计分" in by_no_n[3]["detail"],
         by_no_n[3]["detail"])

    # 扣分项：换手 >20% 应扣 1 分
    q_hi = dict(q, turnover=22.0)
    sc2 = preflight.score_nine(q_hi, ind, sec, sent, lv, has_news=True, cfg=cfg)
    t.eq("换手 22% 触发量价扣分（8 → 7）", sc2["total"], 7)

    # 缩量上涨且非多头 → 0分（后继乏力：今日硬拉但没后劲，不再给「量价基本配合」1分）
    q_weak = dict(q, vol_ratio=1.1)
    ind_weak = dict(ind, ma_bull=False)
    sc_weak = preflight.score_nine(q_weak, ind_weak, sec, sent, lv, has_news=True, cfg=cfg)
    by5_weak = {d["no"]: d for d in sc_weak["dims"]}[5]
    t.eq("缩量上涨且非多头 → 量价 0 分", by5_weak["score"], 0)

    # 放量下跌 → 量价 -1 分（放量=大资金出逃，是强负信号，比 0 分更重）
    q_drop = dict(q, chg_pct=-2.0, vol_ratio=1.5)
    sc_drop = preflight.score_nine(q_drop, ind, sec, sent, lv, has_news=True, cfg=cfg)
    by5_drop = {d["no"]: d for d in sc_drop["dims"]}[5]
    t.eq("放量下跌 → 量价 -1 分", by5_drop["score"], -1)

    # 「乖离>8%」量价扣分已移除：乖离交由 veto 统一把关（普通 15% / 龙头 25%），
    # 不再在量价结构里用更严的 8% 罚强势票（高乖离反而赢）。
    ind_hi_bias = dict(ind, bias_ma20=24.0)
    sc_hibias = preflight.score_nine(q, ind_hi_bias, sec, sent, lv, has_news=True, cfg=cfg)
    t.ok("乖离 24% 不再触发量价扣分",
         not any("乖离" in p for p in sc_hibias["penalties"]),
         f"penalties={sc_hibias['penalties']}")

    # 共振短板展开：观察/近失不能只报 4/6，要指出哪一维拖分
    weak_dims = [dict(d) for d in sc["dims"]]
    weak_dims[0]["score"] = 0
    weak_dims[4]["score"] = 1
    weak_dims[5]["score"] = 0
    sf = preflight.format_resonance_shortfall(dims=weak_dims, total=4, threshold=6)
    t.ok("短板含未满分维度名", "板块强度 0/2" in sf and "量价结构 1/2" in sf, sf)
    t.ok("短板含差分与门槛", "差 2 分达门槛 6" in sf, sf)
    t.ok("达标时不展开短板",
         preflight.format_resonance_shortfall(dims=sc["dims"], total=9, threshold=6) == "",
         "")

    # 两把尺子：总分过线但有效分没过也要判不过，且文案不能出现「3<6 差 3 分」
    t.ok("总分过线+有效分不足 → 判不过", preflight.gate_failed(7, 7, 4, 5))
    t.ok("总分与有效分都过 → 通过", not preflight.gate_failed(8, 7, 6, 5))
    t.ok("总分过线+有效分不足 → 缺数据时只比总分", not preflight.gate_failed(7, 7))
    sf_core = preflight.format_resonance_shortfall(
        dims=sc["dims"], total=7, threshold=7,
        ev={"scoring": {"core_total": 4}, "core_threshold": 5})
    t.ok("有效分不足的短板文案", "有效分 4/5 差 1 分" in sf_core, sf_core)

    # 板块排名磁盘兜底（stale）：板块强度整维归零，不拿昨日排名给假分。
    sec_stale = dict(sec, stale=True)
    sc_stale = preflight.score_nine(q, ind, sec_stale, sent, lv, has_news=True, cfg=cfg)
    by_no_stale = {d["no"]: d for d in sc_stale["dims"]}
    t.eq("stale 时①板块强度归零", by_no_stale[1]["score"], 0)
    t.eq("stale 时共振总分扣掉板块强度（8→6）", sc_stale["total"], 6)
    t.ok("stale 提示出现在板块强度明细里",
         "不参与共振分" in by_no_stale[1]["detail"], by_no_stale[1]["detail"])

    # 技术指标 stale（日K最后一根非今日）：量价结构、止损结构两维弃用该指标。
    ind_stale = dict(ind, kline_stale=True)
    sc_kline_stale = preflight.score_nine(q, ind_stale, sec, sent, lv, has_news=True, cfg=cfg)
    by_kline_stale = {d["no"]: d for d in sc_kline_stale["dims"]}
    t.eq("K线 stale 时⑤量价结构归零", by_kline_stale[5]["score"], 0)
    t.eq("K线 stale 时⑥止损结构归零", by_kline_stale[6]["score"], 0)
    t.eq("K线 stale 时共振总分（8→5）", sc_kline_stale["total"], 5)
    t.ok("K线 stale 提示出现在⑤量价结构明细里",
         "不参与共振分" in by_kline_stale[5]["detail"], by_kline_stale[5]["detail"])
    t.ok("K线 stale 提示出现在⑥止损结构明细里",
         "不参与共振分" in by_kline_stale[6]["detail"], by_kline_stale[6]["detail"])
    return sc


def check_winrate_score(t: Suite, cfg: Config) -> None:
    """胜率选股评分：按实证胜率因素加权（数据启发，与 9 分共振并行）。"""
    t.head("术 · 胜率选股评分（数据型）")
    strong = {
        "sector": {"rank": 1}, "stage": {"stage": "过热"},
        "identity": {"score": 90.0},
        "quote": {"chg_pct": 4.0, "vol_ratio": 1.5},
        "ind": {"ma_bull": True},
    }
    wr = preflight.winrate_score(strong, cfg)
    t.eq("胜率评分（强票）=7", wr["score"], 7)  # 3+1+1+1+1

    weak = {
        "sector": {"rank": 9}, "stage": {"stage": "突破"},
        "identity": {"score": 60.0},
        "quote": {"chg_pct": -2.0, "vol_ratio": 1.5},
        "ind": {"ma_bull": False},
    }
    wr2 = preflight.winrate_score(weak, cfg)
    t.eq("胜率评分（弱票）=-5", wr2["score"], -5)  # -2-1-1-1


def check_veto(t: Suite, cfg: Config, mk: FakeMarket, idn: dict) -> None:
    t.head("术 · VETO 一票否决（§7 阈值边界）")
    base = mk.get_quote(TARGET)
    ind = mk.get_indicators(TARGET, base["price"])

    def names(res: dict, kind: str) -> List[str]:
        return [i["name"] for i in res.get(kind, [])]

    clean = veto_mod.check(base, ind, idn, 0.60, cfg)
    t.ok("正常标的无否决", not clean["has_veto"], f"items={names(clean, 'items')}")

    r = veto_mod.check(dict(base, chg_pct=9.6), ind, idn, 0.60, cfg)
    t.ok("涨幅 9.6% ≥9.5% → 硬否决", "limit_up" in names(r, "hard"))
    r = veto_mod.check(dict(base, chg_pct=9.2), ind, idn, 0.60, cfg)
    t.ok("涨幅 9.2% ≥9.0% → 软否决（等回踩）", "near_limit_up" in names(r, "soft"))
    r = veto_mod.check(dict(base, turnover=25.5), ind, idn, 0.60, cfg)
    t.ok("换手 25.5% >25% → 硬否决", "turnover" in names(r, "hard"))
    r = veto_mod.check(dict(base, name="*ST测试", is_st=True), ind, idn, 0.60, cfg)
    t.ok("ST → 硬否决", "st" in names(r, "hard"))
    r = veto_mod.check(base, dict(ind, bias_ma20=31.0), idn, 0.60, cfg)
    t.ok("乖离 31% >30% → 硬否决", "bias_hard" in names(r, "hard"))
    r = veto_mod.check(base, dict(ind, bias_ma20=26.0), idn, 0.60, cfg)
    t.ok("龙头乖离 26% >25% → 软否决", "bias_ma20" in names(r, "soft"))
    r = veto_mod.check(base, dict(ind, bias_ma20=16.0),
                       {"tier": ident_mod.TIER_FOLLOW, "score": 50}, 0.60, cfg)
    t.ok("普通乖离 16% >15% → 软否决", "bias_ma20" in names(r, "soft"))
    r = veto_mod.check(base, ind, idn, 0.96, cfg)
    t.ok("分时 96% ≥95% → 硬否决", "intraday_hard" in names(r, "hard"))
    # 强势豁免：TARGET 是放量上涨+多头，改涨幅为负使其变「弱势」，才应被分时高位否决
    r = veto_mod.check(dict(base, chg_pct=-1.0), ind,
                       {"tier": ident_mod.TIER_FOLLOW, "score": 50}, 0.80, cfg)
    t.ok("弱势跟风分时 80% >75% → 软否决", "intraday_high" in names(r, "soft"))
    r = veto_mod.check(base, ind, idn, 0.80, cfg)
    t.ok("龙头分时 80% ≤85% → 放行", not r["has_veto"])
    r = veto_mod.check(base, ind, {"tier": ident_mod.TIER_FOLLOW, "score": 50}, 0.90, cfg)
    t.ok("强势票分时 90% 豁免（放量+多头）", not r["has_veto"] and r.get("strong_exempt"))
    old_exempt = cfg.get("veto.intraday_strong_exempt")
    cfg.set("veto.intraday_strong_exempt", False)
    try:
        r = veto_mod.check(base, ind, {"tier": ident_mod.TIER_FOLLOW, "score": 50}, 0.90, cfg)
        t.ok("关闭强势豁免后分时 90% → 软否决", "intraday_high" in names(r, "soft"))
    finally:
        cfg.set("veto.intraday_strong_exempt", old_exempt)

    # 20cm 板阈值等比放大：创业板涨停区 = 9.5×2 = 19%
    gem = _quote("300123", "创业测试", 30.0, 15.0, HOT_NAME)
    r = veto_mod.check(gem, ind, idn, 0.60, cfg)
    t.ok("创业板涨 15% 未入涨停区（阈值×2）", "limit_up" not in names(r, "hard"))
    r = veto_mod.check(dict(gem, chg_pct=19.5), ind, idn, 0.60, cfg)
    t.ok("创业板涨 19.5% ≥19% → 硬否决", "limit_up" in names(r, "hard"))

    # 涨停幅度按板区分：北交所 30%（原 bug 漏掉 bse 返回 10%，把 15% 涨幅误判涨停）
    t.eq("北交所涨停幅度 30%", utils.limit_up_pct("920176", "维琪科技"), 30.0)
    t.eq("北交所(8开头)涨停幅度 30%", utils.limit_up_pct("830001", "北交测试"), 30.0)
    t.eq("创业板涨停幅度 20%", utils.limit_up_pct("300123", "创业测试"), 20.0)
    t.eq("科创板涨停幅度 20%", utils.limit_up_pct("688001", "科创测试"), 20.0)
    t.eq("主板涨停幅度 10%", utils.limit_up_pct("600123", "主板测试"), 10.0)
    t.eq("ST 涨停幅度 5%", utils.limit_up_pct("600123", "ST测试"), 5.0)
    t.eq("挂单价向下取整 10~20 元档", utils.round_price_down(11.37), 11.30)
    t.eq("挂单价向下取整 5~10 元档", utils.round_price_down(7.86), 7.85)
    ev_watch = {
        "code": "605006",
        "name": "山东玻纤",
        "quote": {"price": 16.98, "chg_pct": 3.92, "code": "605006"},
        "ind": {"ma20": 14.98},
        "levels": {"stop": 15.90, "target": 19.50, "sl_pct": 6.0, "tp_pct": 15.0, "odds": 2.08},
        "total_score": 6,
        "pass_threshold": 7,
    }
    cand_row = screener_mod.candidate_row(
        {"code": "605006", "name": "山东玻纤", "chg": 3.92},
        ev_watch, screener_mod.CAND_WATCH, "共振 6/7 差 1 分 → 待启动")
    t.eq("观察轨候选挂单价按纪律回踩", cand_row.get("order_price"), 16.1)
    t.eq("观察轨止损按挂单价重算", cand_row.get("stop"), 15.1)
    t.ok("挂单价与止损分离（非贴止损）",
         cand_row.get("order_price") is not None and cand_row.get("stop") is not None
         and cand_row["order_price"] > cand_row["stop"])
    t.ok("高乖离标注 MA20 仅参考",
         "MA20≈14.98 仅参考" in (cand_row.get("order_basis") or ""))
    hint_line = seed_report.format_order_hint(cand_row)
    t.ok("候选挂单价文案含止损止盈",
         hint_line and "建议挂单价：16.10" in hint_line and "止损" in hint_line,
         hint_line or "")
    wp_mod.attach_output_order_hints({"watch": [ev_watch]})
    watch_fmt = seed_report.format_result({
        "at": "2026-09-10 10:00", "verdict": screener_mod.VERDICT_PENDING,
        "sentiment": None, "tier": "严格", "candidates_n": 1,
        "veto_passed_n": 1, "buyable": [], "watch": [ev_watch],
        "near_miss": [], "eve": [], "candidates": [], "sectors": [],
    })
    t.ok("待启动观察主列表展示挂单价",
         "建议挂单价：" in watch_fmt and "16.10" in watch_fmt and "止损" in watch_fmt,
         watch_fmt[-500:])
    t.ok("控制台核心数据 ANSI 高亮",
         "\033[" in watch_fmt and "16.98" in watch_fmt and "3.92%" in watch_fmt,
         watch_fmt[-500:])
    watch_md = seed_report.render_md({
        "at": "2026-09-10 10:00", "verdict": screener_mod.VERDICT_PENDING,
        "sentiment": None, "tier": "严格", "candidates_n": 1,
        "veto_passed_n": 1, "buyable": [], "watch": [ev_watch],
        "near_miss": [], "eve": [], "candidates": [], "sectors": [],
    })
    t.ok("SEED 报告待启动观察区展示挂单价",
         "建议挂单价：**16.10**" in watch_md, watch_md[-500:])
    t.ok("SEED 报告核心数据 Markdown 加粗",
         "**16.98**" in watch_md and "**16.10**" in watch_md, watch_md[-500:])
    t3_line = seed_report.format_t3_expect_hint(cand_row)
    t.ok("候选计划止盈路径文案",
         t3_line and "计划止盈路径" in t3_line and "T+1" in t3_line
         and "T+2" in t3_line and "T+3" in t3_line and "18.60" in t3_line,
         t3_line or "")
    ev_eve = {
        "code": "600979",
        "name": "广安爱众",
        "quote": {"price": 4.09, "chg_pct": 1.24, "code": "600979"},
        "ind": {"ma20": 3.95},
        "levels": {"stop": 3.97, "target": 4.43, "sl_pct": 2.93, "tp_pct": 8.34, "odds": 2.0},
        "total_score": 5,
        "pass_threshold": 7,
        "triggers": ["涨入严格窗 3.0~5.5%", "分时回落至 ≤75% 后再预审"],
    }
    wp_mod.attach_output_order_hints({"eve": [ev_eve]})
    eve_fmt = seed_report.format_result({
        "at": "2026-09-10 14:30", "verdict": screener_mod.VERDICT_PENDING,
        "sentiment": None, "tier": "严格", "candidates_n": 0,
        "veto_passed_n": 0, "buyable": [], "watch": [],
        "near_miss": [], "eve": [ev_eve], "candidates": [], "sectors": [],
    })
    t.ok("低吸观察主列表展示挂单价",
         "建议挂单价：" in eve_fmt and "4.00" in eve_fmt, eve_fmt[-600:])
    t.ok("低吸观察主列表展示计划止盈路径",
         "计划止盈路径" in eve_fmt and "T+1" in eve_fmt and "T+3" in eve_fmt and "4.34" in eve_fmt,
         eve_fmt[-600:])
    eve_md = seed_report.render_md({
        "at": "2026-09-10 14:30", "verdict": screener_mod.VERDICT_PENDING,
        "sentiment": None, "tier": "严格", "candidates_n": 1,
        "veto_passed_n": 0, "buyable": [], "watch": [],
        "near_miss": [], "eve": [ev_eve],
        "candidates": [cand_row], "sectors": [],
    })
    t.ok("SEED 低吸区展示挂单价与计划止盈路径",
         "建议挂单价：**4.00**" in eve_md and "计划止盈路径" in eve_md and "**4.34**" in eve_md,
         eve_md[-800:])
    ev_buyable = {
        "code": "600123",
        "name": "主板测试",
        "quote": {"price": 12.00, "chg_pct": 5.5, "code": "600123"},
        "ind": {"ma20": 11.20},
        "levels": {"stop": 11.50, "target": 14.00, "sl_pct": 4.0, "tp_pct": 16.67, "odds": 3.5},
        "total_score": 7,
        "pass_threshold": 6,
        "identity": {"tier": "龙头", "score": 90},
        "stage": {"stage": "主升"},
    }
    wp_mod.attach_output_order_hints({"buyable": [ev_buyable]})
    buy_fmt = seed_report.format_result({
        "at": "2026-09-10 14:30", "verdict": screener_mod.VERDICT_TRADEABLE,
        "sentiment": None, "tier": "严格", "candidates_n": 1,
        "veto_passed_n": 1, "buyable": [ev_buyable],
        "watch": [], "near_miss": [], "eve": [], "candidates": [], "sectors": [],
    })
    t.ok("可买主列表展示挂单价",
         "建议挂单价：" in buy_fmt and "12.00" in buy_fmt and "止损" in buy_fmt,
         buy_fmt[-600:])
    t.ok("可买主列表单独展示计划止盈路径",
         "计划止盈路径" in buy_fmt and "T+1" in buy_fmt and "T+3" in buy_fmt and "14.00" in buy_fmt,
         buy_fmt[-600:])
    buy_md = seed_report.render_md({
        "at": "2026-09-10 14:30", "verdict": screener_mod.VERDICT_TRADEABLE,
        "sentiment": None, "tier": "严格", "candidates_n": 1,
        "veto_passed_n": 1, "buyable": [ev_buyable],
        "watch": [], "near_miss": [], "eve": [], "candidates": [], "sectors": [],
    })
    t.ok("SEED 可买区展示挂单价与计划止盈路径",
         "建议挂单价：**12.00**" in buy_md and "计划止盈路径" in buy_md and "**14.00**" in buy_md,
         buy_md[-800:])

    cfg.set("permissions.gem", False)
    r = veto_mod.check(gem, ind, idn, 0.60, cfg)
    t.ok("关闭创业板权限 → 硬否决", "board_permission" in names(r, "hard"))
    cfg.set("permissions.gem", True)

    t.ok("分时位置公式", abs(indicators.intraday_position(12.0, 12.1, 11.5)
                          - (12.0 - 11.5) / (12.1 - 11.5)) < 1e-9)


def check_position(t: Suite, cfg: Config) -> None:
    t.head("法 · 仓位与期望值（§10 / §11）")
    capital, price = 100000.0, 12.00
    s = portfolio.compute_position(capital, price, 1.0, cfg, sl_pct=3.0)
    lot = s["lot"]
    half = capital * float(cfg.s("max_position_pct", 0.50)) * 1.0
    t.eq("半仓额度 = 资金 × 50% × 乘数", s["half_pos"], round(half, 2), tol=0.01)
    t.ok("总股数向下取整到 1 手",
         s["full_shares"] * price <= half + 1e-6 and (s["full_shares"] + lot) * price > half,
         f"full={s['full_shares']} 手={lot}")
    t.eq("灰度 + 确认 = 总股数", s["gray_shares"] + s["confirm_shares"], s["full_shares"])
    t.ok("灰度约占 30%", abs(s["gray_shares"] / s["full_shares"] - 0.30) < 0.05,
         f"gray={s['gray_shares']}/{s['full_shares']}")
    t.eq("风险敞口 = 总金额 × 止损%", s["risk_amount"],
         round(s["full_amount"] * 3.0 / 100.0, 2), tol=0.02)

    s_ice = portfolio.compute_position(capital, price, 0.25, cfg, sl_pct=3.0)
    t.ok("冰点乘数 0.25 → 仓位约为 1/4",
         abs(s_ice["full_amount"] / s["full_amount"] - 0.25) < 0.03,
         f"{s_ice['full_amount']} vs {s['full_amount']}")
    s_clamp = portfolio.compute_position(capital, price, 5.0, cfg, sl_pct=3.0)
    t.eq("乘数上夹紧至 1.0", s_clamp["half_pos_mult"], 1.0)
    s_clamp2 = portfolio.compute_position(capital, price, 0.01, cfg, sl_pct=3.0)
    t.eq("乘数下夹紧至 0.25", s_clamp2["half_pos_mult"], 0.25)

    # 期望值 E[R] = p̂ × odds − (1 − p̂)
    e = exp_mod.evaluate(9, 3.0, cfg)
    p = float(e["p_hat"])
    t.eq("E[R] 公式", e["er"], round(p * 3.0 - (1 - p), 4), tol=1e-3)
    t.eq("打平胜率", e["breakeven_wr"], round(1.0 / (1.0 + 3.0), 4), tol=1e-3)
    t.ok("无历史样本时按默认胜率且标记样本不足",
         bool(e.get("insufficient")), f"p̂={p}")
    e_neg = exp_mod.evaluate(6, 0.5, cfg)
    t.ok("低赔率 → 非正期望", not e_neg["positive"], f"E[R]={e_neg['er']}")


def check_manual_position(t: Suite, cfg: Config, mk: FakeMarket) -> None:
    """手动录入持仓 + 盈亏与种子对照。"""
    from .phases import IO
    from .runtime import cli, runner

    t.head("持仓 · 手动录入与盈亏对照")
    t.eq("成本价空格容错 1 .109 → 1.109", cli._clean_number("1   .109"), "1.109")
    t.eq("全角空格容错", cli._clean_number("1\u3000.109"), "1.109")
    t.eq("全角数字容错", cli._clean_number("１２３.４"), "123.4")
    portfolio.remove_position(TARGET, cfg)
    res = portfolio.add_manual_position(TARGET, TARGET_NAME, 1000, 10.0, cfg,
                                        sl_pct=6.0, tp_pct=15.0)
    t.ok("手动录入成功", res.get("pos") is not None)
    t.eq("新增标记 updated=False", res.get("updated"), False)
    pos = res["pos"]
    t.eq("股数按输入", pos["shares"], 1000)
    t.eq("阶段为满仓", pos["stage"], portfolio.STAGE_FULL)
    t.eq("来源标 manual", pos.get("source"), "manual")
    t.eq("止损价按 -6% 计算", pos["stop"], round(10.0 * 0.94, 4))

    io = IO(interactive=False, quiet=True)
    r = runner.holdings_review(cfg=cfg, market=mk, io=io)
    t.eq("手动持仓浮动盈亏（现价12-成本10）×1000", r["total_pnl"], 2000.0, tol=0.01)
    t.eq("持仓成本合计", r["total_cost"], 10000.0, tol=0.01)
    t.ok("持仓出现在结果里", any(x["code"] == TARGET for x in r["positions"]))

    # 幂等：同代码重复录入 → 覆盖更新，不新增
    res2 = portfolio.add_manual_position(TARGET, TARGET_NAME, 500, 11.0, cfg)
    t.eq("重复录入覆盖更新 updated=True", res2.get("updated"), True)
    t.eq("覆盖后股数", res2["pos"]["shares"], 500)
    t.eq("覆盖后成本价", res2["pos"]["entry"], 11.0)
    t.eq("持仓数仍为 1（代码维度幂等）", len(portfolio.positions(cfg)), 1)

    portfolio.remove_position(TARGET, cfg)
    t.eq("删除后持仓清空", portfolio.positions(cfg), [])


def check_colors(t: Suite) -> None:
    """统一颜色方案：sign_color 语义 + COLOR_SEED 与盈亏/警告色互斥。"""
    t.head("颜色 · 统一方案")
    t.eq("sign_color 正 → 盈利绿", utils.sign_color(5.0), utils.COLOR_PROFIT)
    t.eq("sign_color 负 → 亏损红", utils.sign_color(-5.0), utils.COLOR_LOSS)
    t.eq("sign_color 零 → 中性白", utils.sign_color(0.0), utils.COLOR_NEUTRAL)
    t.eq("sign_color None → 警告黄", utils.sign_color(None), utils.COLOR_WARN)

    others = {utils.COLOR_PROFIT, utils.COLOR_LOSS, utils.COLOR_WARN,
              utils.COLOR_INFO, utils.COLOR_NEUTRAL}
    t.ok("COLOR_SEED 与盈亏/警告/信息/中性均不同",
         utils.COLOR_SEED not in others, f"seed={utils.COLOR_SEED} others={others}")
    t.ok("语义色均能生成 ANSI 高亮",
         all(utils.hl("x", c).startswith("\033[") for c in
             (utils.COLOR_PROFIT, utils.COLOR_LOSS, utils.COLOR_WARN,
              utils.COLOR_SEED, utils.COLOR_INFO, utils.COLOR_NEUTRAL)))


def check_gates(t: Suite, cfg: Config, mk: FakeMarket, sent: dict) -> None:
    t.head("法 · 门禁（§8.1 / §8.2 / §8.3）")
    gates.reset_state(cfg)
    plan_mod.clear_plan(cfg)

    # 无计划 → 代码门禁拦截（核心纪律）
    g = gates.check_code_gate(TARGET, sent, cfg)
    t.ok("无计划 → 禁止评估", not g.allowed,
         "；".join(b["rule"] for b in g.blocks))
    t.ok("拦截理由含计划绑定", any(b["rule"] == "计划绑定" for b in g.blocks))

    # 空仓姿态 → 会话门禁拦截
    empty = dict(sent, stance=sent_mod.STANCE_EMPTY, allow_new=False)
    g = gates.check_session_start(empty, cfg, force=False, require_window=False)
    t.ok("空仓姿态 → 禁止开会话", not g.allowed,
         "；".join(b["rule"] for b in g.blocks))

    # MA20 下方 → 不再硬拦（改由共振「大盘趋势」维分级扣分表达）
    below = dict(sent, ma20_above=False)
    g = gates.check_session_start(below, cfg, force=False, require_window=False)
    t.ok("上证 MA20 下方 → 不再硬拦", not any(b["rule"] == "上证MA20" for b in g.blocks),
         "；".join(b["rule"] for b in g.blocks))

    # 单日评估上限
    gates.reset_state(cfg)
    for _ in range(int(cfg.s("daily_max_evaluations", 5))):
        gates.bump_evaluation("600000", cfg)
    g = gates.check_session_start(sent, cfg, force=False, require_window=False)
    t.ok("单日评估达上限 → 禁止", any(b["rule"] == "单日评估" for b in g.blocks))

    # 同票复筛上限
    gates.reset_state(cfg)
    for _ in range(int(cfg.s("daily_max_symbol_evaluations", 2))):
        gates.bump_evaluation(TARGET, cfg)
    g = gates.check_code_gate(TARGET, sent, cfg)
    t.ok("同票复筛达上限 → 禁止", any(b["rule"] == "同票复筛" for b in g.blocks))

    # 单日新开上限
    gates.reset_state(cfg)
    gates.bump_new_open(cfg)
    g = gates.check_buy_gate(TARGET, None, sent, cfg)
    t.ok("单日新开达上限 → 禁止买入", any(b["rule"] == "单日新开" for b in g.blocks))
    gates.reset_state(cfg)


def check_market_trend_deduction(t: Suite, cfg: Config, mk: FakeMarket) -> None:
    """大盘趋势不再硬闸短路，改为 9 分共振里的分级扣分（只扣不加，-1~0）。

    更稳的趋势定义：位置（点位 vs MA20，带缓冲）+ 方向（MA20 斜率）合成 -2~+2，
    弱势市共振分被扣除、但扫描照常跑完，不再一票否决。强趋势不给 +1：
    119 条回填样本里 +1 桶 T+3 胜率 45%、-1 桶反而是 67%，加成方向是反的。
    """
    t.head("扫描 · 大盘趋势分级扣分")
    q = mk.get_quote(TARGET)
    sec = mk.sector_context(q)
    ind = mk.get_indicators(TARGET, q["price"])
    lv = {"sl_pct": 6.0, "odds": 2.08, "sl_atr_mult": 0.8}

    def dim2(index: dict) -> int:
        sc = preflight.score_nine(q, ind, sec, {"index": index}, lv,
                                  has_news=True, cfg=cfg)
        return {d["no"]: d for d in sc["dims"]}[2]["score"]

    t.eq("强趋势 0（只扣不加）", dim2({"point": 3200.0, "ma20": 3150.0,
                                      "ma20_bias_pct": 1.59, "ma20_slope_pct": 0.5}), 0)
    t.eq("偏强 0（只涨不扣分）", dim2({"point": 3200.0, "ma20": 3150.0,
                                    "ma20_bias_pct": 1.59, "ma20_slope_pct": 0.05}), 0)
    t.eq("缺斜率不误判为弱", dim2({"point": 3200.0, "ma20": 3198.0,
                                "ma20_bias_pct": 0.06}), 0)
    t.eq("弱势 -1（下方且下行，扣分封顶）", dim2({"point": 3150.0, "ma20": 3200.0,
                                        "ma20_bias_pct": -1.56, "ma20_slope_pct": -0.5}), -1)
    t.eq("贴线震荡 0（缓冲内且走平）", dim2({"point": 3200.0, "ma20": 3198.0,
                                             "ma20_bias_pct": 0.06, "ma20_slope_pct": 0.05}), 0)
    t.eq("偏弱 -1（下方但走平）", dim2({"point": 3150.0, "ma20": 3200.0,
                                        "ma20_bias_pct": -1.56, "ma20_slope_pct": 0.05}), -1)

    # 硬闸移除后：弱势市下 seed_scan 照常跑完，不再被大盘趋势短路。
    sc = screener_mod.Screener(cfg, mk)
    down = {"index": {"point": 3150.0, "chg_pct": -1.5, "ma20": 3200.0,
                      "ma20_above": False, "ma20_bias_pct": -1.56, "ma20_slope_pct": -0.5},
            "stance": sent_mod.STANCE_DEFEND, "allow_new": True,
            "score": 45.0, "cycle": "修复"}
    res = sc.seed_scan(sent=down, include_eve=False, write_trace=False)
    t.ok("弱势市不再被大盘趋势硬闸短路",
         all("大盘趋势=0" not in n for n in (res.get("notes") or [])),
         str(res.get("notes")))
    t.ok("弱势市下扫描照常产出板块候选", bool(res.get("sectors")),
         f"sectors_n={len(res.get('sectors') or [])}")

    # 单票评估（eval/explain/watch-add）也必须带上天气：不带 sent 时同一只票在
    # 扫描里判「大盘偏弱 -1」、在 eval 里判「大盘数据缺失 0」，等于两把尺子。
    def dim2_ev(sent: dict) -> int:
        ev = preflight.evaluate(TARGET, mk, cfg, sent=sent)
        return {d["no"]: d for d in ev["scoring"]["dims"]}[2]["score"]

    t.eq("evaluate 带 sent 时按弱势扣分", dim2_ev({"index": {
        "point": 3150.0, "ma20": 3200.0, "ma20_bias_pct": -1.56, "ma20_slope_pct": -0.5}}), -1)
    t.eq("evaluate 不带 sent 时退回不加不减", dim2_ev(None), 0)


def check_winrate_gate(t: Suite, cfg: Config, mk: FakeMarket) -> None:
    """胜率因子门槛：历史低胜率特征从「可买」降级观察。"""
    t.head("扫描 · 胜率因子门槛（阶段 A）")
    sc = screener_mod.Screener(cfg, mk)

    def gate(rank, stage, wr_score=None):
        ev = {"sector": {"rank": rank}, "stage": {"stage": stage}}
        if wr_score is not None:
            ev["winrate_score"] = wr_score
        return sc._winrate_gate(ev)

    t.ok("板块排名 4 > 3 → 降级（方案 A）", bool(gate(4, "萌芽", wr_score=5)))
    t.ok("板块排名 3 ≤ 3 → 放行（胜率分达标）", gate(3, "萌芽", wr_score=5) is None)
    t.ok("突破一律降级（即使排名 1）", bool(gate(1, "突破", wr_score=5)))
    t.ok("突破一律降级（排名 3）", bool(gate(3, "突破", wr_score=5)))
    t.ok("过热一律降级（即使排名 1）", bool(gate(1, "过热", wr_score=5)))
    t.ok("过热一律降级（排名 5）", bool(gate(5, "过热", wr_score=5)))
    t.ok("胜率分不足 → 降级", bool(gate(2, "萌芽", wr_score=2)))
    t.ok("排名缺失不因排名误杀（胜率分达标）", gate(None, "萌芽", wr_score=5) is None)

    # 入选板块一致性：筛入排名超限 / 与预审板块错位 → 降级
    def gate_pick(rank, stage, wr_score=5, pick_rank=None, pick_bk=None, cur_bk=None,
                  pick_name=None, cur_name=None):
        ev = {
            "sector": {"rank": rank, "bk": cur_bk, "name": cur_name},
            "stage": {"stage": stage},
            "winrate_score": wr_score,
            "pick_sector_rank": pick_rank,
            "pick_sector_bk": pick_bk,
            "pick_sector_name": pick_name,
        }
        return sc._winrate_gate(ev)

    t.ok("入选板块排名 4 > 3 → 降级（方案 A）",
         bool(gate_pick(2, "萌芽", pick_rank=4, pick_bk="BK1", cur_bk="BK1")))
    t.ok("入选/预审板块 bk 不一致 → 降级",
         bool(gate_pick(2, "萌芽", pick_rank=2, pick_bk="BK_A", cur_bk="BK_B",
                        pick_name="强板块", cur_name="弱板块")))
    t.ok("入选/预审一致且排名达标 → 放行",
         gate_pick(2, "萌芽", pick_rank=2, pick_bk="BK1", cur_bk="BK1") is None)

    # 关闭「突破一律否决」后，回退为「突破+排名>N」
    old_block = cfg.get("strategy.winrate_breakout_block")
    old_t3_gate = cfg.get("winrate.t3_prob.gate_enabled")
    cfg.set("strategy.winrate_breakout_block", False)
    cfg.set("winrate.t3_prob.gate_enabled", False)
    try:
        t.ok("兼容：突破+排名4>3 → 降级", bool(gate(4, "突破", wr_score=5)))
        t.ok("兼容：突破+排名3≤3 → 放行", gate(3, "突破", wr_score=5) is None)
    finally:
        cfg.set("strategy.winrate_breakout_block", old_block)
        cfg.set("winrate.t3_prob.gate_enabled", old_t3_gate)

    # 关闭过热禁买 → 过热可按其他闸门放行
    old_oh = cfg.get("strategy.winrate_overheat_block")
    cfg.set("strategy.winrate_overheat_block", False)
    try:
        t.ok("关闭过热禁买后排名3+胜率分达标 → 放行",
             gate(3, "过热", wr_score=5) is None)
    finally:
        cfg.set("strategy.winrate_overheat_block", old_oh)

    # 总开关关闭 → 全部放行
    old = cfg.get("strategy.winrate_gate_enabled")
    cfg.set("strategy.winrate_gate_enabled", False)
    try:
        t.ok("关闭开关后排名 6 放行", gate(6, "过热") is None)
        t.ok("关闭开关后错位放行",
             gate_pick(2, "过热", pick_rank=11, pick_bk="A", cur_bk="B") is None)
    finally:
        cfg.set("strategy.winrate_gate_enabled", old)


def check_sector_tradeable(t: Suite, cfg: Config, mk: FakeMarket) -> None:
    """板块排序只统计可交易成员：创业板/北交所涨停不计入涨停家数。"""
    t.head("扫描 · 板块排序可交易性过滤")
    # 只开主板：模拟真实散户（未开通创业板/科创板/北交所），验证不可交易成员的
    # 涨停/温和票不计入板块结构分（否则会像 08-25 那样把买不了的板块选进 TOP）。
    saved_perm = dict(cfg.get("permissions") or {})
    for b in ("gem", "star", "bse"):
        cfg.set(f"permissions.{b}", False)
    orig_ranking = mk.get_sector_ranking
    orig_members = mk.get_sector_members
    mk.get_sector_ranking = lambda force=False: [
        {"bk": "BKTEST", "name": "测试板块", "chg": 6.0, "up_n": 10, "down_n": 0, "rank": 1}]
    mk.get_sector_members = lambda bk: [
        {"code": "600001", "name": "主板涨停", "chg": 9.9, "turnover": 5.0, "cap_yi": 80.0},
        {"code": "300001", "name": "创业板涨停", "chg": 19.9, "turnover": 5.0, "cap_yi": 80.0},
        {"code": "920001", "name": "北交所涨停", "chg": 29.9, "turnover": 5.0, "cap_yi": 80.0},
        {"code": "600002", "name": "主板温和", "chg": 4.0, "turnover": 5.0, "cap_yi": 80.0},
    ]
    try:
        sc = screener_mod.Screener(cfg, mk)
        step1 = sc.rank_sectors()
        top = step1["top"]
        t.ok("测试板块入池", bool(top), f"top={[(s.get('name'), s.get('gate')) for s in top]}")
        if top:
            t.eq("涨停只数只算可交易主板", top[0]["limit_up_count"], 1)
            t.eq("可交易成员数", top[0]["tradeable_n"], 2)
            t.eq("温和票只算可交易主板", top[0]["mild_n"], 1)
    finally:
        for k, v in saved_perm.items():
            cfg.set(f"permissions.{k}", v)
        mk.get_sector_ranking = orig_ranking
        mk.get_sector_members = orig_members


def check_lowbuy_pool(t: Suite, cfg: Config, mk: FakeMarket) -> None:
    """低吸板块池：排名 3~10、升温(2~4%)、涨停≤1 的板块。"""
    t.head("扫描 · 低吸（启动前夕）板块池")
    sc = screener_mod.Screener(cfg, mk)
    scored = [
        {"rank": 1, "chg": 6.5, "limit_up_count": 3, "name": "已涨停龙头"},
        {"rank": 2, "chg": 5.0, "limit_up_count": 2, "name": "涨停次强"},
        {"rank": 3, "chg": 3.5, "limit_up_count": 1, "name": "升温1"},
        {"rank": 5, "chg": 2.5, "limit_up_count": 0, "name": "升温2"},
        {"rank": 8, "chg": 3.0, "limit_up_count": 1, "name": "升温3"},
        {"rank": 10, "chg": 4.0, "limit_up_count": 1, "name": "升温4"},
        {"rank": 11, "chg": 3.0, "limit_up_count": 1, "name": "排名超限"},
        {"rank": 4, "chg": 5.5, "limit_up_count": 0, "name": "涨幅超限"},
        {"rank": 4, "chg": 1.0, "limit_up_count": 0, "name": "涨幅不足"},
        {"rank": 4, "chg": 3.0, "limit_up_count": 3, "name": "涨停过多"},
    ]
    pool = sc.lowbuy_sector_pool(scored)
    names = [s["name"] for s in pool]
    t.eq("低吸板块池数量", len(pool), 4)
    t.ok("低吸池含升温板块",
         all(n in names for n in ("升温1", "升温2", "升温3", "升温4")), str(names))
    t.ok("低吸池排除已涨停龙头", "已涨停龙头" not in names)
    t.ok("低吸池排除排名超限", "排名超限" not in names)
    t.ok("低吸池排除涨停过多", "涨停过多" not in names)


def check_seed(t: Suite, cfg: Config, mk: FakeMarket, sent: dict) -> dict:
    t.head("扫描 · 种子四步流（§9）")
    sc = screener_mod.Screener(cfg, mk)

    # 涨幅窗下限随最强板块自适应：固定 3% 在弱市里会把候选排空
    dyn = screener_mod.dynamic_min_chg
    t.eq("强市（最强板块 6%）下限保持 3.0%", dyn(6.0), 3.0)
    t.eq("边界：最强板块 5% 仍算强市", dyn(5.0), 3.0)
    t.eq("4%~5%：下限降至 2.5%", dyn(4.5), 2.5)
    t.eq("边界：最强板块 4% 降 0.5", dyn(4.0), 2.5)
    t.eq("边界：3.99% 落弱市地板", dyn(3.99), 2.0)
    t.eq("弱市（最强板块 3%）落地板 2.0%", dyn(3.0), 2.0)
    t.ok("地板 2.0% 不再下探（R:R 撑不住）",
         dyn(0.0) == 2.0 and dyn(-4.0) == 2.0, f"0%→{dyn(0.0)} -4%→{dyn(-4.0)}")
    t.eq("板块涨幅未知时不下调", dyn(None), 3.0)

    base_min = float(cfg.get("seed.strict_min_chg", 3.0))
    base_max = float(cfg.get("seed.strict_max_chg", 5.5))
    p_weak = screener_mod.tier_params(screener_mod.TIER_STRICT, cfg, 3.0)
    p_sprout = screener_mod.tier_params(screener_mod.TIER_SPROUT, cfg, 3.0)
    p_relaxed = screener_mod.tier_params(screener_mod.TIER_RELAXED, cfg, 3.0)
    p_mom = screener_mod.tier_params(screener_mod.TIER_MOMENTUM, cfg, 3.0)
    t.eq("严格档/萌芽档共享动态下限",
         (p_weak["min_chg"], p_sprout["min_chg"]), (2.0, 2.0))
    t.eq("热点降级档下限同步下调", p_relaxed["min_chg"], 2.0)
    t.eq("动量档不动态化（面向强势票）", p_mom["min_chg"],
         float(cfg.get("seed.momentum_min_chg", 5.0)))
    t.eq("下限下调不动严格档上限（窗口变宽）", p_weak["max_chg"], base_max)
    t.eq("不传板块涨幅时档位参数行为不变",
         screener_mod.tier_params(screener_mod.TIER_STRICT, cfg)["min_chg"], base_min)
    eve_mid = screener_mod.tier_params(screener_mod.TIER_EVE, cfg, 4.5)
    t.eq("前夕上限收到动态下限，不与严格窗重叠",
         (eve_mid["min_chg"], eve_mid["max_chg"]), (float(cfg.get("seed.eve_min_chg", 1.0)), 2.5))
    t.eq("强市下前夕窗保持 1%~3%",
         screener_mod.tier_params(screener_mod.TIER_EVE, cfg, 6.0)["max_chg"],
         float(cfg.get("seed.eve_max_chg", 3.0)))

    # 弱市回归：最强板块只涨 3.58% 的一天，2.86% 的前排票在固定 3% 下限里必被排空
    weak_members = [{"code": "600111", "name": "领涨一号", "chg": 5.10,
                     "turnover": 9.0, "cap_yi": 90.0, "rank": 1},
                    {"code": "600123", "name": "测试科技", "chg": 2.86,
                     "turnover": 8.5, "cap_yi": 120.0, "rank": 2}]
    weak_members += [{"code": f"6009{i:02d}", "name": f"弱势{i:02d}",
                      "chg": round(1.0 - i * 0.1, 2), "turnover": 2.0,
                      "cap_yi": 60.0, "rank": 3 + i} for i in range(8)]
    weak_sectors = [{"bk": "BK9001", "name": "弱市板块", "rank": 1, "chg": 3.58,
                     "limit_up_count": 0, "member_total": 10, "up_ratio": 1.0,
                     "mild_n": 1, "mild_ratio": 0.1, "total_score": 72.0,
                     "gate": "放宽", "members": weak_members}]
    weak_dyn = [c["code"] for c in sc.screen_tier(weak_sectors, screener_mod.TIER_STRICT,
                                                  max_sector_chg=3.58)]
    weak_fixed = [c["code"] for c in sc.screen_tier(weak_sectors, screener_mod.TIER_STRICT)]
    t.ok("弱市：2.86% 的前排票进入严格档", "600123" in weak_dyn, f"候选={weak_dyn}")
    t.ok("同一批数据在固定 3% 下限下被排空", "600123" not in weak_fixed,
         f"候选={weak_fixed}")

    # strongest_sector_chg / max_sector_chg 口径对齐：跳过严格档与动态窗口必须用同一个
    # 「最强板块涨幅」（排名表首位），不能一个 13.56% 一个 11.10%。
    _, _, notes_align = sc.screen_with_downgrade(weak_sectors, max_sector_chg=5.0,
                                                 strongest_sector_chg=7.0)
    t.ok("跳过严格档用 strongest_sector_chg（7.0%）而非 max_sector_chg（5.0%）",
         any("7.00%" in n and "跳过严格档" in n for n in notes_align),
         "；".join(notes_align))

    step1 = sc.rank_sectors()
    t.ok("第1步：板块池非空", bool(step1["top"]),
         f"入池 {len(step1['top'])} 个，合格 {len(step1.get('qualified') or [])} 个")
    top_names = [s["name"] for s in step1["top"]]
    t.ok("极热板块入池", HOT_NAME in top_names, f"top={top_names[:3]}")
    t.eq("最强板块涨幅回传", step1.get("strongest_sector_chg"),
         max(s["chg"] for s in SECTORS))
    t.eq("强市下温和票下限不变", step1.get("mild_chg_low"),
         float(cfg.get("seed.mild_chg_low", 3.0)))

    res = sc.seed_scan(sent=sent, include_eve=True, write_trace=True)
    win = res.get("dyn_window") or {}
    t.eq("扫描结果带动态窗口快照", (win.get("min_chg"), win.get("lowered")), (3.0, False))
    t.ok("扫描输出显示当前动态下限",
         "动态窗口：下限 3.0%" in seed_report.format_result(res, cfg),
         screener_mod.dyn_window_text(win))
    t.ok("扫描备注记下动态窗口",
         any("动态窗口" in n for n in (res.get("notes") or [])),
         "；".join(res.get("notes") or []))
    t.ok("四步流产出裁决", res["verdict"] in (screener_mod.VERDICT_TRADEABLE,
                                              screener_mod.VERDICT_PENDING,
                                              screener_mod.VERDICT_EMPTY),
         f"verdict={res['verdict']} 档位={res['tier']} 候选={res.get('candidates_n')}")
    codes = [e["code"] for e in (res["buyable"] + res["watch"] + res["near_miss"])]
    t.ok("目标股进入三档输出之一", TARGET in codes,
         f"可买={[e['code'] for e in res['buyable']]} "
         f"观察={[e['code'] for e in res['watch']]} "
         f"近失={[e['code'] for e in res['near_miss']]}")
    t.ok("可买档不超过上限", len(res["buyable"]) <= int(cfg.s("seed_max_output", 2)))
    t.ok("落选追溯已落盘", bool(res.get("trace")), f"trace={res.get('trace')}")

    # 候选明细：硬否决被 continue 丢弃后不进任何桶，只能靠这份明细看到淘汰原因
    t.eq("候选明细条数 = 初筛候选数", len(res.get("candidates") or []), res.get("candidates_n"))
    cand_codes = [c["code"] for c in (res.get("candidates") or [])]
    t.ok("跨板块去重：候选无重复代码", len(set(cand_codes)) == len(cand_codes),
         f"codes={cand_codes}")

    sec_ctx = {**{k: v for k, v in step1["top"][0].items() if k != "members"}, "found": True}
    mkcand = lambda code, name, chg: {
        "code": code, "name": name, "chg": chg, "sector": sec_ctx,
        "sector_name": sec_ctx.get("name"), "tier": screener_mod.TIER_STRICT,
        "pick": {"score": 70.0, "parts": {}}}
    vf = sc.veto_filter([mkcand("600111", "涨停一号", 9.95),
                         mkcand("600222", "涨停二号", 9.90),
                         mkcand(TARGET, TARGET_NAME, 5.20)], sent)
    det = screener_mod.finalize_candidates(vf["candidates"], vf["passed"])
    t.eq("3 只候选全进明细（含硬否决）", len(det), 3)
    t.ok("每条明细都带裁决与原因",
         all(d.get("verdict") and d.get("reason") for d in det),
         "；".join(f"{d['code']}[{d.get('verdict')}]" for d in det))
    hard = [d for d in det if d["verdict"] == screener_mod.CAND_HARD]
    t.eq("2 只涨停票 → 硬否决入明细", len(hard), 2)
    t.ok("硬否决原因带具体触发点", all("阈值" in (d.get("reason") or "") for d in hard),
         "；".join(d.get("reason") or "" for d in hard))
    fmt_det = seed_report.format_result({**res, "candidates": det, "candidates_n": len(det)}, cfg)
    t.ok("控制台候选明细每条都带原因行",
         all(f"        原因：{seed_report.cand_display_reason(d)}" in fmt_det for d in det),
         fmt_det[-20:] if len(fmt_det) > 20 else fmt_det)
    with_order = [d for d in det if d.get("order_price") is not None]
    t.ok("预审完成的候选明细含建议挂单价", len(with_order) >= 1,
         "；".join(f"{d['code']}:{d.get('order_price')}" for d in det))
    t.ok("控制台候选明细展示挂单价", "建议挂单价：" in fmt_det, fmt_det[-400:])
    soft_stub = {"code": "002141", "name": "贤丰控股", "verdict": screener_mod.CAND_SOFT,
                 "veto_labels": ["MA20 乖离过热"], "reason": ""}
    screener_mod._finalize_cand_reason(soft_stub)
    t.ok("软否决 reason 空时由 veto_labels 兜底",
         "MA20" in (soft_stub.get("reason") or ""),
         soft_stub.get("reason"))
    md = seed_report.render_md({**res, "candidates": det, "candidates_n": 3}, cfg)
    t.ok("SEED 报告含候选明细表且覆盖全部候选",
         "候选明细" in md and all(d["code"] in md for d in det),
         f"codes={[d['code'] for d in det]}")
    t.ok("SEED 报告候选明细含建议挂单价",
         "建议挂单价：" in md and any(d.get("order_price") is not None for d in det),
         md[-400:])
    t.ok("SEED 报告含共振六维逐项展开", "共振六维" in md, "")
    t.ok("共振六维含市值具体值", "市值 120.0亿" in md, "")
    t.ok("共振六维含量价结构条件与结果",
         "放量上涨" in md and "量比 1.80≥1.2" in md and "均线多头" in md, "")

    # 涨幅窗口复检：第 2 步按板块成分股的批量快照涨幅筛入，第 3 步拉到实时行情后
    # 要用最新涨幅再核一次；实时涨幅已移出窗口的候选不得再作为种子输出。
    old_q = mk.quotes.get(TARGET)
    mk.quotes[TARGET] = _quote(TARGET, TARGET_NAME, 12.00, 6.80, HOT_NAME,
                               high=12.20, low=11.50, open=11.60)
    try:
        cand_out = mkcand(TARGET, TARGET_NAME, 5.20)
        cand_out["win_min"], cand_out["win_max"] = 3.0, 5.5
        vf2 = sc.veto_filter([cand_out], sent)
        chg_out = [d for d in vf2["candidates"] if d["verdict"] == screener_mod.CAND_CHG_OUT]
        t.eq("实时涨幅移出窗口 → 不再作为种子输出",
             (len(chg_out), len(vf2["passed"]), len(vf2["soft"])), (1, 0, 0))
        t.ok("移出窗口原因带实时涨幅",
             chg_out and "6.80%" in (chg_out[0].get("reason") or ""),
             chg_out[0].get("reason") if chg_out else "无移出窗口明细")
    finally:
        mk.quotes[TARGET] = old_q
    return res


def check_plan_labels(t: Suite, cfg: Config, mk: FakeMarket, sent: dict) -> None:
    """给人看的计划提示必须带股票名。

    实测告警只印了 `['002882']`，还要再去查一遍这是哪只票。代码是给机器对齐的，
    planned_codes 的集合匹配语义不能改，所以另开 planned_labels；同时得盯住缺名字的
    情形——印成 "002882 None" 比光印代码更难看。
    """
    t.head("计划 · 用户可见提示带股票名")
    from .phases import IO
    from .runtime import runner

    plan_mod.save_plan({
        "version": plan_mod.PLAN_VERSION, "planned_date": utils.today_str(),
        "execute_date": utils.today_str(), "status": plan_mod.STATUS_PENDING,
        "items": [{"code": "002882", "name": "中元股份", "status": plan_mod.STATUS_PENDING},
                  {"code": "600312", "status": plan_mod.STATUS_PENDING}],
        "notes": [],
    }, cfg)
    cur = plan_mod.load_plan(cfg)
    labels = plan_mod.planned_labels(cur)
    t.eq("有 name → 代码 + 名称", labels[0], "002882 中元股份")
    t.eq("缺 name → 只回退到代码", labels[1], "600312")
    t.ok("任何一项都不带 None", all("None" not in s for s in labels), f"labels={labels}")
    t.eq("planned_codes 语义不变（纯代码，供集合匹配）",
         plan_mod.planned_codes(cur), ["002882", "600312"])
    t.ok("active_codes_equal 相同 code+execute_date 判等",
         plan_mod.active_codes_equal(cur, ["002882", "600312"],
                                     execute_date=utils.today_str()))
    t.ok("active_codes_equal 不同 code 判不等",
         not plan_mod.active_codes_equal(cur, ["002882"],
                                         execute_date=utils.today_str()))
    t.ok("active_codes_equal execute_date 不一致判不等（防旧计划误判）",
         not plan_mod.active_codes_equal(cur, ["002882", "600312"],
                                         execute_date="2020-01-01"))

    # 机器字段与展示字段各走一路：JSON 里的 plan_codes 不能因为排版好看而变形
    st = gates.status(sent, cfg)
    t.eq("status.plan_codes 仍是纯代码", st.get("plan_codes"), ["002882", "600312"])
    t.ok("今日状态行带股票名", "002882 中元股份" in gates.format_status(st),
         gates.format_status(st).splitlines()[3])

    # 门禁拦截文案：不在计划内时要说清“计划里到底是谁”
    gates.reset_state(cfg)
    g = gates.check_code_gate(TARGET, sent, cfg)
    detail = "；".join(b["detail"] for b in g.blocks if b["rule"] == "计划绑定")
    t.ok("计划绑定拦截文案含股票名", "002882 中元股份" in detail, detail or "未拦截")

    # 种子扫描无可买时的旧计划提醒（seed_max_output=0 强走“宁缺毋滥”分支）
    old_max = cfg.get("strategy.seed_max_output")
    cfg.set("strategy.seed_max_output", 0)
    io = IO(interactive=False, quiet=True)
    try:
        res = runner.seed_plan(cfg=cfg, market=mk, io=io, sent=sent, include_eve=False)
    finally:
        cfg.set("strategy.seed_max_output", old_max)
    runner.wait_backfill_done(timeout=120)
    t.eq("无可买 → 不写计划", res.get("plan"), None)
    warn = "\n".join(ln for ln in io.transcript if "仍存在未执行的旧计划" in ln)
    t.ok("旧计划提醒含股票名", "002882 中元股份" in warn, warn or "未出现提醒")
    t.ok("旧计划提醒不再是裸代码列表", "['002882']" not in warn, warn)

    plan_mod.clear_plan(cfg)
    gates.reset_state(cfg)


def check_plan_clear(t: Suite, cfg: Config) -> None:
    """plan-clear 必须真的存在，并且把旧计划清到底。

    种子扫描在“今日无可买”时会叫用户去执行 plan-clear，提示里点名的命令不存在
    比不提示更坏。这里同时盯住两件事：子命令注册到了 argparse，以及清除后
    is_valid_today 真的翻成假（否则计划绑定门禁还会拿旧计划放行）。
    """
    t.head("计划 · plan-clear 清除旧计划")
    from .runtime import cli

    args = cli.build_parser().parse_args(["plan-clear"])
    t.eq("plan-clear 已注册到 argparse", getattr(args, "func", None), cli.cmd_plan_clear)

    plan_mod.save_plan({
        "version": plan_mod.PLAN_VERSION, "planned_date": utils.today_str(),
        "execute_date": utils.today_str(), "status": plan_mod.STATUS_PENDING,
        "items": [{"code": "002882", "name": "中元股份", "status": plan_mod.STATUS_PENDING},
                  {"code": "600312", "status": plan_mod.STATUS_READY}],
        "notes": [],
    }, cfg)
    buf = io_mod.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = cli.main(["plan-clear"])
    out = buf.getvalue()
    t.eq("plan-clear 退码 0", rc, 0)
    t.ok("确认信息带代码与名称", "已清除旧计划：002882 中元股份" in out,
         out.strip() or "（无输出）")
    t.ok("确认信息覆盖 ready_exec 项", "600312" in out, out.strip())

    cleared = plan_mod.load_plan(cfg)
    t.eq("整单状态 → cleared", cleared.get("status"), plan_mod.STATUS_CLEARED)
    t.eq("无残留待执行项", plan_mod.active_items(cleared), [])
    t.ok("记下了清除时间", bool(cleared.get("cleared_at")), str(cleared.get("cleared_at")))
    t.ok("清除理由写入备注",
         any("清除" in n for n in cleared.get("notes", [])), str(cleared.get("notes")))
    t.ok("清除后今日计划失效", not plan_mod.is_valid_today(cleared, cfg))

    # 空计划下重跑不能报错，也不能谎称清了东西
    buf2 = io_mod.StringIO()
    with contextlib.redirect_stdout(buf2):
        rc2 = cli.main(["plan-clear"])
    out2 = buf2.getvalue()
    t.eq("重跑仍退码 0", rc2, 0)
    t.ok("无计划时明确告知", "当前无待清除计划" in out2, out2.strip() or "（无输出）")
    t.ok("无计划时不报已清除", "已清除旧计划" not in out2, out2.strip())

    gates.reset_state(cfg)


def check_plan_check_clear_prompt(t: Suite, cfg: Config) -> None:
    """计划复核后的清除询问：只在真过期时弹，而且必须可以拒绝。

    这里盯三件事：过期判定不能误伤今日有效计划（否则复核完就把可执行计划
    问掉了）、答 y 才真清（且 is_valid_today 翻假）、非交互下不能阻塞也不能擅自改盘。
    """
    t.head("计划 · plan-check 过期清除询问")
    from .phases import IO
    from .runtime import cli

    def seed(execute_date: str, status: str) -> None:
        plan_mod.save_plan({
            "version": plan_mod.PLAN_VERSION, "planned_date": utils.today_str(),
            "execute_date": execute_date, "status": status,
            "items": [{"code": "002882", "name": "中元股份", "status": plan_mod.STATUS_PENDING}],
            "notes": [],
        }, cfg)

    yesterday = utils.today_str(utils.prev_trading_day())

    # 1. 今日有效计划：不弹提示
    seed(utils.today_str(), plan_mod.STATUS_PENDING)
    valid = plan_mod.load_plan(cfg)
    t.ok("今日有效计划不算过期", not cli._plan_expired(valid, cfg))
    io = IO(answers={"plan_clear": "y"}, quiet=True)
    t.ok("有效计划不询问清除", cli._offer_clear_expired_plan(cfg, io) is False)
    t.ok("有效计划复核后仍在", plan_mod.is_valid_today(plan_mod.load_plan(cfg), cfg))

    # 2. 执行日已过 + 答 y → 真清
    seed(yesterday, plan_mod.STATUS_PENDING)
    stale = plan_mod.load_plan(cfg)
    t.ok("执行日已过 → 过期", cli._plan_expired(stale, cfg))
    io = IO(answers={"plan_clear": "y"}, quiet=True)
    t.ok("答 y 执行清除", cli._offer_clear_expired_plan(cfg, io) is True)
    log = "\n".join(io.transcript)
    t.ok("询问文案点明已过期", "已过期" in log, log or "（无输出）")
    t.ok("确认信息带代码与名称", "已清除旧计划：002882 中元股份" in log, log)
    cleared = plan_mod.load_plan(cfg)
    t.eq("整单状态 → cleared", cleared.get("status"), plan_mod.STATUS_CLEARED)
    t.eq("无残留待执行项", plan_mod.active_items(cleared), [])
    t.ok("清除后今日计划失效", not plan_mod.is_valid_today(cleared, cfg))
    t.ok("已清除计划不再重复询问", not cli._plan_expired(cleared, cfg))

    # 3. 计划作废 + 答 n → 原状不动
    seed(utils.today_str(), plan_mod.STATUS_INVALID)
    io = IO(answers={"plan_clear": "n"}, quiet=True)
    t.ok("作废计划依旧询问", cli._plan_expired(plan_mod.load_plan(cfg), cfg))
    t.ok("答 n 不清除", cli._offer_clear_expired_plan(cfg, io) is False)
    t.ok("拒绝后告知保留", "已保留计划" in "\n".join(io.transcript), str(io.transcript))
    t.eq("拒绝后状态不变", plan_mod.load_plan(cfg).get("status"), plan_mod.STATUS_INVALID)

    # 4. 非交互（脚本调用）：不阻塞、不误删
    io = IO(interactive=False, quiet=True)
    t.ok("非交互不清除", cli._offer_clear_expired_plan(cfg, io) is False)
    t.eq("非交互不改盘", plan_mod.load_plan(cfg).get("status"), plan_mod.STATUS_INVALID)

    plan_mod.clear_plan(cfg)
    gates.reset_state(cfg)


def check_plan_recheck(t: Suite, cfg: Config) -> None:
    """计划复核的「共振分不足」必须指出具体哪一维/门槛变化，而非只报 6<7。

    复核输出如果只说「共振分 6 < 当前门槛 7」，复盘时无从知道是门槛涨了还是
    板块强度掉了。这里直接喂一组旧/新六维给 check_item，盯住展开文案。
    """
    t.head("计划 · 共振分不足展开到维度")
    dims = [
        {"no": 1, "name": "板块强度", "score": 2, "max": 2},
        {"no": 2, "name": "大盘趋势", "score": 1, "max": 1},
        {"no": 3, "name": "消息面", "score": 1, "max": 1},
        {"no": 4, "name": "市值区间", "score": 2, "max": 2},
        {"no": 5, "name": "量价结构", "score": 2, "max": 2},
        {"no": 6, "name": "止损结构", "score": 1, "max": 1},
    ]
    item = {
        "ref_price": 12.0,
        "snapshot": {
            "price": 12.0, "pass_threshold": 6,
            "scoring_dims": dims, "sector_rank": 1,
            "identity_tier": "龙头", "bias_ma20": 2.0,
        },
    }
    new_dims = [dict(d) for d in dims]
    new_dims[0]["score"] = 1  # 板块强度 2→1
    ev = {
        "veto": {},
        "quote": {"price": 12.0},
        "sector": {"rank": 1},
        "pass_threshold": 7,
        "total_score": 6,
        "levels": {"odds": 2.5},
        "identity": {"tier": "龙头"},
        "ind": {"bias_ma20": 3.0},
        "intraday": 0.5,
        "scoring": {"dims": new_dims},
    }
    changes = plan_mod.check_item(item, ev, cfg)
    kinds = sorted({c["kind"] for c in changes})
    t.eq("只触发共振分不足", kinds, ["共振分不足"])
    detail = changes[0]["detail"]
    t.ok("详情含维度变化（板块强度 2→1）", "板块强度 2→1" in detail, detail)
    t.ok("详情含门槛变化（6→7）", "门槛 6→7" in detail, detail)


def check_plan_buy_remove(t: Suite, cfg: Config, mk: FakeMarket) -> None:
    """计划买入（走持仓逻辑）+ 单条删除计划项。"""
    from .phases import IO
    from .runtime import runner

    t.head("计划 · 买入与单条删除")
    plan_mod.clear_plan(cfg)
    portfolio.remove_position(TARGET, cfg)
    plan_mod.save_plan({
        "version": plan_mod.PLAN_VERSION, "planned_date": utils.today_str(),
        "execute_date": utils.today_str(), "status": plan_mod.STATUS_PENDING,
        "items": [{"code": TARGET, "name": TARGET_NAME, "ref_price": 10.0,
                   "sl_pct": 6.0, "tp_pct": 15.0, "status": plan_mod.STATUS_PENDING},
                  {"code": "600999", "name": "待删票", "ref_price": 5.0,
                   "status": plan_mod.STATUS_PENDING}],
        "notes": [],
    }, cfg)

    io = IO(interactive=False, quiet=True)
    pos = runner.buy_plan_item(TARGET, 500, 10.0, cfg=cfg, market=mk, io=io)
    t.ok("计划买入生成持仓", pos is not None)
    t.eq("持仓股数按输入", pos["shares"], 500)
    t.eq("止损止盈沿用计划", (pos["sl_pct"], pos["tp_pct"]), (6.0, 15.0))
    item = plan_mod.find_item(plan_mod.load_plan(cfg), TARGET)
    t.eq("计划项标记 executed", item["status"], plan_mod.STATUS_EXECUTED)

    plan_mod.remove_item("600999", cfg)
    item2 = plan_mod.find_item(plan_mod.load_plan(cfg), "600999")
    t.eq("单条删除标记 removed", item2["status"], plan_mod.STATUS_REMOVED)
    t.eq("删除后不再 active", plan_mod.active_items(plan_mod.load_plan(cfg)), [])

    portfolio.remove_position(TARGET, cfg)
    plan_mod.clear_plan(cfg)


def check_leader_relax(t: Suite, cfg: Config) -> None:
    """龙头 -1 是门槛公式的一部分，但防守 +1 不被龙头 -1 抵消。

    陕西黑猫实例：防守市（情绪 47）里龙头 6/6 仍被选为可买——因为防守 +1 被龙头
    -1 抵消，门槛回到 6，防守等于没收紧。修法是龙头 -1 先算、防守 +1 后算，
    防守市里龙头也要 7 分卡。
    """
    t.head("门槛 · 龙头 -1 不抵消防守 +1")
    leader = {"tier": ident_mod.TIER_LEADER, "score": 70.0}
    follower = {"tier": ident_mod.TIER_FOLLOW, "score": 50.0}
    defend = {"stance": sent_mod.STANCE_DEFEND}

    th = preflight.effective_threshold(leader, defend, cfg=cfg)
    t.eq("防守姿态下龙头门槛 7（防守不抵消）", th["threshold"], 7)
    t.ok("防守 +1 留痕在 notes", any("防守姿态 +1" in n for n in th["notes"]), str(th["notes"]))

    th2 = preflight.effective_threshold(follower, defend, cfg=cfg)
    t.eq("防守姿态下跟风门槛 7（不 -1）", th2["threshold"], 7)

    th3 = preflight.effective_threshold(leader, None, cfg=cfg)
    t.eq("无防守时龙头门槛不破地板 → 6", th3["threshold"], 6)

    # 全链路：evaluate 对龙头在防守姿态的门槛为 7（龙头 -1 不抵消防守 +1）
    ev = preflight.evaluate(TARGET, FakeMarket(cfg), cfg, sent=defend)
    t.eq("evaluate 对龙头在防守姿态的门槛为 7", ev["pass_threshold"], 7)


def check_menu(t: Suite, cfg: Config) -> None:
    """菜单：默认只印四条建议；顶层压到约 10 项，其余收进子菜单。

    分组表与子菜单都是手工维护的，日后加/挪一个菜单项很容易忘了归组或漏掉
    功能——那个功能就从界面上消失，而且不报错。这里把两边对齐当成硬约束。
    """
    import datetime as _dt

    from .runtime import cli
    from .core.timing import Timing

    t.head("菜单 · 分组与时段建议")

    keys = [k for k, _, _ in cli.MENU]
    grouped = [k for _, ks in cli.MENU_GROUPS for k in ks]
    t.eq("顶层约 11 项", len(keys), 11)
    t.eq("顶层分组总数等于菜单项数", len(grouped), len(keys))
    t.ok("顶层分组无重复", len(set(grouped)) == len(grouped))
    t.ok("顶层分组无遗漏", set(grouped) == set(keys),
         f"缺 {sorted(set(keys) - set(grouped))} 多 {sorted(set(grouped) - set(keys))}")

    # 子菜单引用必须都真实存在，且全部功能一个不少（顶层 + 子菜单合并后）。
    submenu_refs = [av[1] for _, _, av in cli.MENU if av[0] == "__submenu__"]
    t.ok("子菜单引用都存在", set(submenu_refs) <= set(cli.SUBMENUS),
         f"引用 {submenu_refs} 缺失 {sorted(set(submenu_refs) - set(cli.SUBMENUS))}")
    expect_subs = {"计划", "准入", "持仓", "复盘工具", "配置与维护"}
    t.eq("五组子菜单齐全", set(cli.SUBMENUS), expect_subs)
    all_argv = [av[0] for _, _, av in cli.MENU if av[0] != "__submenu__"]
    for sub in cli.SUBMENUS.values():
        all_argv += [av[0] for _, _, av in sub]
    expect = {"weather", "status", "seed-show", "winrate-scan", "plan-check", "__plan__",
              "run", "pos", "__close__", "watch", "review", "accum", "trace",
              "followthrough", "trades", "stats", "outcomes", "weekly",
              "weekly-email", "retrospective",
              "__pos_add__", "__pos_rm__",
              "__confirm__", "__eval__", "config", "setup", "setup-email", "setup-notify",
              "selftest", "launchd", "plan-clear", "menubar"}
    t.eq("32 项功能一个不少", sorted(set(all_argv)), sorted(expect))

    # 时段→建议：每个时段都得有东西可做，且不超过四条（否则就又回到平铺）。
    real_now = utils.now
    try:
        for stamp in ("2026-08-03 09:00", "2026-08-03 10:05", "2026-08-03 10:40",
                      "2026-08-03 12:17", "2026-08-03 14:10", "2026-08-03 14:50",
                      "2026-08-03 16:30", "2026-08-02 16:30"):
            fake = _dt.datetime.strptime(stamp, "%Y-%m-%d %H:%M")
            utils.now = lambda when=None, _f=fake: _f
            ks = cli.suggest_keys(Timing(cfg), cfg)
            t.ok(f"{stamp} 建议 1-4 条且均合法",
                 1 <= len(ks) <= 4 and len(set(ks)) == len(ks) and all(k in keys for k in ks),
                 f"got={ks}")

        # 非交易日不能推荐新开：门禁必定拦回，推了就是领着人撞墙。
        holiday = _dt.datetime(2026, 8, 2, 16, 30)
        utils.now = lambda when=None, _f=holiday: _f
        t.ok("非交易日不推荐准入评估", "6" not in cli.suggest_keys(Timing(cfg), cfg))

        # 买入窗口必须推荐准入评估：一天就这 45 分钟能新开。
        window = _dt.datetime(2026, 8, 3, 14, 10)
        utils.now = lambda when=None, _f=window: _f
        t.ok("买入窗口推荐准入评估", "6" in cli.suggest_keys(Timing(cfg), cfg))
    finally:
        utils.now = real_now

    labels = {k: label for k, label, _ in cli.MENU}
    t.ok("菜单 3 为只读 SEED", "只读" in labels.get("3", ""))
    t.ok("菜单 4 为胜率选股", "胜率选股" in labels.get("4", ""))
    import os as _os
    from types import SimpleNamespace
    args = SimpleNamespace(force=False, no_eve=False, no_plan=False, strict_window=False)
    old = _os.environ.get("TEA_LAUNCHD")
    try:
        _os.environ.pop("TEA_LAUNCHD", None)
        t.eq("非 launchd 拒绝 seed-plan", cli.cmd_seed_plan(args, cfg), 1)
        _os.environ["TEA_LAUNCHD"] = "1"
        # 不真跑扫描，只验证守卫放行（会联网/很慢）；守卫已测，此处恢复环境即可
    finally:
        if old is None:
            _os.environ.pop("TEA_LAUNCHD", None)
        else:
            _os.environ["TEA_LAUNCHD"] = old


def check_end_to_end(t: Suite, cfg: Config, mk: FakeMarket, sent: dict) -> None:
    t.head("主流程 · run_once 端到端（§14 验收 1）")
    from .runtime import runner
    from .phases import IO

    gates.reset_state(cfg)
    portfolio.set_capital(100000.0, cfg)
    ev = preflight.evaluate(TARGET, mk, cfg, sent=sent, has_news=True)
    t.eq("预审裁决 PASS", ev["verdict"], preflight.VERDICT_PASS)
    t.ok("共振分 ≥ 有效门槛", (ev["total_score"] or 0) >= (ev["pass_threshold"] or 99),
         f"{ev['total_score']}/{ev['pass_threshold']}")

    plan_mod.write_plan([ev], cfg, planned_date=utils.today_str(),
                        execute_date=utils.today_str())
    t.ok("今日计划有效", plan_mod.is_valid_today(plan_mod.load_plan(cfg), cfg))

    io = IO(answers={"code": TARGET, "has_news": True, "confirm_buy": True},
            interactive=False, quiet=True)
    out = runner.run_once(capital=100000.0, cfg=cfg, market=mk, io=io,
                          require_window=False, sent=sent)
    t.eq("最终决策 BUY", out["decision"], "BUY")
    t.eq("流程走完 4 个阶段", out["stage"], runner.STAGE_DONE)
    t.ok("报告已存档", bool(out.get("report_path")), f"{out.get('report_path')}")

    ps = portfolio.positions(cfg)
    t.eq("灰度仓已记录", len(ps), 1)
    if ps:
        sz = out["ctx"]["sizing"]
        t.eq("持仓股数 = 灰度股数", ps[0]["shares"], sz["gray_shares"])
        t.ok("确认仓待补", int(ps[0]["confirm_shares"]) > 0,
             f"confirm={ps[0]['confirm_shares']}")
    t.eq("单日新开计数 +1", gates.load_state(cfg).get("new_opens"), 1)
    t.eq("计划标记 executed",
         (plan_mod.find_item(plan_mod.load_plan(cfg), TARGET) or {}).get("status"),
         plan_mod.STATUS_EXECUTED)

    # 同一天第二次买入应被单日新开门禁拦下
    io2 = IO(answers={"code": TARGET, "has_news": True, "confirm_buy": True},
             interactive=False, quiet=True)
    out2 = runner.run_once(capital=100000.0, cfg=cfg, market=mk, io=io2,
                           require_window=False, sent=sent)
    t.ok("当日第二次评估被门禁拦截", out2["decision"] in ("REJECT", "CANCEL"),
         f"decision={out2['decision']} stage={out2['stage']}")

    # 确认仓 + 平仓闭环
    io3 = IO(interactive=False, quiet=True)
    pos = runner.confirm_position(TARGET, 12.5, cfg, mk, io3)
    t.ok("确认仓补足到满仓", bool(pos) and pos.get("stage") == portfolio.STAGE_FULL,
         f"shares={(pos or {}).get('shares')}")
    rec = runner.close_trade(TARGET, 13.5, "止盈", cfg, mk, io3)
    t.ok("平仓写入流水", bool(rec) and rec.get("pnl") is not None,
         f"pnl={(rec or {}).get('pnl')} R={(rec or {}).get('r_multiple')}")
    t.eq("持仓已清空", len(portfolio.positions(cfg)), 0)


def check_followthrough(t: Suite, cfg: Config) -> None:
    """跟涨样本：T+1 未回填计数 + (date, code) 去重 + 轨道升级保留。"""
    t.head("跟涨样本 · T+1 回填提示与去重")
    recs = [
        {"date": "2026-08-08", "code": "600001", "name": "历史未回填",
         "next_chg": None, "result": None},
        {"date": "2026-08-09", "code": "600002", "name": "历史已回填",
         "next_chg": 3.5, "result": "win", "chg_t2": 3.8, "result_t2": "win",
         "chg_t3": 4.0, "result_t3": "win", "chg_t5": 4.0, "result_t5": "win",
         "pick_close": 10.0, "base_close": 10.0, "base_entry": 10.0,
         "lowc_t3": -2.0, "highc_t3": 3.0,
         "backfill_ver": ft_mod.BACKFILL_VER},
        {"date": utils.today_str(), "code": "600003", "name": "今日待回填",
         "next_chg": None, "result": None},
    ]
    ft_mod.save_records(recs, cfg)
    t.eq("未回填数只算历史日期（跳过今日）", ft_mod.pending_backfill(cfg), 1)

    r_dup = ft_mod.record_seed([{"code": "600001", "name": "历史未回填", "price": 10.0}],
                               cfg, date="2026-08-08")
    t.eq("record_seed 对已存在 (date,code) 去重跳过",
         r_dup, {"added": 0, "skipped": 1, "updated": 0})

    r_new = ft_mod.record_seed([{"code": "600999", "name": "新样本", "price": 20.0}],
                               cfg, date="2026-08-10")
    t.eq("record_seed 新 (date,code) 正常落盘",
         r_new, {"added": 1, "skipped": 0, "updated": 0})
    t.eq("新增后未回填历史数 +1", ft_mod.pending_backfill(cfg), 2)

    # 轨道升级：同一 (date, code) 先落低优先级轨道、午后升级为「可买」，应保留「可买」。
    r1 = ft_mod.record_seed([{"code": "600888", "name": "升级票", "price": 5.0,
                              "track": "观察轨", "tier": "热点降级档", "stage": "突破"}],
                            cfg, date="2026-08-11")
    t.eq("先落观察轨", r1, {"added": 1, "skipped": 0, "updated": 0})
    r2 = ft_mod.record_seed([{"code": "600888", "name": "升级票", "price": 5.1,
                              "track": "可买", "tier": "热点降级档", "stage": "突破"}],
                            cfg, date="2026-08-11")
    t.eq("后升级为可买", r2, {"added": 0, "skipped": 0, "updated": 1})
    up = next(r for r in ft_mod.load_records(cfg) if r.get("code") == "600888")
    t.eq("轨道升级为可买", up.get("track"), "可买")
    t.eq("升级后价格更新", up.get("close"), 5.1)

    # 反向：可买 → 观察轨 不应降级
    r3 = ft_mod.record_seed([{"code": "600888", "name": "升级票", "price": 5.0,
                              "track": "观察轨"}], cfg, date="2026-08-11")
    t.eq("可买不降级回观察轨", r3, {"added": 0, "skipped": 1, "updated": 0})
    up2 = next(r for r in ft_mod.load_records(cfg) if r.get("code") == "600888")
    t.eq("轨道仍为可买", up2.get("track"), "可买")

    # scan_anchor 幂等：manual 首扫 → primary 同轨道应覆盖；primary 不被 manual 覆盖
    from tea.screening.scan_anchor import (
        ANCHOR_MANUAL, ANCHOR_PRIMARY, ANCHOR_WINRATE,
        should_write_canonical_scan_details,
    )
    r_am = ft_mod.record_seed([{"code": "601001", "name": "锚点票", "price": 9.0,
                                "track": "观察轨"}],
                              cfg, date="2026-08-14", scan_anchor=ANCHOR_MANUAL)
    t.eq("manual 首扫落盘", r_am, {"added": 1, "skipped": 0, "updated": 0})
    r_ap = ft_mod.record_seed([{"code": "601001", "name": "锚点票", "price": 9.5,
                                "track": "观察轨"}],
                              cfg, date="2026-08-14", scan_anchor=ANCHOR_PRIMARY)
    t.eq("primary 覆盖 manual 同轨道", r_ap, {"added": 0, "skipped": 0, "updated": 1})
    ap = next(r for r in ft_mod.load_records(cfg) if r.get("code") == "601001")
    t.eq("primary 快照价", ap.get("close"), 9.5)
    t.eq("scan_anchor 落盘", ap.get("scan_anchor"), ANCHOR_PRIMARY)
    r_am2 = ft_mod.record_seed([{"code": "601001", "name": "锚点票", "price": 8.0,
                                 "track": "观察轨"}],
                               cfg, date="2026-08-14", scan_anchor=ANCHOR_MANUAL)
    t.eq("manual 不能覆盖 primary", r_am2, {"added": 0, "skipped": 1, "updated": 0})
    r_wr = ft_mod.record_seed([{"code": "601001", "name": "锚点票", "price": 7.0,
                                "track": "可买", "mode": "winrate"}],
                              cfg, date="2026-08-14", scan_anchor=ANCHOR_WINRATE)
    t.eq("winrate 不能覆盖 rule", r_wr, {"added": 0, "skipped": 1, "updated": 0})
    rich = {"candidates": [{}], "buyable": [{}], "candidates_n": 1, "veto_passed_n": 1}
    empty = {"candidates": [], "buyable": [], "candidates_n": 0}
    t.ok("空扫不覆盖有效 scan_details",
         not should_write_canonical_scan_details(empty, rich, ANCHOR_MANUAL))
    t.ok("primary 可覆盖 manual scan_details",
         should_write_canonical_scan_details(rich, empty, ANCHOR_PRIMARY))

    # 新字段：市场天气 + 六维共振拆解随样本落盘（供「选了3天全跌」归因）
    r4 = ft_mod.record_seed([{
        "code": "600787", "name": "字段票", "price": 6.0, "track": "可买",
        "tier": "严格档", "stage": "突破", "total_score": 6, "pass_threshold": 6,
        "scoring_dims": [{"name": "板块强度", "score": 2, "max": 2}],
        "market_score": 47.0, "market_stance": "防守", "market_ma20_above": False,
        "bias_ma20": 12.5, "atr_pct": 5.2, "vol_ratio": 1.8,
        "bb_mid": 10.5, "bb_upper": 11.2, "bb_lower": 9.8,
        "bb_pct_b": 0.75, "bb_bandwidth": 22.9,
        "turnover": 9.5, "intraday": 0.72,
        "amount_yi": 12.0, "cap_yi": 150.0, "rank_pct": 0.15,
        "odds": 2.4, "veto_labels": ["接近涨停", "分时偏高"],
        # 回填结果显式落好：save_records 会把磁盘上其它未回填样本一并算进 pending，
        # 这里不给 result 会让后面「pending 归零」的断言依赖执行顺序。
        "result": "loss", "next_chg": -1.0, "chg_t5": -2.0,
    }], cfg, date="2026-08-12")
    t.eq("带市场/维度字段的样本落盘", r4, {"added": 1, "skipped": 0, "updated": 0})
    f = next(r for r in ft_mod.load_records(cfg) if r.get("code") == "600787")
    t.eq("六维共振随样本落盘", (f.get("scoring_dims") or [{}])[0].get("name"), "板块强度")
    t.eq("市场姿态随样本落盘", f.get("market_stance"), "防守")
    t.eq("大盘趋势随样本落盘", f.get("market_ma20_above"), False)
    t.eq("乖离随样本落盘", f.get("bias_ma20"), 12.5)
    t.eq("布林中轨随样本落盘", f.get("bb_mid"), 10.5)
    t.eq("布林上轨随样本落盘", f.get("bb_upper"), 11.2)
    t.eq("%B 随样本落盘", f.get("bb_pct_b"), 0.75)
    t.eq("ATR%随样本落盘", f.get("atr_pct"), 5.2)
    t.eq("量比随样本落盘", f.get("vol_ratio"), 1.8)
    t.eq("换手随样本落盘", f.get("turnover"), 9.5)
    t.eq("分时位随样本落盘", f.get("intraday"), 0.72)
    t.eq("成交额随样本落盘", f.get("amount_yi"), 12.0)
    t.eq("市值随样本落盘", f.get("cap_yi"), 150.0)
    t.eq("板块内排名占比随样本落盘", f.get("rank_pct"), 0.15)
    t.eq("盈亏比随样本落盘", f.get("odds"), 2.4)
    t.eq("否决原因随样本落盘", f.get("veto_labels"), ["接近涨停", "分时偏高"])

    # 低吸/胜率字段必须落盘（否则样本计数永远为 0）
    r5 = ft_mod.record_seed([{
        "code": "600654", "name": "低吸字段票", "price": 8.0, "track": "前夕观察轨",
        "lowbuy": True, "winrate_score": 4, "mode": "rule",
        "ma_bull": True, "above_ma20": True, "sector_chg": 3.2,
        "sl_pct": 4.0, "tp_pct": 10.0,
        "pick_sector_bk": "BK001", "pick_sector_name": "入选测试板", "pick_sector_rank": 2,
    }], cfg, date="2026-08-13")
    t.eq("低吸/胜率字段样本落盘", r5, {"added": 1, "skipped": 0, "updated": 0})
    f5 = next(r for r in ft_mod.load_records(cfg) if r.get("code") == "600654")
    t.eq("lowbuy 标签落盘", f5.get("lowbuy"), True)
    t.eq("winrate_score 落盘", f5.get("winrate_score"), 4)
    t.eq("mode 落盘", f5.get("mode"), "rule")
    t.eq("ma_bull 落盘", f5.get("ma_bull"), True)
    t.eq("above_ma20 落盘", f5.get("above_ma20"), True)
    t.eq("sector_chg 落盘", f5.get("sector_chg"), 3.2)
    t.eq("sl_pct 落盘", f5.get("sl_pct"), 4.0)
    t.eq("tp_pct 落盘", f5.get("tp_pct"), 10.0)
    t.eq("pick_sector_bk 落盘", f5.get("pick_sector_bk"), "BK001")
    t.eq("pick_sector_name 落盘", f5.get("pick_sector_name"), "入选测试板")
    t.eq("pick_sector_rank 落盘", f5.get("pick_sector_rank"), 2)

    # 多周期回填：T+1/T+2/T+3/T+5 一次算好
    # 日期取第 12 根，chg_pct 要与「第 12 根相对前一根实际涨幅」对上（0.06/10.66）：
    # 回填只在涨幅能对上收盘时才对推选票价，写 5.0 会被判为「涨幅不是当天的」而不推。
    d = _end_dates(30)[12]
    ft_mod.save_records([{"date": d, "code": "600778", "name": "多周期样本",
                          "next_chg": None, "result": None, "chg_pct": 0.56}],
                        cfg, merge_disk=False)
    mk = FakeMarket(cfg)
    upd = ft_mod.update_results(mk, cfg)
    t.ok("多周期回填了记录", upd.get("updated", 0) >= 1, str(upd))
    rec = next(r for r in ft_mod.load_records(cfg) if r.get("code") == "600778")
    t.ok("T+1 已回填", rec.get("next_chg") is not None, str(rec))
    t.ok("T+3 已回填", rec.get("chg_t3") is not None, str(rec))
    t.ok("T+5 已回填", rec.get("chg_t5") is not None, str(rec))
    # 选票价 P 与记录日收盘 C 是两个基准：P 用收盘 /(1+涨幅) 推回，T+N 按收盘算，
    # 否则「从选票价算起」会把涨幅整体抬高。回推价不能抢在真实成交价前覆盖。
    t.eq("回填补上记录日真实收盘", rec.get("close"), 10.72)
    t.eq("无 pick_close 时按涨幅回推选票价", rec.get("pick_close"), 10.66)
    t.eq("回推价标注来源与涨幅所属日",
         (rec.get("pick_price_basis"), rec.get("chg_day_date")),
         ("prev_close_proxy", d))
    t.eq("T+1 以当日收盘为基准", rec.get("next_chg"), 0.56)
    t.ok("T+1 < T+3 < T+5（构造上行K线）",
         rec["next_chg"] < rec["chg_t3"] < rec["chg_t5"],
         f"t1={rec.get('next_chg')} t3={rec.get('chg_t3')} t5={rec.get('chg_t5')}")
    # result_t3 独立于 result：result 按 T+1 ≥ 3% 判，result_t3 按 T+3 > 0 判
    t.ok("T+3 成败单独落盘", rec.get("result_t3") in ("win", "loss"), str(rec.get("result_t3")))
    t.eq("T+3 上行 → result_t3 = win", rec.get("result_t3"), "win")
    # 没记止损价的样本不模拟成交，避免出一列看似精确的假收益
    t.eq("无 sl_pct 不模拟成交", rec.get("exit_t3"), None)
    t.eq("成交模拟函数：止损优先", ft_mod._simulate_exit(
        [{"low": 9.3, "high": 12.0, "close": 11.8}], 10.0, 6.0, 15.0), -6.0)
    t.eq("成交模拟函数：触止盈", ft_mod._simulate_exit(
        [{"low": 9.9, "high": 11.6, "close": 11.5}], 10.0, 6.0, 15.0), 15.0)
    t.eq("成交模拟函数：都没触发按期末收盘", ft_mod._simulate_exit(
        [{"low": 9.9, "high": 10.4, "close": 10.3}], 10.0, 6.0, 15.0), 3.0)
    t.eq("成交模拟函数：无止损价返回空", ft_mod._simulate_exit(
        [{"low": 9.3, "high": 12.0, "close": 11.8}], 10.0, None, None), None)

    # 阶段 B 样本盘点：按 板块排名桶×阶段×档位×身份分桶 聚合，找最大桶
    ft_mod.save_records([
        {"date": "2026-08-15", "code": "600901", "name": "桶A1", "sector_rank": 1,
         "identity_score": 90.0, "stage": "过热", "tier": "热点降级档", "result": "win"},
        {"date": "2026-08-16", "code": "600902", "name": "桶A2", "sector_rank": 2,
         "identity_score": 91.0, "stage": "过热", "tier": "热点降级档", "result": "loss"},
        {"date": "2026-08-17", "code": "600903", "name": "桶A3", "sector_rank": 3,
         "identity_score": 88.0, "stage": "过热", "tier": "热点降级档", "result": "win"},
        {"date": "2026-08-18", "code": "600904", "name": "桶B1", "sector_rank": 9,
         "identity_score": 60.0, "stage": "突破", "tier": "严格档", "result": "loss"},
    ], cfg, merge_disk=False)
    st = ft_mod.stage_b_bucket_stats(cfg, min_samples=3)
    t.eq("阶段B最大桶样本", st["max_n"], 3)
    # 失效样本不进归因：同一只票标 legacy 后桶计数不应变化
    recs_legacy = [dict(r) for r in ft_mod.load_records(cfg)]
    for r in recs_legacy:
        if r.get("code") == "600901":
            r["data_status"] = ft_mod.STATUS_LEGACY
    ft_mod.save_records(recs_legacy, cfg)
    st_lg = ft_mod.stage_b_bucket_stats(cfg, min_samples=3)
    t.eq("失效样本排除出桶统计", st_lg["max_n"], 2)
    t.eq("失效样本身份可读", ft_mod.data_health(cfg)["legacy"], 1)
    for r in recs_legacy:
        r.pop("data_status", None)
    ft_mod.save_records(recs_legacy, cfg)
    t.ok("阶段B最大桶达标（3≥3）", st["ready"])
    t.ok("阶段B最大桶键正确", st["max_bucket"].startswith("1-3 / 过热 / 热点降级档 / 85-93"),
         st["max_bucket"])
    st2 = ft_mod.stage_b_bucket_stats(cfg, min_samples=5)
    t.eq("阶段B未达标时还差条数", st2["threshold"] - st2["max_n"], 2)
    t.ok("阶段B未达标判定", not st2["ready"])

    # 低吸样本计数：lowbuy=True 的样本，含回填进度
    ft_mod.save_records([
        {"date": "2026-08-19", "code": "600905", "name": "低吸1", "lowbuy": True, "result": "win"},
        {"date": "2026-08-20", "code": "600906", "name": "低吸2", "lowbuy": True, "result": None},
        {"date": "2026-08-20", "code": "600907", "name": "追高1", "lowbuy": False, "result": "loss"},
    ], cfg, merge_disk=False)
    lb = ft_mod.lowbuy_sample_stats(cfg)
    t.eq("低吸样本总数", lb["total"], 2)
    t.eq("低吸样本已回填", lb["backfilled"], 1)
    t.eq("低吸样本胜", lb["wins"], 1)
    t.ok("低吸进度文案", "2 条" in ft_mod.format_lowbuy_status(cfg))

    # 影子标签：萌芽 ∪（非突破∧rank≤3）；只落盘对照，不驱动计划
    t.eq("萌芽打 shadow_tag",
         ft_mod.compute_shadow_tag("萌芽", 8), "萌芽")
    t.eq("前三非突破打标签",
         ft_mod.compute_shadow_tag("过热", 2), "前三非突破")
    t.eq("萌芽且前三合并标签",
         ft_mod.compute_shadow_tag("萌芽", None, 1), "萌芽|前三非突破")
    t.eq("突破不进前三非突破",
         ft_mod.compute_shadow_tag("突破", 1), None)
    t.eq("中游过热无标签",
         ft_mod.compute_shadow_tag("过热", 6), None)
    r_sh = ft_mod.record_seed([{
        "code": "600911", "name": "影子票", "price": 9.0, "track": "观察轨",
        "stage": "萌芽", "sector_rank": 2, "pick_sector_rank": 2,
    }], cfg, date="2026-08-21")
    t.eq("shadow_tag 随 record_seed 落盘", r_sh, {"added": 1, "skipped": 0, "updated": 0})
    f_sh = next(r for r in ft_mod.load_records(cfg) if r.get("code") == "600911")
    t.eq("落盘 shadow_tag 值", f_sh.get("shadow_tag"), "萌芽|前三非突破")

    ft_mod.save_records([
        {"date": "2026-08-10", "code": "601001", "stage": "萌芽", "sector_rank": 1,
         "chg_t3": 2.0, "result": "win"},
        {"date": "2026-08-11", "code": "601002", "stage": "过热", "pick_sector_rank": 2,
         "chg_t3": -1.0, "result": "loss"},
        {"date": "2026-08-12", "code": "601003", "stage": "突破", "sector_rank": 1,
         "chg_t3": 5.0, "result": "win"},
        {"date": "2026-08-13", "code": "601004", "stage": "萌芽", "sector_rank": 5,
         "chg_t3": None, "result": "loss"},
    ], cfg, merge_disk=False)
    cfg.set("followthrough.shadow_min_samples", 2)
    cfg.set("followthrough.t3_up_target", 0.60)
    sh = ft_mod.shadow_t3_stats(cfg)
    t.eq("影子桶有 T+3 条数（突破不算）", sh["n_t3"], 2)
    t.eq("影子桶 T+3>0 条数", sh["t3_up"], 1)
    t.eq("影子桶 T+3>0 胜率", sh["t3_up_rate"], 0.5)
    t.ok("未达 60% 门槛", not sh["ready"])
    t.ok("影子文案含目标", "60%" in ft_mod.format_shadow_status(cfg)
         or "≥60%" in ft_mod.format_shadow_status(cfg))

    # 样本缺口看板：待 T+1 / T+3、低吸、新闸门后可买
    today = utils.today_str()
    ft_mod.save_records([
        {"date": "2026-08-10", "code": "602001", "track": "观察轨", "result": None},
        {"date": "2026-08-11", "code": "602002", "track": "可买", "result": "loss",
         "chg_t3": None, "bias_ma20": 8.0},
        {"date": "2026-08-27", "code": "602003", "track": "可买", "result": "win",
         "chg_t3": 1.2, "bias_ma20": 3.0},
        {"date": today, "code": "602004", "track": "观察轨", "result": None,
         "lowbuy": True},
    ], cfg, merge_disk=False)
    gap = ft_mod.sample_gap_stats(cfg)
    t.eq("缺口：待 T+1", gap["pending_t1"], 1)
    t.eq("缺口：待 T+2", gap["pending_t2"], 3)
    t.eq("缺口：待 T+3", gap["pending_t3"], 2)
    t.eq("缺口：今日待下一交易日", gap["today_waiting"], 1)
    t.eq("缺口：新闸门后可买", gap["post_gate_buyable"], 1)
    t.eq("缺口：新闸门后可买已有 T+3", gap["post_gate_buyable_t3"], 1)
    t.eq("缺口：因子齐全数", gap["factor_ok"], 2)
    t.eq("缺口：低吸总数", gap["lowbuy_total"], 1)
    t.ok("缺口文案含待 T+1/T+2",
         "待 T+1" in ft_mod.format_sample_gap(cfg)
         and "待 T+2" in ft_mod.format_sample_gap(cfg))

    # 自动回填开关：seed 触发轻量回填；关开关则跳过；menu 每天最多一次
    from .runtime import runner
    from .phases import IO
    import datetime as _dt

    runner.wait_backfill_done(timeout=120)  # 收拢 seed_plan 等可能遗留的后台线程

    t.eq("auto_backfill_on_seed 默认开",
         config_store.DEFAULTS["followthrough"]["auto_backfill_on_seed"], True)
    t.eq("auto_backfill_on_menu 默认开",
         config_store.DEFAULTS["followthrough"]["auto_backfill_on_menu"], True)
    t.eq("auto_backfill_full_review 默认关",
         config_store.DEFAULTS["followthrough"]["auto_backfill_full_review"], False)
    t.eq("auto_backfill_async 默认开",
         config_store.DEFAULTS["followthrough"]["auto_backfill_async"], True)
    t.eq("t3_up_target 默认 60%",
         config_store.DEFAULTS["followthrough"]["t3_up_target"], 0.60)
    t.eq("p0_gate_date 默认",
         config_store.DEFAULTS["followthrough"]["p0_gate_date"], "2026-08-26")

    d_hist = _end_dates(30)[8]
    ft_mod.save_records([{"date": d_hist, "code": "600778", "name": "自动回填样本",
                          "next_chg": None, "result": None, "chg_t5": None}],
                        cfg, merge_disk=False)
    t.eq("自动回填前有 pending", ft_mod.pending_backfill(cfg), 1)
    io_q = IO(interactive=False, quiet=True)
    cfg.set("followthrough.auto_backfill_on_seed", False)
    t.ok("关 seed 开关则跳过",
         runner.maybe_auto_backfill(cfg=cfg, market=FakeMarket(cfg), io=io_q,
                                   trigger="seed", background=False) is None)
    cfg.set("followthrough.auto_backfill_on_seed", True)
    upd_auto = runner.maybe_auto_backfill(cfg=cfg, market=FakeMarket(cfg), io=io_q,
                                         trigger="seed", background=False)
    t.ok("seed 触发自动回填", upd_auto is not None and upd_auto.get("updated", 0) >= 1,
         str(upd_auto))
    t.eq("自动回填后 pending=0", ft_mod.pending_backfill(cfg), 0)

    # 异步回填：立即返回，后台线程完成后 pending 清零
    d_async = _end_dates(30)[7]
    ft_mod.save_records([{"date": d_async, "code": "600781", "name": "异步回填样本",
                          "next_chg": None, "result": None, "chg_t5": None}],
                        cfg, merge_disk=False)
    t.eq("异步回填前有 pending", ft_mod.pending_backfill(cfg), 1)
    upd_bg = runner.maybe_auto_backfill(cfg=cfg, market=FakeMarket(cfg), io=io_q,
                                        trigger="seed", background=True)
    t.ok("异步立即返回", upd_bg is not None and upd_bg.get("async") is True,
         str(upd_bg))
    t.ok("异步已启动新线程", upd_bg.get("started") is True, str(upd_bg))
    t.ok("异步回填线程结束", runner.wait_backfill_done(timeout=60))
    t.eq("异步回填后 pending=0", ft_mod.pending_backfill(cfg), 0)

    real_now = utils.now
    try:
        # 盘中：有 pending 也应跳过（不在盘后/隔夜窗）
        mid = _dt.datetime(2026, 8, 3, 11, 0)
        utils.now = lambda when=None, _f=mid: _f
        d_mid = _end_dates(30)[8]
        ft_mod.save_records([{"date": d_mid, "code": "600779", "name": "菜单回填样本",
                              "next_chg": None, "result": None, "chg_t5": None}], cfg)
        gates.reset_state(cfg)
        t.ok("盘中 menu 自动回填跳过",
             runner.maybe_auto_backfill(cfg=cfg, market=FakeMarket(cfg), io=io_q,
                                       trigger="menu", background=False) is None)
        # 盘后：日期与 FakeMarket K 线同一日历，应回填并打每日戳
        after = _dt.datetime(2026, 8, 3, 16, 30)
        utils.now = lambda when=None, _f=after: _f
        d_after = _end_dates(30)[8]
        ft_mod.save_records([{"date": d_after, "code": "600779", "name": "菜单回填样本",
                              "next_chg": None, "result": None, "chg_t5": None}],
                            cfg, merge_disk=False)
        gates.reset_state(cfg)
        upd_m = runner.maybe_auto_backfill(cfg=cfg, market=FakeMarket(cfg), io=io_q,
                                          trigger="menu", background=False)
        t.ok("盘后 menu 自动回填", upd_m is not None and upd_m.get("updated", 0) >= 1,
             str(upd_m))
        t.ok("daily_state 打了 menu 回填戳",
             gates.load_state(cfg).get("auto_backfill_menu") is True)
        # 同日第二次应跳过（即使再塞 pending）
        ft_mod.save_records([{"date": d_after, "code": "600780", "name": "二次样本",
                              "next_chg": None, "result": None, "chg_t5": None}],
                            cfg, merge_disk=False)
        t.ok("同日 menu 第二次跳过",
             runner.maybe_auto_backfill(cfg=cfg, market=FakeMarket(cfg), io=io_q,
                                       trigger="menu", background=False) is None)
    finally:
        utils.now = real_now
        cfg.set("followthrough.auto_backfill_on_seed", True)


def check_pricetrack(t: Suite, cfg: Config, mk: FakeMarket) -> None:
    """价格跟踪：进入种子文档 → 每日记价 → 卖出/删除停止。"""
    from .analysis import pricetrack

    t.head("跟踪 · 种子标的价格跟踪")
    pricetrack.save({}, cfg)
    added = pricetrack.ensure_tracked([TARGET, "601015"],
                                      {TARGET: TARGET_NAME, "601015": "陕西黑猫"}, cfg)
    t.eq("新纳入 2 只", added, 2)

    res = pricetrack.record_daily(mk, cfg)
    t.eq("记录 2 只当日价", res["recorded"], 2)
    res2 = pricetrack.record_daily(mk, cfg)
    t.eq("同日幂等（跳过 2 只）", (res2["recorded"], res2["skipped"]), (0, 2))

    pricetrack.mark_sold(TARGET, cfg)
    t.eq("卖出后标记 sold", pricetrack.load(cfg)[TARGET]["status"], pricetrack.STATUS_SOLD)
    t.eq("仍在跟踪 1 只", pricetrack.tracking_codes(cfg), ["601015"])

    pricetrack.mark_removed("601015", cfg)
    t.eq("删除后跟踪清空", pricetrack.tracking_codes(cfg), [])


def check_config_migration(t: Suite, home: str) -> None:
    """单源→多源的一次性配置迁移。

    只改 DEFAULTS 治不了已经落盘的配置：用户手里的 tea_config.json 把当时的
    单源名单钉死了，于是「5 源降级已实现」与「用户仍满屏网络抖动」同时成立。
    三件事要分开验：旧配置确实升上去了、用户自己选的组合不被覆盖、重复调用不重复升级。

    对应任务里的：test_legacy_config_multisource_migration_upgrades_to_five /
    test_migration_respects_user_choice / test_migration_is_idempotent。
    """
    t.head("配置 · 单源→多源迁移")
    ALL = list(config_store.ALL_DATA_SOURCES)

    # ---- 旧配置（单源 + retries=4）升到全五源
    legacy = {"market": {"data_sources": ["eastmoney"], "retries": 4}}
    out, changed = config_store._migrate_v1_to_multisource(legacy)
    t.ok("旧配置报告发生了升级", changed is True)
    t.eq("旧配置升到全五源", out["market"]["data_sources"], ALL)
    t.eq("旧默认重试 4 次同时削到 2", out["market"]["retries"], 2)
    t.ok("升级后打上迁移标记", out["meta"]["multisource_migrated"] is True)

    # 连 data_sources 那一项都没有的更老配置（用户盘上就是这种）也要升
    out2, changed2 = config_store._migrate_v1_to_multisource({"market": {"retries": 4}})
    t.ok("缺 data_sources 的老配置也升级",
         changed2 and out2["market"]["data_sources"] == ALL,
         str(out2["market"].get("data_sources")))

    # ---- 用户显式选的组合不能被覆盖（包括自己调过的重试次数）
    picked = {"market": {"data_sources": ["eastmoney", "tencent"], "retries": 6}}
    out3, changed3 = config_store._migrate_v1_to_multisource(picked)
    t.ok("显式配的源组合不报变更", changed3 is False)
    t.eq("显式配的源组合原样保留",
         out3["market"]["data_sources"], ["eastmoney", "tencent"])
    t.eq("用户调过的重试次数不动", out3["market"]["retries"], 6)
    t.ok("尊重用户选择后也不再看第二眼",
         out3["meta"]["multisource_migrated"] is True)

    # ---- 幂等：重复调用不重复升级，用户之后改回单源也不被反复掩回去
    again, changed4 = config_store._migrate_v1_to_multisource(out)
    t.ok("重复调用不再报变更", changed4 is False)
    t.eq("重复调用不改动任何值", again["market"]["data_sources"], ALL)
    reverted = {"meta": {"multisource_migrated": True},
                "market": {"data_sources": ["eastmoney"]}}
    out5, changed5 = config_store._migrate_v1_to_multisource(reverted)
    t.ok("已迁移过就不再强推五源",
         changed5 is False and out5["market"]["data_sources"] == ["eastmoney"],
         str(out5["market"]["data_sources"]))

    # ---- 走一道 load_config：提示只出一次，且真的回写了磁盘
    legacy_path = os.path.join(home, "legacy_config.json")
    utils.write_json(legacy_path, {"meta": {"initialized": True},
                                   "market": {"data_sources": ["eastmoney"], "retries": 4}})
    buf = io_mod.StringIO()
    with contextlib.redirect_stdout(buf):
        cfg1 = config_store.load_config(path=legacy_path)
    first = buf.getvalue()
    t.eq("load_config 升级到五源", cfg1.get("market.data_sources"), ALL)
    t.ok("升级时明确告知用户", "5 源降级" in first, first.strip() or "（无输出）")
    # 提示本身是多行文案：把它当序列直接 print 会把括号引号摆到用户眼前（tuple repr）
    t.ok("提示是自然语言而不是 tuple repr",
         "(" not in first and "')" not in first
         and "✓ 已自动启用" in first and "data_sources" in first,
         first.strip() or "（无输出）")
    t.eq("提示分两行打", len(first.strip().split("\n")), 2)
    # 内网只放通东财的用户被推上五源反而更慢，得告诉他怎么关掉其他四家
    t.ok("提示给出退回单源的具体写法",
         'market.data_sources 改回 ["eastmoney"]' in first, first.strip())
    saved = utils.read_json(legacy_path, default={}) or {}
    t.eq("升级已回写磁盘", saved.get("market", {}).get("data_sources"), ALL)
    t.eq("磁盘上的重试次数也跟着降", saved.get("market", {}).get("retries"), 2)
    buf2 = io_mod.StringIO()
    with contextlib.redirect_stdout(buf2):
        config_store.load_config(path=legacy_path)
    t.ok("提示只出一次（第二次启动不再吐）", buf2.getvalue().strip() == "",
         buf2.getvalue().strip())

    # 没有配置文件时不该凭空写出一份（首次启动向导还没跑）
    fresh_path = os.path.join(home, "fresh_config.json")
    buf3 = io_mod.StringIO()
    with contextlib.redirect_stdout(buf3):
        fresh = config_store.load_config(path=fresh_path)
    t.ok("无配置文件时不迁移也不落盘",
         not os.path.exists(fresh_path) and buf3.getvalue().strip() == "",
         buf3.getvalue().strip())
    t.eq("新用户直接拿到五源默认", fresh.get("market.data_sources"), ALL)

    # ---- 文档：内网用户要能自己查到要放通哪些域名（否则只能猜）
    readme = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                          "README.md")
    if os.path.exists(readme):
        with open(readme, encoding="utf-8") as fh:
            doc = fh.read()
        hosts = ("push2.eastmoney.com", "qt.gtimg.cn", "web.ifzq.gtimg.cn",
                 "hq.sinajs.cn", "money.finance.sina.com.cn",
                 "api.money.126.net", "api.finance.ifeng.com")
        t.ok("README 列齐五家要放通的域名",
             "### 网络要求" in doc and all(h in doc for h in hosts),
             str([h for h in hosts if h not in doc]))
        t.ok("README 点明新浪的 Referer 硬要求与内网退单源建议",
             "Referer" in doc and 'market.data_sources \'["eastmoney"]\'' in doc)
    else:
        t.ok("README 网络要求小节", True, "源码树外运行，无 README 可验")
        t.ok("README Referer 与退单源建议", True, "源码树外运行，无 README 可验")


def check_onboarding(t: Suite, home: str) -> None:
    """首次启动向导：能落盘、能校验、且第二次不再默默弹出。

    向导只跑一次，跑错了没人会发现：标记没打上就每次启动都问一遍，
    标记打了但值没写进去就是默默沿用默认值。两边都得验。
    """
    from .config import onboarding
    from .phases import IO

    t.head("首次启动 · 配置向导")

    # 独立的配置文件 + 独立数据目录，不碰其余检查的沙盒状态
    cfg_path = os.path.join(home, "wizard_config.json")
    cfg = Config({"paths": {"data_dir": "wizard_data"}}, path=cfg_path)
    t.ok("配置文件不存在时判为首次运行", onboarding.is_first_run(cfg))
    cfg.save()
    t.ok("无 initialized 标记仍判为首次运行", onboarding.is_first_run(cfg))

    t.eq("全角数字归一", utils.normalize_digits("５．８"), "5.8")

    # 逐项自定义：全角输入 / 非法值 / 回车取默认三种情形混在一起
    io = IO(answers={
        "wizard_mode": "2",
        "capital": "200000",
        "max_position_pct": "0.4",
        "strict_min_chg": "２．５",      # 全角
        "strict_max_chg": "6.5",
        "cap_min": "40",
        "cap_max": "400",
        "min_odds": "2.5",
        "pass_threshold": "7",
        "perm_main": True, "perm_gem": True, "perm_star": False, "perm_bse": False,
        "data_sources": "1",           # 全开五源降级链
        "wizard_confirm": "y",
    }, interactive=False, quiet=True)
    res = onboarding.run_wizard(cfg=cfg, io=io, first_run=True)
    t.eq("向导完成并落盘", (res.get("mode"), res.get("saved")), ("custom", True))

    saved = utils.read_json(cfg_path, default={}) or {}
    t.eq("单笔最大仓位已写入", saved.get("strategy", {}).get("max_position_pct"), 0.4)
    t.eq("涨幅下限（全角输入）已写入", saved.get("seed", {}).get("strict_min_chg"), 2.5)
    t.eq("涨幅上限已写入", saved.get("seed", {}).get("strict_max_chg"), 6.5)
    t.eq("市值区间已写入",
         (saved.get("seed", {}).get("cap_min"), saved.get("seed", {}).get("cap_max")),
         (40.0, 400.0))
    t.eq("R:R 门槛已写入", saved.get("strategy", {}).get("min_odds"), 2.5)
    t.eq("共振分门槛取整写入", saved.get("strategy", {}).get("pass_threshold"), 7)
    t.eq("未开通的板块已关闭",
         (saved.get("permissions", {}).get("star"), saved.get("permissions", {}).get("bse")),
         (False, False))
    t.eq("总资金已记入资金状态", portfolio.get_capital(cfg), 200000.0)
    t.eq("数据源降级链已写入", saved.get("market", {}).get("data_sources"),
         ["tencent", "sina", "eastmoney", "netease", "ifeng"])

    # 标记与幂等：同一份配置重新读起来也不能再弹向导
    t.ok("已打 initialized 标记", saved.get("meta", {}).get("initialized") is True)
    t.ok("标记了向导版本",
         saved.get("meta", {}).get("wizard_version") == onboarding.WIZARD_VERSION)
    reread = Config(utils.read_json(cfg_path, default={}) or {}, path=cfg_path)
    t.ok("第二次启动不再判为首次", not onboarding.is_first_run(reread))
    t.ok("第二次启动不再跑向导",
         onboarding.maybe_run(reread, IO(interactive=False, quiet=True)) is False)

    # 一键默认通道：写入值必须与 DEFAULTS 一致（向后兼容）
    cfg2 = Config({"paths": {"data_dir": "wizard_data2"}},
                  path=os.path.join(home, "wizard_config2.json"))
    res2 = onboarding.run_wizard(cfg=cfg2, io=IO(interactive=False, quiet=True),
                                 use_defaults=True)
    d = config_store.DEFAULTS
    t.ok("一键默认已落盘", res2.get("saved") is True)
    t.eq("默认通道不改变涨幅区间",
         (cfg2.get("seed.strict_min_chg"), cfg2.get("seed.strict_max_chg")),
         (d["seed"]["strict_min_chg"], d["seed"]["strict_max_chg"]))
    t.eq("默认通道不改变仓位上限",
         cfg2.get("strategy.max_position_pct"), d["strategy"]["max_position_pct"])
    t.ok("默认通道也打标记", not onboarding.is_first_run(cfg2))
    t.eq("默认通道跟随 DEFAULTS 的源名单", cfg2.get("market.data_sources"),
         d["market"]["data_sources"])
    t.eq("向导回车不会把用户送回单源",
         onboarding.SOURCE_PRESETS[0]["value"], d["market"]["data_sources"])
    t.eq("向导默认选项指向全开", onboarding.SOURCE_DEFAULT_CHOICE,
         onboarding.SOURCE_PRESETS[0]["choice"])

    # 跳过：不改任何值，但不再默默重弹
    cfg3 = Config({"paths": {"data_dir": "wizard_data3"}},
                  path=os.path.join(home, "wizard_config3.json"))
    res3 = onboarding.run_wizard(cfg=cfg3, io=IO(answers={"wizard_mode": "s"},
                                                interactive=False, quiet=True))
    t.eq("跳过不写入参数", (res3.get("mode"), res3.get("saved")), ("skip", False))
    t.ok("跳过仍打标记（不再纠缠）", not onboarding.is_first_run(cfg3))


# ==================================================================== F16 观察池提醒

def check_watch_alert(t: Suite, c: Config) -> None:
    """盘中提醒：scan_alerts / 去重 / 发信失败不 advance state。"""
    t.head("观察池 · 盘中邮件提醒")

    sent_box: List[dict] = []

    def _fake_sender(**_kw) -> None:
        sent_box.append({"subject": _kw.get("subject"), "body": _kw.get("body")})

    notify_mod.set_test_sender(_fake_sender)

    item = {
        "code": TARGET, "name": TARGET_NAME, "track": wp_mod.TRACK_WATCH,
        "status": wp_mod.STATUS_ACTIVE, "added_date": utils.today_str(),
        "ref_high": 12.0, "ref_price": 11.5, "keep_days": 3,
        "identity_tier": ident_mod.TIER_FOLLOW,
    }
    ev_ready = {
        "code": TARGET, "name": TARGET_NAME, "verdict": preflight.VERDICT_PASS,
        "total_score": 7, "pass_threshold": 6, "intraday": 0.55,
        "quote": {"price": 11.37, "high": 12.0},
        "ind": {"ma20": 11.05},
        "levels": {"entry": 11.37, "stop": 10.80, "target": 12.50, "tp_pct": 10.0},
        "identity": {"tier": ident_mod.TIER_FOLLOW},
        "veto": {"rejected": False, "hard": []},
    }
    ev_reject = dict(ev_ready)
    ev_reject["verdict"] = "REJECT"
    ev_reject["total_score"] = 4

    pool_path = c.data_file("watch_pool_file")
    utils.write_json(pool_path, {"items": [item], "removed": []})
    state_path = c.data_file("watch_alert_state_file")
    for path in (state_path, c.data_file("alert_feed_file"),
                 c.data_file("alert_feed_ack_file")):
        if os.path.exists(path):
            os.remove(path)

    c.set("alert.enabled", True)
    c.set("alert.condition", wp_mod.CONDITION_PULLBACK)
    c.set("notify.macos.enabled", False)
    c.set("notify.bark.enabled", False)
    c.set("notify.email.enabled", True)
    c.set("notify.email.smtp_host", "smtp.163.com")
    c.set("notify.email.smtp_user", "test@163.com")
    c.set("notify.email.smtp_password", "secret")
    c.set("notify.email.from_addr", "test@163.com")
    c.set("notify.email.to_addrs", ["recv@163.com"])
    c.save()

    orig_eval = preflight.evaluate

    def _eval_ready(code, market, cfg, **kw):
        return ev_ready

    preflight.evaluate = _eval_ready
    try:
        scan = wp_mod.scan_alerts(market=None, cfg=c)
        t.eq("pullback_ready 扫描出 1 只", len(scan.get("candidates") or []), 1)
        cand0 = scan["candidates"][0]
        t.eq("候选含 condition", cand0.get("condition"), wp_mod.CONDITION_PULLBACK)
        t.eq("候选含中文标签", cand0.get("condition_label"), "回踩就绪")
        sub_one = runner_mod._alert_digest_subject([cand0], [])
        t.ok("单条买点主题无 None", "None" not in sub_one)
        t.ok("单条买点主题含回踩就绪", "回踩就绪" in sub_one)
        t.eq("建议挂单价按纪律回踩", cand0.get("order_price"), 11.1)
        t.ok("邮件正文含建议挂单价", "建议挂单价：【11.10】" in (cand0.get("body") or ""))
        t.ok("邮件正文含止损止盈", "止损：【10.50】" in (cand0.get("body") or "")
             and "止盈：【12.30】" in (cand0.get("body") or ""))
        t.ok("邮件正文含计划止盈路径",
             "计划止盈路径（复盘对照，非概率）：" in (cand0.get("body") or "")
             and "T+1：【+3.60%】 → 【11.50】" in (cand0.get("body") or "")
             and "T+3：【+10.81%】 → 【12.30】" in (cand0.get("body") or ""))
        t.ok("邮件正文含不自动下单", "不自动下单" in (cand0.get("body") or ""))

        res = runner_mod.watch_alert(cfg=c, market=None, io=None, force=True)
        t.eq("首次发信成功", len(res.get("sent") or []), 1)
        t.ok("state 已记录去重", wp_mod.is_alert_sent(utils.today_str(), TARGET,
                                                     wp_mod.CONDITION_PULLBACK, c))
        t.eq("买点同步写入菜单栏 feed", res.get("feed_items"), 1)
        t.eq("feed 计数含 1 条买点", (res.get("feed_counts") or {}).get("buy"), 1)

        sent_box.clear()
        res2 = runner_mod.watch_alert(cfg=c, market=None, io=None, force=True)
        t.eq("同日去重不再发信", len(res2.get("sent") or []), 0)
        t.eq("去重跳过 1 只", len(res2.get("skipped") or []), 1)
        t.ok("去重后无新邮件", not sent_box)

        c.set("alert.condition", wp_mod.CONDITION_PREFLIGHT)
        c.save()
        preflight.evaluate = lambda *a, **k: ev_reject
        scan2 = wp_mod.scan_alerts(market=None, cfg=c)
        t.eq("preflight_pass REJECT 不触发", len(scan2.get("candidates") or []), 0)

        preflight.evaluate = lambda *a, **k: ev_ready
        scan3 = wp_mod.scan_alerts(market=None, cfg=c)
        t.eq("preflight_pass PASS 触发", len(scan3.get("candidates") or []), 1)

        c.set("alert.enabled", False)
        c.save()
        sent_box.clear()
        skip = runner_mod.watch_alert(cfg=c, market=None, io=None, force=False)
        t.eq("alert.enabled=false 跳过", skip.get("skip"), "alert_disabled")
        t.ok("禁用时不连 SMTP", not sent_box)

        notify_mod.set_test_sender(lambda **kw: (_ for _ in ()).throw(RuntimeError("smtp fail")))
        c.set("alert.enabled", True)
        c.set("alert.condition", wp_mod.CONDITION_PULLBACK)
        c.save()
        os.remove(state_path)
        preflight.evaluate = _eval_ready
        fail = runner_mod.watch_alert(cfg=c, market=None, io=None, force=True)
        t.eq("发信失败不写 state", len(fail.get("failed") or []), 1)
        t.ok("失败后可重试", not wp_mod.is_alert_sent(utils.today_str(), TARGET,
                                                      wp_mod.CONDITION_PULLBACK, c))

        # 近失观察轨：可留池；回踩但未 PASS 不得发买点；当场 PASS 才可提醒
        near_ev = dict(ev_ready)
        near_ev["verdict"] = preflight.VERDICT_NEAR_MISS
        near_ev["total_score"] = 4
        t.eq("近失轨不被资格剔除", wp_mod.ineligible_reason(
            {"track": wp_mod.TRACK_NEAR, "code": TARGET}, near_ev, c), None)
        utils.write_json(pool_path, {"items": [dict(item, track=wp_mod.TRACK_NEAR,
                                                    gap=2)], "removed": []})
        if os.path.exists(state_path):
            os.remove(state_path)
        preflight.evaluate = lambda *a, **k: near_ev
        scan_near_miss = wp_mod.scan_alerts(market=None, cfg=c)
        t.eq("近失未 PASS 不发买点", len(scan_near_miss.get("candidates") or []), 0)
        c.set("alert.require_pass_for_buy", False)
        c.save()
        scan_near_off = wp_mod.scan_alerts(market=None, cfg=c)
        t.eq("关闭硬闸后近失可出候选", len(scan_near_off.get("candidates") or []), 1)
        c.set("alert.require_pass_for_buy", True)
        c.save()
        preflight.evaluate = _eval_ready
        scan_near = wp_mod.scan_alerts(market=None, cfg=c)
        t.eq("近失轨当场 PASS 可买点", len(scan_near.get("candidates") or []), 1)
        t.eq("近失 PASS 候选标签", scan_near["candidates"][0].get("condition_label"),
             "回踩就绪")
        notify_mod.set_test_sender(_fake_sender)
        res_near = runner_mod.watch_alert(cfg=c, market=None, io=None, force=True)
        t.eq("近失轨 PASS 可发信", len(res_near.get("sent") or []), 1)

        near_result = {"near_miss": [{
            "code": TARGET, "name": TARGET_NAME,
            "quote": {"price": 11.37, "chg_pct": 2.0},
            "stage": {"stage": "突破"},
            "total_score": 4, "pass_threshold": 6,
        }]}
        near_body = seed_report.format_seed_email_digest(near_result, c)
        t.ok("种子邮件含近失段", "近失观察" in near_body and TARGET in near_body)
        t.ok("主题不再裸空仓", "近失1只" in seed_report.seed_email_subject(near_result, c))
        c.set("seed.near_miss_to_watch", False)
        near_off = seed_report.format_seed_email_digest(near_result, c)
        t.ok("关闭后标注仅复盘", "仅复盘" in near_off and "不触发盘中提醒" in near_off)
        c.set("seed.near_miss_to_watch", True)
    finally:
        preflight.evaluate = orig_eval
        notify_mod.set_test_sender(None)


def check_position_alert(t: Suite, c: Config, mk: FakeMarket) -> None:
    """持仓卖点：止损/止盈扫描、池空仍扫、同日去重、缺级回退。"""
    t.head("持仓 · 盘中卖点提醒")

    sent_box: List[dict] = []

    def _fake_sender(**_kw) -> None:
        sent_box.append({"subject": _kw.get("subject"), "body": _kw.get("body")})

    notify_mod.set_test_sender(_fake_sender)

    pool_path = c.data_file("watch_pool_file")
    state_path = c.data_file("position_alert_state_file")
    watch_state_path = c.data_file("watch_alert_state_file")
    for path in (state_path, watch_state_path,
                 c.data_file("alert_feed_file"), c.data_file("alert_feed_ack_file")):
        if os.path.exists(path):
            os.remove(path)
    utils.write_json(pool_path, {"items": [], "removed": []})
    portfolio.remove_position(TARGET, c)
    portfolio.remove_position("600999", c)

    c.set("alert.enabled", True)
    c.set("alert.condition", wp_mod.CONDITION_PULLBACK)
    c.set("alert.position_exit_enabled", True)
    c.set("alert.position_fallback_stop", True)
    c.set("notify.macos.enabled", False)
    c.set("notify.bark.enabled", False)
    c.set("notify.email.enabled", True)
    c.set("notify.email.smtp_host", "smtp.163.com")
    c.set("notify.email.smtp_user", "test@163.com")
    c.set("notify.email.smtp_password", "secret")
    c.set("notify.email.from_addr", "test@163.com")
    c.set("notify.email.to_addrs", ["recv@163.com"])
    c.save()

    orig_target_quote = dict(mk.quotes.get(TARGET) or {})
    orig_bank_quote = dict(mk.quotes.get("600999") or {})
    try:
        # ---- 止损：成本 10、-6% 止损 = 9.40；现价 9.30 触发
        portfolio.add_manual_position(TARGET, TARGET_NAME, 1000, 10.0, c,
                                      sl_pct=6.0, tp_pct=15.0)
        mk.quotes[TARGET] = _quote(TARGET, TARGET_NAME, 9.30, -6.0, HOT_NAME,
                                   high=9.50, low=9.20)
        scan = pos_alert_mod.scan_alerts(mk, c)
        t.eq("持仓扫描 1 只", scan.get("scanned"), 1)
        t.eq("跌破止损触发 1 只", len(scan.get("candidates") or []), 1)
        cand = scan["candidates"][0]
        t.eq("触发条件为止损", cand.get("condition"), pos_alert_mod.CONDITION_STOP)
        t.eq("止损按成本 -6% 反推", cand.get("stop"), 9.40, tol=0.001)
        t.ok("正文含止损触发", "止损触发" in (cand.get("body") or ""))
        t.ok("正文含不自动卖出", "不自动卖出" in (cand.get("body") or ""))
        t.ok("正文含手动平仓命令", f"tea close {TARGET}" in (cand.get("body") or ""))

        # ---- 观察池空也必须继续扫持仓
        res = runner_mod.watch_alert(cfg=c, market=mk, io=None, force=True)
        t.eq("观察池空仍发持仓提醒", len(res.get("sent_positions") or []), 1)
        t.eq("卖点同步写入菜单栏 feed", res.get("feed_items"), 1)
        feed = alert_feed_mod.load_feed(c)
        feed_items = feed.get("items") or []
        t.eq("feed 含止损标的", feed_items[0].get("code") if feed_items else None, TARGET)
        t.ok("state 已记录持仓提醒", pos_alert_mod.is_alert_sent(
            utils.today_str(), TARGET, pos_alert_mod.CONDITION_STOP, c))
        t.ok("提醒不等于卖出", portfolio.find_position(TARGET, c) is not None)

        # ---- 通知渠道全部关闭：不发信，但菜单栏 feed 仍更新
        state_snapshot = pos_alert_mod.load_state(c)
        if os.path.exists(state_path):
            os.remove(state_path)
        c.set("notify.email.enabled", False)
        orig_in_session = runner_mod.Timing.in_session
        runner_mod.Timing.in_session = lambda self, when=None: True
        try:
            feed_only = runner_mod.watch_alert(cfg=c, market=mk, io=None, force=False)
        finally:
            runner_mod.Timing.in_session = orig_in_session
            pos_alert_mod.save_state(state_snapshot, c)
            c.set("notify.email.enabled", True)
        t.eq("无通知渠道仍写 feed", feed_only.get("feed_items"), 1)
        t.eq("无通知渠道不发信", len(feed_only.get("sent_positions") or []), 0)
        t.eq("无通知渠道记 notify_skipped", feed_only.get("notify_skipped"), 1)
        t.ok("无通知渠道无 failed", not feed_only.get("failed_positions"))

        # ---- 同日同条件去重
        sent_box.clear()
        res2 = runner_mod.watch_alert(cfg=c, market=mk, io=None, force=True)
        t.eq("同日止损去重不再发", len(res2.get("sent_positions") or []), 0)
        t.eq("去重跳过 1 只", len(res2.get("skipped_positions") or []), 1)
        t.ok("去重后无新邮件", not sent_box)

        # ---- 止损持续触发：超过复提醒间隔后再次发送，随后重新进入冷却
        c.set("alert.position_stop_realert_min", 30)
        state = pos_alert_mod.load_state(c)
        for rec in state.get("sent", []):
            if (rec.get("condition") == pos_alert_mod.CONDITION_STOP
                    and rec.get("code") == TARGET):
                rec["sent_at"] = (utils.now() - _dt.timedelta(minutes=31)).strftime(
                    "%Y-%m-%d %H:%M:%S")
        pos_alert_mod.save_state(state, c)
        sent_box.clear()
        res_re = runner_mod.watch_alert(cfg=c, market=mk, io=None, force=True)
        t.eq("超过复提醒间隔再发", len(res_re.get("sent_positions") or []), 1)
        t.ok("复提醒有邮件", bool(sent_box))
        t.eq("复提醒不进去重跳过", len(res_re.get("skipped_positions") or []), 0)
        res_re2 = runner_mod.watch_alert(cfg=c, market=mk, io=None, force=True)
        t.eq("复提醒后重新冷却", len(res_re2.get("sent_positions") or []), 0)
        t.eq("复提醒后计入冷却跳过", len(res_re2.get("skipped_positions") or []), 1)

        # ---- 单次扫描合并一封摘要：两只同时触线 → 1 封邮件含两条
        os.remove(state_path)
        portfolio.add_manual_position("600999", "测试银行", 1000, 20.0, c, sl_pct=5.0)
        mk.quotes[TARGET] = _quote(TARGET, TARGET_NAME, 9.30, -6.0, HOT_NAME,
                                   high=9.50, low=9.20)
        mk.quotes["600999"] = _quote("600999", "测试银行", 18.50, -7.5, "银行",
                                     high=18.90, low=18.40)
        sent_box.clear()
        res_digest = runner_mod.watch_alert(cfg=c, market=mk, io=None, force=True)
        t.eq("两只触线合并提醒", len(res_digest.get("sent_positions") or []), 2)
        t.eq("合并后只发一封邮件", len(sent_box), 1)
        body_digest = (sent_box[0].get("body") or "") if sent_box else ""
        t.ok("摘要含两只标的", TARGET in body_digest and "600999" in body_digest)
        t.ok("摘要含卖点小节", "卖点" in body_digest)
        t.ok("摘要主题含条数", "2 条" in (sent_box[0].get("subject") or "") if sent_box else False)
        portfolio.remove_position("600999", c)

        # ---- 发信失败不写 state（清掉 state 后重试同一条件）
        os.remove(state_path)
        notify_mod.set_test_sender(
            lambda **kw: (_ for _ in ()).throw(RuntimeError("smtp fail")))
        fail = runner_mod.watch_alert(cfg=c, market=mk, io=None, force=True)
        t.eq("持仓发信失败计入 failed_positions",
             len(fail.get("failed_positions") or []), 1)
        t.ok("失败后不写 state", not pos_alert_mod.is_alert_sent(
            utils.today_str(), TARGET, pos_alert_mod.CONDITION_STOP, c))
        notify_mod.set_test_sender(_fake_sender)

        # ---- 同日止盈是另一个条件，独立发送
        mk.quotes[TARGET] = _quote(TARGET, TARGET_NAME, 11.60, 3.0, HOT_NAME,
                                   high=11.70, low=11.40)
        scan_target = pos_alert_mod.scan_alerts(mk, c)
        t.eq("突破止盈触发", scan_target["candidates"][0].get("condition"),
             pos_alert_mod.CONDITION_TARGET)
        res3 = runner_mod.watch_alert(cfg=c, market=mk, io=None, force=True)
        t.eq("同日止盈单独提醒", len(res3.get("sent_positions") or []), 1)
        t.eq("止盈提醒条件", (res3["sent_positions"][0] or {}).get("condition"),
             pos_alert_mod.CONDITION_TARGET)

        # ---- 距止损预警带：进入止损线上方 1% 内只进菜单栏，不发邮件
        portfolio.add_manual_position("600999", "测试银行", 1000, 20.0, c, sl_pct=5.0)
        c.set("alert.position_near_stop_enabled", True)
        c.set("alert.position_near_stop_pct", 1.0)
        c.save()
        mk.quotes[TARGET] = _quote(TARGET, TARGET_NAME, 10.50, 0.0, HOT_NAME,
                                   high=10.60, low=10.40)
        mk.quotes["600999"] = _quote("600999", "测试银行", 19.15, -4.25, "银行",
                                     high=19.30, low=19.10)
        scan_near = pos_alert_mod.scan_alerts(mk, c)
        near = [x for x in scan_near.get("candidates") or [] if x.get("code") == "600999"]
        t.eq("进入止损预警带", len(near), 1)
        t.eq("预警条件", near[0].get("condition") if near else None,
             pos_alert_mod.CONDITION_NEAR_STOP)
        t.ok("预警带记录距止损百分比",
             near and abs(float(near[0].get("stop_distance_pct") or 0) - 0.79) < 0.02)

        mk.quotes["600999"] = _quote("600999", "测试银行", 19.25, -3.75, "银行",
                                     high=19.35, low=19.20)
        scan_out = pos_alert_mod.scan_alerts(mk, c)
        t.eq("超出 1% 预警带不触发", len(
            [x for x in scan_out.get("candidates") or [] if x.get("code") == "600999"]), 0)

        mk.quotes["600999"] = _quote("600999", "测试银行", 18.99, -5.05, "银行",
                                     high=19.10, low=18.90)
        scan_cross = pos_alert_mod.scan_alerts(mk, c)
        crossed = [x for x in scan_cross.get("candidates") or [] if x.get("code") == "600999"]
        t.eq("跌破止损仍按止损触发", crossed[0].get("condition") if crossed else None,
             pos_alert_mod.CONDITION_STOP)

        mk.quotes["600999"] = _quote("600999", "测试银行", 19.15, -4.25, "银行",
                                     high=19.30, low=19.10)
        c.set("alert.position_near_stop_enabled", False)
        c.save()
        scan_off = pos_alert_mod.scan_alerts(mk, c)
        t.eq("关闭预警带后不触发", len(
            [x for x in scan_off.get("candidates") or [] if x.get("code") == "600999"]), 0)
        c.set("alert.position_near_stop_enabled", True)
        c.save()

        sent_box.clear()
        if os.path.exists(state_path):
            os.remove(state_path)
        res_near = runner_mod.watch_alert(cfg=c, market=mk, io=None, force=True)
        t.eq("预警带不发邮件", len(res_near.get("sent_positions") or []), 0)
        t.ok("预警带无邮件正文", not sent_box)
        feed_near = alert_feed_mod.load_feed(c)
        t.ok("预警带写入菜单栏 feed", any(
            i.get("code") == "600999"
            and i.get("condition") == pos_alert_mod.CONDITION_NEAR_STOP
            for i in feed_near.get("items") or []))
        t.ok("预警带不写卖点去重 state", not pos_alert_mod.is_alert_sent(
            utils.today_str(), "600999", pos_alert_mod.CONDITION_NEAR_STOP, c))
        portfolio.remove_position("600999", c)

        # ---- 没录止损/止盈：默认止损兜底；关闭兜底后跳过并记 missing
        portfolio.add_manual_position("600999", "测试银行", 1000, 20.0, c)
        mk.quotes["600999"] = _quote("600999", "测试银行", 19.30, -3.0, "银行",
                                     high=19.50, low=19.20)
        scan_fb = pos_alert_mod.scan_alerts(mk, c)
        fb = [x for x in scan_fb.get("candidates") or [] if x.get("code") == "600999"]
        t.eq("缺止损按默认值兜底", len(fb), 1)
        t.ok("正文标注默认止损", "默认止损" in (fb[0].get("body") or ""))
        t.ok("兜底止损打标", bool(fb and fb[0].get("stop_fallback")))
        t.ok("缺级数据告警记录", any(
            x.get("code") == "600999" and x.get("fallback_stop")
            for x in scan_fb.get("data_warnings") or []))
        st_warn = pos_alert_mod.load_state(c)
        st_warn.pop("data_warning_date", None)
        st_warn.pop("data_warning_at", None)
        st_warn.pop("data_warning", None)
        pos_alert_mod.save_state(st_warn, c)
        t.ok("缺级警告当天未标记", not pos_alert_mod.data_warning_sent(
            utils.today_str(), c))
        pos_alert_mod.mark_data_warning_sent(
            utils.today_str(), c, meta={"items": scan_fb["data_warnings"]})
        t.ok("缺级警告当天只标记一次", pos_alert_mod.data_warning_sent(
            utils.today_str(), c))

        # 兜底止损只保留每天一次：即使超过 30 分钟复提醒间隔，也不再发
        pos_alert_mod.mark_alert_sent(
            utils.today_str(), "600999", pos_alert_mod.CONDITION_STOP, c,
            meta={"stop_fallback": True})
        st_fb = pos_alert_mod.load_state(c)
        for rec in st_fb.get("sent", []):
            if (rec.get("code") == "600999"
                    and rec.get("condition") == pos_alert_mod.CONDITION_STOP):
                rec["sent_at"] = (utils.now() - _dt.timedelta(minutes=31)).strftime(
                    "%Y-%m-%d %H:%M:%S")
        pos_alert_mod.save_state(st_fb, c)
        t.ok("兜底止损超过 30 分钟也不再发", not pos_alert_mod.should_alert(
            utils.today_str(), "600999", pos_alert_mod.CONDITION_STOP, c,
            fallback=True))
        t.ok("显式止损超过 30 分钟仍可复提醒", pos_alert_mod.should_alert(
            utils.today_str(), "600999", pos_alert_mod.CONDITION_STOP, c,
            fallback=False))

        c.set("alert.position_fallback_stop", False)
        c.save()
        scan_miss = pos_alert_mod.scan_alerts(mk, c)
        t.eq("关闭兜底后不触发", len(
            [x for x in scan_miss.get("candidates") or [] if x.get("code") == "600999"]), 0)
        t.ok("缺失止损/止盈被记录", any(
            x.get("code") == "600999" for x in scan_miss.get("missing_levels") or []))
    finally:
        c.set("alert.position_fallback_stop", True)
        c.save()
        mk.quotes[TARGET] = orig_target_quote
        mk.quotes["600999"] = orig_bank_quote
        portfolio.remove_position(TARGET, c)
        portfolio.remove_position("600999", c)
        utils.write_json(pool_path, {"items": [], "removed": []})
        if os.path.exists(state_path):
            os.remove(state_path)
        notify_mod.set_test_sender(None)


# ==================================================================== F16 邮箱配置向导

def check_email_setup(t: Suite, home: str) -> None:
    """邮箱引导：写入配置 + 测试邮件 mock。"""
    from .phases import IO

    t.head("观察池 · 邮箱配置向导")

    t.ok("SMTP SSL 上下文可创建", notify_mod._ssl_context() is not None)
    t.ok("CA bundle 候选非空", len(notify_mod._ca_bundle_paths()) >= 1)

    cfg_path = os.path.join(home, "email_wizard.json")
    cfg = Config({"paths": {"data_dir": "email_wizard_data"}}, path=cfg_path)

    sent_box: List[dict] = []

    def _fake_sender(**kw) -> None:
        sent_box.append(kw)

    io = IO(answers={
        "smtp_user": "sender@163.com",
        "smtp_password": "authcode123",
        "to_same_as_from": True,
        "email_confirm": "y",
        "send_test": True,
    }, interactive=False, quiet=True)

    res = email_setup.run_wizard(cfg=cfg, io=io, sender=_fake_sender)
    t.eq("向导落盘", (res.get("mode"), res.get("saved")), ("saved", True))
    t.ok("测试邮件已发", res.get("test_ok") is True and sent_box)
    t.ok("email_configured", notify_mod.email_configured(cfg))
    t.eq("发件人写入", cfg.get("notify.email.smtp_user"), "sender@163.com")
    t.eq("收件人写入", cfg.get("notify.email.to_addrs"), ["sender@163.com"])
    t.ok("alert 已开启", cfg.get("alert.enabled") is True)
    t.ok("weekly_email 已开启", cfg.get("weekly_email.enabled") is True)

    sent_box.clear()
    test_res = email_setup.run_wizard(cfg=cfg, io=IO(interactive=False, quiet=True),
                                        test_only=True, sender=_fake_sender)
    t.ok("test_only 成功", test_res.get("test_ok") is True)
    t.ok("test_only 发了一封", len(sent_box) == 1)

    cfg2 = Config({"paths": {"data_dir": "email_wizard_data2"}},
                  path=os.path.join(home, "email_wizard2.json"))
    abort = email_setup.run_wizard(cfg=cfg2, io=IO(
        answers={"smtp_user": "a@163.com", "smtp_password": "x",
                 "to_same_as_from": True, "email_confirm": "n"},
        interactive=False, quiet=True))
    t.eq("取消不写盘", (abort.get("mode"), abort.get("saved")), ("abort", False))
    t.ok("取消后未配置", not notify_mod.email_configured(cfg2))


# ==================================================================== F18 多通道 Push

def check_notify_push(t: Suite, c: Config) -> None:
    """macOS / Bark / 多通道 send_alert。"""
    t.head("观察池 · 多通道 Push")

    macos_box: List[dict] = []
    bark_box: List[dict] = []

    def _macos(**kw) -> None:
        macos_box.append(kw)

    def _bark(**kw) -> None:
        bark_box.append(kw)

    notify_mod.set_test_macos(_macos)
    notify_mod.set_test_bark(_bark)
    try:
        c.set("alert.enabled", True)
        c.set("notify.email.enabled", False)
        c.set("notify.macos.enabled", True)
        c.set("notify.bark.enabled", True)
        c.set("notify.bark.key", "testkey123")
        c.save()

        chs = notify_mod.active_channels(c)
        t.ok("活跃通道含 macos+bark", "macos" in chs and "bark" in chs)

        res = notify_mod.send_alert(c, subject="测", body="正文\n第二行")
        t.ok("双通道至少一个成功", res.get("ok") is True)
        t.ok("macos mock 收到", macos_box and macos_box[0].get("title") == "测")
        t.ok("bark mock 收到", bark_box and bark_box[0].get("key") == "testkey123")

        esc = notify_mod._escape_applescript('a"b\\c')
        t.ok("AppleScript 转义", '\\' in esc and '"' in esc)

        notify_mod.set_test_bark(lambda **kw: (_ for _ in ()).throw(RuntimeError("bark fail")))
        macos_box.clear()
        bark_box.clear()
        partial = notify_mod.send_alert(c, subject="部分", body="x")
        t.ok("单通道失败仍 ok", partial.get("ok") is True)
        t.ok("macos 仍发出", macos_box)

        notify_mod.set_test_macos(lambda **kw: (_ for _ in ()).throw(RuntimeError("mac fail")))
        notify_mod.set_test_bark(lambda **kw: (_ for _ in ()).throw(RuntimeError("bark fail")))
        all_fail = notify_mod.send_alert(c, subject="全灭", body="x")
        t.ok("全通道失败", all_fail.get("ok") is False)
    finally:
        notify_mod.set_test_macos(None)
        notify_mod.set_test_bark(None)


def check_notify_setup(t: Suite, home: str) -> None:
    """setup-notify 向导落盘。"""
    from .phases import IO

    t.head("观察池 · 通知通道向导")

    cfg_path = os.path.join(home, "notify_wizard.json")
    cfg = Config({"paths": {"data_dir": "notify_wizard_data"}}, path=cfg_path)
    macos_box: List[dict] = []

    notify_mod.set_test_macos(lambda **kw: macos_box.append(kw))
    try:
        io = IO(answers={
            "macos_enable": "y",
            "bark_enable": "y",
            "bark_key": "mybarkkey",
            "send_test": "y",
        }, interactive=False, quiet=True)
        res = notify_setup_mod.run_wizard(cfg=cfg, io=io)
        t.ok("向导落盘", res.get("saved") is True)
        t.ok("Bark key 写入", cfg.get("notify.bark.key") == "mybarkkey")
        t.ok("alert 开启", cfg.get("alert.enabled") is True)
        t.ok("测试推送 mock", res.get("test_ok") is True and macos_box)
    finally:
        notify_mod.set_test_macos(None)


# ==================================================================== 方案 E / 自动 review

def check_t3_attribution_and_scheduled_review(t: Suite, c: Config) -> None:
    """T+3 归因（方案 E）+ scheduled_review 守卫。"""
    from tea.phases import IO
    from tea.reporting import weekly as weekly_mod

    t.head("归因 · T+3 周报 + 自动 review")

    t.eq("方案 A 默认 rank 上限", c.get("strategy.winrate_sector_rank_buyable_max"), 3)
    t.eq("方案 A seed_min_sector_rank", c.get("strategy.seed_min_sector_rank"), 3)
    t.eq("方案 A sector_relax_rank_nozt", c.get("seed.sector_relax_rank_nozt"), 3)
    t.ok("review.scheduled_enabled 默认开", c.get("review.scheduled_enabled") is True)
    from tea.config import schedules as sched_mod
    t.eq("scheduler.review 默认 15:01",
         sched_mod.format_hm(c.get("scheduler.review.hour"), c.get("scheduler.review.minute")), "15:01")
    t.ok("seed_scan 与 scheduler.seed_plan 一致", sched_mod.seed_scan_should_match(c))
    plist = sched_mod.render_plist("review", c.data_dir(), python_exe="python3", cfg=c)
    t.ok("review plist 含 15:01",
         "<key>Hour</key><integer>15</integer>" in plist
         and "<key>Minute</key><integer>1</integer>" in plist
         and "com.tea.review" in plist)
    t.ok("review plist 直调 python -m tea review --scheduled",
         "<string>-m</string>" in plist
         and "<string>review</string>" in plist
         and "<string>--scheduled</string>" in plist
         and "review-cron.sh" not in plist)
    t.ok("launchd list 含 review", "review:" in sched_mod.trigger_summary(c))

    ft_mod.save_records([
        {"date": "2026-08-01", "code": "600001", "stage": "萌芽", "sector_rank": 2,
         "chg_pct": 4.0, "track": "可买", "result": "win", "next_chg": 3.5,
         "chg_t3": 2.0},
        {"date": "2026-08-02", "code": "600002", "stage": "萌芽", "sector_rank": 4,
         "chg_pct": 6.0, "track": "观察", "result": "loss", "next_chg": -1.0,
         "chg_t3": -2.0},
        {"date": "2026-08-03", "code": "600003", "stage": "突破", "sector_rank": 1,
         "chg_pct": 8.0, "track": "观察", "result": None},
        # T+1 涨 3.5% 但 T+3 转负：result=win 而 T+3 下跌，专门制造口径分歧
        {"date": "2026-08-04", "code": "600004", "stage": "过热", "sector_rank": 2,
         "chg_pct": 6.0, "track": "可买", "result": "win", "next_chg": 3.5,
         "chg_t3": -1.5,
         "scoring_dims": [{"name": "板块强度", "score": 2, "max": 2},
                          {"name": "大盘趋势", "score": 0, "max": 1},
                          {"name": "消息面", "score": 0, "max": 0},
                          {"name": "市值区间", "score": 2, "max": 2},
                          {"name": "量价结构", "score": 1, "max": 2},
                          {"name": "止损结构", "score": 1, "max": 1}]},
    ], c, merge_disk=False)

    st = ft_mod.t3_attribution(c)
    t.eq("T+3 回填 3 条", st["total_n"], 3)
    t.eq("萌芽 T+3 样本", st["mengya_n"], 2)
    t.eq("T+1/T+3 方向分歧计 1 条", st["t1_t3_disagree_n"], 1)
    t.eq("方向分歧分母只数已回填 result", st["t1_t3_compare_n"], 3)
    t.eq("共振有效分桶（2+0+2+1=5 → 有效4-5）", st["res"].get("有效4-5", {}).get("n"), 1)
    t.ok("format_t3 含萌芽", "萌芽专看" in ft_mod.format_t3_attribution(c))
    t.ok("format_t3 含方向分歧", "方向不一致" in ft_mod.format_t3_attribution(c))
    t.ok("format_t3 含共振有效分", "共振有效分" in ft_mod.format_t3_attribution(c))

    # 只数会变的维度：消息面 0/0 与止损结构恒满都不进有效分
    t.eq("有效分排除消息面/止损结构",
         ft_mod.resonance_core_score([
             {"name": "板块强度", "score": 2, "max": 2},
             {"name": "止损结构", "score": 0, "max": 1},
             {"name": "消息面", "score": 0, "max": 1},
         ]), (2, 2))

    # 条件桶：同一涨幅区间里板块强度 2 与 0 要分开统计，不能只看单调桶。
    # 涨幅用 12%：避开磁盘上其它 5.5~7.5% 样本，断言才不受执行顺序影响。
    ft_mod.save_records([
        {"date": "2026-08-05", "code": "600005", "stage": "突破", "chg_pct": 12.2,
         "vol_ratio": 1.1, "chg_t3": -3.0, "exitc_t3": -3.0,
         "scoring_dims": [{"name": "板块强度", "score": 0, "max": 2}]},
        {"date": "2026-08-06", "code": "600006", "stage": "突破", "chg_pct": 12.4,
         "vol_ratio": 2.0, "chg_t3": 2.0,
         "scoring_dims": [{"name": "板块强度", "score": 2, "max": 2}]},
    ], c)
    cond = ft_mod.horizon_conditional(cfg=c)
    t.eq("条件桶：默认档只收 5.5~7.5%（12% 的样本不计入）", cond["all"]["n"], 2)
    cond2 = ft_mod.horizon_conditional(chg_lo=12.0, chg_hi=13.0, cfg=c)
    t.eq("条件桶：按指定区间拆板块强度0", cond2["by_sector"].get("板块强度0", {}).get("n"), 1)
    t.eq("条件桶：按指定区间拆板块强度2", cond2["by_sector"].get("板块强度2", {}).get("n"), 1)
    t.eq("条件桶：量比<1.2 单独计数", cond2["by_vr"].get("量比<1.2", {}).get("n"), 1)
    cw = ft_mod.chase_weak_volume(cfg=c)
    t.eq("高位没量交集：只收 12.2% 那条（量比 1.1）", cw["codes"], ["600005"])
    t.eq("高位没量交集：胜负与均值", (cw["win"], round(cw["avg"], 2)), (0, -3.0))
    t.eq("成交模拟：同一根 K 线先止损", ft_mod._simulate_exit(
        [{"low": 9.0, "high": 12.0, "close": 11.0}], 10.0, 6.0, 15.0), -6.0)
    t.eq("成交模拟：止损价成交", ft_mod._simulate_exit(
        [{"low": 9.3, "high": 10.2, "close": 9.4}], 10.0, 6.0, 15.0), -6.0)
    t.ok("周报含三日持有段", "三日持有 T+3>0" in weekly_mod.render_md(cfg=c))

    c.set("review.scheduled_enabled", False)
    skip = runner_mod.scheduled_review(cfg=c, force=False)
    t.eq("关 scheduled 跳过", skip.get("skip"), "scheduled_disabled")
    c.set("review.scheduled_enabled", True)

    state_path = c.data_file("review_scheduled_state_file")
    if os.path.exists(state_path):
        os.remove(state_path)
    mk = FakeMarket(c)
    done = runner_mod.scheduled_review(cfg=c, market=mk,
                                       io=IO(interactive=False, quiet=True), force=True)
    t.ok("force review 无 skip", "skip" not in done)
    t.ok("state 已写入", os.path.exists(state_path))
    t.ok("state 记录今日", bool(utils.read_json(state_path, default={}).get("last_date")))


# ==================================================================== F17 周报邮件

def check_weekly_email(t: Suite, c: Config) -> None:
    """每周选股周报：发送 / 去重 / 失败不 advance state。"""
    from tea.reporting import weekly as weekly_mod

    t.head("周报 · 选股邮件")

    sent_box: List[dict] = []

    def _fake_sender(**kw) -> None:
        sent_box.append(kw)

    state_path = c.data_file("weekly_email_state_file")
    if os.path.exists(state_path):
        os.remove(state_path)

    c.set("weekly_email.enabled", True)
    c.set("notify.email.enabled", True)
    c.set("notify.email.smtp_host", "smtp.163.com")
    c.set("notify.email.smtp_user", "test@163.com")
    c.set("notify.email.smtp_password", "secret")
    c.set("notify.email.from_addr", "test@163.com")
    c.set("notify.email.to_addrs", ["recv@163.com"])
    c.save()

    from unittest import mock
    thu_noon = _dt.datetime(2026, 9, 10, 12, 0, 0)  # 周四，固定测 require_friday 守卫
    with mock.patch.object(weekly_mod.utils, "now", return_value=thu_noon):
        skip = weekly_mod.send_email_report(cfg=c, force=False)
    t.eq("非周五跳过", skip.get("skip"), "not_friday")

    res = weekly_mod.send_email_report(cfg=c, force=True, sender=_fake_sender)
    t.ok("force 发信成功", res.get("ok") is True)
    t.ok("邮件已 mock", len(sent_box) == 1)
    t.ok("主题含选股周报", "选股周报" in (sent_box[0].get("subject") or ""))
    t.ok("正文含核心一览", "核心一览" in (sent_box[0].get("body") or ""))
    t.ok("正文不含完整周报", "======== 完整周报 ========" not in (sent_box[0].get("body") or ""))
    t.ok("state 已记录", weekly_mod.is_sent_this_week(c))

    c.set("weekly_email.require_friday", False)
    c.save()
    sent_box.clear()
    res2 = weekly_mod.send_email_report(cfg=c, force=False, sender=_fake_sender)
    t.eq("同周去重", res2.get("skip"), "already_sent")
    t.ok("去重后无新邮件", not sent_box)

    notify_mod.set_test_sender(lambda **kw: (_ for _ in ()).throw(RuntimeError("smtp fail")))
    os.remove(state_path)
    fail = weekly_mod.send_email_report(cfg=c, force=True)
    t.ok("发信失败不写 state", fail.get("ok") is False)
    t.ok("失败后可重试", not weekly_mod.is_sent_this_week(c))
    notify_mod.set_test_sender(None)

    c.set("weekly_email.enabled", False)
    c.save()
    off = weekly_mod.send_email_report(cfg=c, force=False)
    t.eq("weekly_email 关闭跳过", off.get("skip"), "weekly_email_disabled")


# ==================================================================== 路径 / 打包

def check_paths(t: Suite) -> None:
    """运行时数据目录三级优先级：$TEA_HOME > ~/.tea/（打包版）> CWD（源码版）。

    打包成 .app / .exe 后可执行文件内部不可写，又不能因此改变源码运行的落盘
    位置（用户现有的 ./data 得原地不动），所以两种形态要分开验。
    """
    t.head("路径 · 运行时数据目录")
    old_home = os.environ.get(paths.HOME_ENV)
    old_cfg = os.environ.get(paths.CONFIG_ENV)
    old_frozen = getattr(sys, "frozen", None)
    # 两个分支会真的在 $HOME 下建目录（正是被测行为），记下原本存不存在，
    # 自测结束后把自己建的空目录清掉，不往用户家目录里留渣。
    probe = os.path.join(os.path.expanduser("~"), ".tea_expand_probe")
    user_dir = os.path.join(os.path.expanduser("~"), paths.USER_DIR)
    pre_existing = {p for p in (probe, user_dir) if os.path.isdir(p)}

    def _restore() -> None:
        for k, v in ((paths.HOME_ENV, old_home), (paths.CONFIG_ENV, old_cfg)):
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        if old_frozen is None:
            if hasattr(sys, "frozen"):
                del sys.frozen
        else:
            sys.frozen = old_frozen
        for p in (probe, user_dir):
            if p in pre_existing:
                continue
            try:
                os.rmdir(p)        # 只能删空目录：里面真有数据就不碰
            except OSError:
                pass

    try:
        tmp = tempfile.mkdtemp(prefix="tea_paths_")
        os.environ.pop(paths.CONFIG_ENV, None)

        # ---- ① $TEA_HOME 最优先（源码版）
        os.environ[paths.HOME_ENV] = tmp
        if hasattr(sys, "frozen"):
            del sys.frozen
        t.eq("TEA_HOME 直接定位基准目录", str(paths.data_dir()), tmp)
        t.eq("配置落在基准目录下", str(paths.config_path()),
             os.path.join(tmp, paths.CONFIG_NAME))

        # ---- ② $TEA_HOME 即使在打包版也压过 ~/.tea（用户显式指定优先）
        sys.frozen = True
        t.eq("打包版下 TEA_HOME 仍然最优先", str(paths.data_dir()), tmp)
        t.ok("is_frozen 识别打包运行", paths.is_frozen() is True)

        # ---- ③ 打包版无 TEA_HOME → ~/.tea/
        os.environ.pop(paths.HOME_ENV, None)
        t.eq("打包版默认写 ~/.tea/", str(paths.data_dir()), user_dir)
        t.ok("~/.tea/ 自动创建", os.path.isdir(user_dir))

        # ---- ④ 源码版无 TEA_HOME → CWD（历史行为不变）
        del sys.frozen
        t.eq("源码版默认回落 CWD", str(paths.data_dir()), os.getcwd())
        t.ok("源码版不自称打包运行", paths.is_frozen() is False)

        # ---- ⑤ $TEA_CONFIG 跌过基准目录
        explicit = os.path.join(tmp, "elsewhere.json")
        os.environ[paths.CONFIG_ENV] = explicit
        t.eq("TEA_CONFIG 直指配置文件", str(paths.config_path()), explicit)
        os.environ.pop(paths.CONFIG_ENV, None)

        # ---- ⑥ ~ 展开（用户手写 TEA_HOME=~/x 时 shell 不一定帮展）
        os.environ[paths.HOME_ENV] = os.path.join("~", ".tea_expand_probe")
        t.eq("TEA_HOME 里的 ~ 会展开", str(paths.data_dir()), probe)

        # ---- ⑦ 转发一致：config_store 不再自己算路径
        os.environ[paths.HOME_ENV] = tmp
        t.eq("config_store.home_dir 走 paths", config_store.home_dir(), str(paths.data_dir()))
        t.eq("config_store.config_path 走 paths",
             config_store.config_path(), str(paths.config_path()))
        t.eq("环境变量常量同一份",
             (config_store.HOME_ENV, config_store.CONFIG_ENV, config_store.CONFIG_NAME),
             (paths.HOME_ENV, paths.CONFIG_ENV, paths.CONFIG_NAME))

        # ---- ⑧ Config 实际落盘仍在基准目录下的 data/ 子目录
        c = Config({}, path=os.path.join(tmp, "probe.json"))
        t.eq("data 子目录拼在基准目录下", c.data_dir(), os.path.join(tmp, "data"))
        t.ok("data_file 落在沙箱内",
             c.data_file("watch_pool_file").startswith(tmp), c.data_file("watch_pool_file"))
    finally:
        _restore()


def check_daily_logs(t: Suite, cfg: Config) -> None:
    """操作日录：按类别分目录、按天单文件；无写入则不创建。"""
    t.head("日志 · 操作日录")
    day = "2099-01-15"
    path = logger_mod.daily_log_path("seed", cfg, day=day)
    t.ok("日录路径含类别与日期", path.endswith(os.path.join("daily", "seed", f"{day}.log")))
    t.ok("首次写入前文件不存在", not os.path.exists(path))
    t.ok("append 成功", logger_mod.append_daily_log("seed", "probe", cfg, day=day))
    t.ok("写入后文件存在", os.path.exists(path))
    with open(path, "r", encoding="utf-8") as fh:
        body = fh.read()
    t.ok("内容含 probe", "probe" in body)
    t.ok("transcript 写入",
         logger_mod.write_daily_transcript("seed", ["line1", "line2"], cfg, day=day))
    with open(path, "r", encoding="utf-8") as fh:
        body2 = fh.read()
    t.ok("transcript 区块存在", "--- console ---" in body2 and "line1" in body2)
    try:
        logger_mod.daily_log_path("nope", cfg)
        t.ok("未知类别抛错", False)
    except ValueError:
        t.ok("未知类别抛错", True)
    with logger_mod.daily_log_session("review", cfg) as sess_path:
        t.ok("session 返回路径", sess_path.endswith(f"{utils.today_str()}.log"))
        logger_mod.get_logger("review").info("session probe")
    t.ok("session 后日录存在", os.path.exists(sess_path))
    today = utils.now().date()
    prune_day = (today - _dt.timedelta(days=10)).strftime("%Y-%m-%d")
    prune_keep = (today - _dt.timedelta(days=3)).strftime("%Y-%m-%d")
    for d in (prune_day, prune_keep):
        logger_mod.append_daily_log("seed", f"probe-{d}", cfg, day=d, with_ts=False)
    t.ok("保留期内文件存在", os.path.exists(logger_mod.daily_log_path("seed", cfg, day=prune_keep)))
    removed = logger_mod.prune_daily_logs("seed", cfg)
    t.ok("超期日录已清理", removed >= 1)
    t.ok("保留期内未删", os.path.exists(logger_mod.daily_log_path("seed", cfg, day=prune_keep)))
    t.ok("超期文件已删", not os.path.exists(logger_mod.daily_log_path("seed", cfg, day=prune_day)))


def check_error_log(t: Suite, cfg: Config) -> None:
    """集中错误日志：Python ERROR 与 cron 显式落盘均写入 logs/error.log。"""
    t.head("日志 · error.log")
    path = logger_mod.error_log_path(cfg)
    t.ok("error 路径", path.endswith(os.path.join("logs", "error.log")))
    t.ok("append 成功", logger_mod.append_error_log("probe-error", source="selftest", cfg=cfg))
    t.ok("写入后文件存在", os.path.exists(path))
    with open(path, "r", encoding="utf-8") as fh:
        body = fh.read()
    t.ok("含 source 标记", "[selftest]" in body and "probe-error" in body)
    logger_mod.get_logger("selftest").error("handler-probe")
    with open(path, "r", encoding="utf-8") as fh:
        body2 = fh.read()
    t.ok("logging.ERROR 同步落盘", "handler-probe" in body2)


def check_ops_summary(t: Suite, cfg: Config) -> None:
    """launchd stderr→error.log + 日终运维摘要邮件。"""
    from tea.reporting import ops_summary as ops_mod

    t.head("运维 · stderr 同步 + 日终摘要")

    log_dir = cfg.logs_dir()
    os.makedirs(log_dir, exist_ok=True)
    stderr_path = os.path.join(log_dir, "launchd-watch-alert.stderr.log")
    with open(stderr_path, "w", encoding="utf-8") as fh:
        fh.write("ModuleNotFoundError: No module named 'tea'\n")
        fh.write("ModuleNotFoundError: No module named 'tea'\n")

    res = ops_mod.sync_launchd_stderr(cfg, jobs=("watch_alert",))
    t.ok("stderr 同步有新增", int(res.get("errors") or 0) >= 1)
    err_path = logger_mod.error_log_path(cfg)
    with open(err_path, "r", encoding="utf-8") as fh:
        err_body = fh.read()
    t.ok("error.log 含 launchd 来源", "launchd:launchd-watch-alert" in err_body)
    t.ok("重复行已折叠", "(×2)" in err_body)

    res2 = ops_mod.sync_launchd_stderr(cfg, jobs=("watch_alert",))
    t.eq("二次同步无新增", int(res2.get("errors") or 0), 0)

    day = utils.today_str()
    logger_mod.append_daily_log("seed", "probe seed", cfg, day=day, with_ts=False)
    logger_mod.append_daily_log("winrate", "done winrate-scan added=1", cfg, day=day, with_ts=False)
    logger_mod.append_daily_log("review", "done review", cfg, day=day, with_ts=False)
    tea_log = os.path.join(log_dir, "tea.log")
    with open(tea_log, "a", encoding="utf-8") as fh:
        fh.write(f"{day} 10:00:00 +0800 INFO [tea.alert] tea.alert scan start n=1\n")

    status = ops_mod.collect_daily_status(day, cfg, stderr_res=res)
    t.ok("seed 状态正常", any(x.get("name") == "seed-plan" and x.get("ok") for x in status["tasks"]))
    t.ok("watch-alert 有心跳", status.get("alert_count", 0) >= 1)
    body = ops_mod.format_summary_text(status, cfg)
    t.ok("摘要含定时任务", "seed-plan" in body and "winrate-scan" in body and "watch-alert" in body)

    sent_box: List[dict] = []

    def _fake_sender(**kw) -> None:
        sent_box.append(kw)

    cfg.set("ops_summary.enabled", True)
    cfg.set("notify.email.enabled", True)
    cfg.set("notify.email.smtp_host", "smtp.163.com")
    cfg.set("notify.email.smtp_user", "test@163.com")
    cfg.set("notify.email.smtp_password", "secret")
    cfg.set("notify.email.from_addr", "test@163.com")
    cfg.set("notify.email.to_addrs", ["recv@163.com"])
    cfg.save()

    mail = ops_mod.send_daily_summary(cfg, force=True, stderr_res=res2, sender=_fake_sender)
    t.ok("force 发运维摘要", mail.get("ok") is True)
    t.ok("邮件已 mock", len(sent_box) == 1)
    t.ok("主题含日终摘要", "日终摘要" in (sent_box[0].get("subject") or ""))

    sent_box.clear()
    dup = ops_mod.send_daily_summary(cfg, force=False, stderr_res=res2, sender=_fake_sender)
    t.eq("同日去重", dup.get("skip"), "already_sent")
    t.ok("去重后无新邮件", not sent_box)


def check_packaging(t: Suite) -> None:
    """打包规格的隐式导入清单必须盖住磁盘上所有模块。

    tea 大量走「按字符串取实现」（data.providers 按 market.data_sources 选源、
    phases 由菜单分派），PyInstaller 静态分析看不到，漏一个就是用户点到那个
    菜单才 ImportError 崩——而且只在打包版上复现。新增模块忘了同步 spec 时，
    这一条当场变红，不用等到发给用户。
    """
    t.head("打包 · spec 隐式导入")
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    spec_path = os.path.join(root, "packaging", "tea.spec")
    if not os.path.exists(spec_path):
        t.ok("packaging/tea.spec 存在", False, spec_path)
        return
    t.ok("packaging/tea.spec 存在", True)
    with open(spec_path, "r", encoding="utf-8") as f:
        spec = f.read()

    # 磁盘上的真实模块名（__init__.py 折成包名）
    mods = set()
    pkg_root = os.path.join(root, "tea")
    for dirpath, dirnames, filenames in os.walk(pkg_root):
        dirnames[:] = [d for d in dirnames if d != "__pycache__"]
        for name in filenames:
            if not name.endswith(".py"):
                continue
            rel = os.path.relpath(os.path.join(dirpath, name), root)
            parts = rel[:-3].split(os.sep)
            if parts[-1] == "__init__":
                parts.pop()
            mods.add(".".join(parts))
    missing = sorted(m for m in mods if f'"{m}"' not in spec)
    t.ok(f"{len(mods)} 个模块全在 hiddenimports 里",
         not missing, "漏：" + ", ".join(missing) if missing else "")
    t.ok("数据源子包逐个列出",
         all(f'"tea.data.providers.{p}"' in spec
             for p in ("eastmoney", "tencent", "sina", "netease", "ifeng")))

    # macOS bundle 与控制台：交互式 CLI 不能被打成哑巴
    t.ok("bundle id 为 com.dataosir.tea", '"com.dataosir.tea"' in spec)
    t.ok("CFBundleName = TEA", '"CFBundleName": APP_NAME' in spec and 'APP_NAME = "TEA"' in spec)
    t.ok("LSBackgroundOnly 为 False", '"LSBackgroundOnly": False' in spec)
    t.ok("入口点是 tea/__main__.py", '"tea", "__main__.py"' in spec)
    t.ok("默认保留控制台", 'CONSOLE = os.environ.get("TEA_NO_CONSOLE") != "1"' in spec)
    t.ok("测试/科计包已排除",
         all(f'"{x}"' in spec for x in ("pytest", "ruff", "numpy")))


# ==================================================================== launchd doctor

def check_launchd_doctor(t: Suite, c: Config) -> None:
    """launchd 健康检查：对比 plist TEA_HOME/Python 与当前环境。"""
    import plistlib
    from tea.config import launchd_doctor as doc_mod
    from tea.config.schedules import JOBS, get_job

    t.head("launchd · doctor")

    agent = tempfile.mkdtemp(prefix="tea_launchd_agent_")
    home = str(c.data_dir())
    py = sys.executable
    all_labels = set()
    for jid in JOBS:
        job = get_job(jid)
        all_labels.add(job.label)
        argv = [py, "-m", "tea"]
        if job.tea_argv:
            argv.extend(job.tea_argv)
        elif job.tea_command:
            argv.append(job.tea_command)
        plist_path = os.path.join(agent, f"{job.label}.plist")
        with open(plist_path, "wb") as fh:
            plistlib.dump({
                "Label": job.label,
                "WorkingDirectory": home,
                "EnvironmentVariables": {"TEA_HOME": home},
                "ProgramArguments": argv,
            }, fh)

    ok_res = doc_mod.diagnose(c, tea_home=home, agent_dir=agent, loaded_labels=all_labels)
    t.ok("doctor 匹配环境通过", ok_res.get("ok"))
    txt = doc_mod.format_report(ok_res)
    t.ok("doctor 报告含 TEA_HOME", home in txt)

    bad_agent = tempfile.mkdtemp(prefix="tea_launchd_bad_")
    bad_path = os.path.join(bad_agent, "com.tea.review.plist")
    with open(bad_path, "wb") as fh:
        plistlib.dump({
            "Label": "com.tea.review",
            "WorkingDirectory": "/tmp/old-tea",
            "EnvironmentVariables": {"TEA_HOME": "/tmp/old-tea"},
            "ProgramArguments": [py, "-m", "tea", "review", "--scheduled"],
        }, fh)
    bad_res = doc_mod.diagnose(c, tea_home=home, agent_dir=bad_agent)
    t.ok("doctor 路径漂移报错", not bad_res.get("ok"))
    t.ok("doctor 含不一致提示",
         any("不一致" in i.get("message", "") for i in bad_res.get("issues") or []))

    stale_agent = tempfile.mkdtemp(prefix="tea_launchd_stale_")
    stale_job = get_job("seed_plan")
    stale_plist = os.path.join(stale_agent, f"{stale_job.label}.plist")
    with open(stale_plist, "wb") as fh:
        plistlib.dump({
            "Label": stale_job.label,
            "WorkingDirectory": home,
            "EnvironmentVariables": {"TEA_HOME": home},
            "ProgramArguments": [py, "-m", "tea", "seed-plan"],
        }, fh)
    stale_log = os.path.join(c.logs_dir(), stale_job.stderr_log)
    os.makedirs(os.path.dirname(stale_log), exist_ok=True)
    with open(stale_log, "w", encoding="utf-8") as fh:
        fh.write("/bin/bash: ops/seed-plan-cron.sh: Operation not permitted\n")
    stale_res = doc_mod.diagnose(c, tea_home=home, agent_dir=stale_agent,
                                 loaded_labels={stale_job.label})
    t.ok("doctor 识别旧 stderr 误报",
         any("stderr 含旧版误报" in i.get("message", "") for i in stale_res.get("issues") or []))
    t.ok("_stderr_looks_stale", doc_mod._stderr_looks_stale(
        {"ProgramArguments": [py, "-m", "tea", "seed-plan"]},
        "Operation not permitted seed-plan-cron.sh"))
    fix_res = doc_mod.diagnose(c, tea_home=home, agent_dir=stale_agent,
                               loaded_labels={stale_job.label}, fix=True)
    t.ok("doctor --fix 清空 stderr", (fix_res.get("cleared_stderr") or {}).get("count", 0) >= 1)
    t.ok("fix 后 stderr 为空", not os.path.getsize(stale_log))


# ==================================================================== 入口

def main(verbose: bool = True, cfg: Optional[Config] = None) -> int:
    """在临时 TEA_HOME 下跑全部检查，不触碰真实数据目录。"""
    tmp = tempfile.mkdtemp(prefix="tea_selftest_")
    old_home = os.environ.get(config_store.HOME_ENV)
    os.environ[config_store.HOME_ENV] = tmp
    try:
        c = config_store.load_config(reload=True)
        # 自测环境：允许非交易日/非窗口运行，其余阈值全部用默认值
        c.set("timing.allow_weekend_ops", True)
        c.set("strategy.block_off_window_eval", False)
        c.set("strategy.require_standard_window_for_buy", False)
        c.set("report.write_seed_trace", True)
        c.save()
        # cli.main 可能已对真实 cfg 初始化过 logging；沙箱内须重绑 handler。
        logger_mod.reset_logging()
        logger_mod.init_logging(c)

        t = Suite(verbose)
        if verbose:
            print("=" * 56)
            print(f"XJB_TRADE 离线自测（沙盒 {tmp}）")
            print(f"可调参数 {config_store.count_params()} 个")
            print("=" * 56)

        sent_mod.clear_cache()
        mk = FakeMarket(c)
        check_raw_parsing(t, c)
        check_clist_paging(t, c)
        check_sector_backup(t, c)
        check_disk_fallback(t, c)
        check_ztpool_fallback(t, c)
        check_host_failover(t, c)
        check_providers(t, c)
        check_probe(t, c)
        sent = check_sentiment(t, c, mk)
        idn = check_identity(t, c, mk)
        lv = check_levels(t, c, mk)
        check_scoring(t, c, mk, sent, lv)
        check_winrate_score(t, c)
        check_veto(t, c, mk, idn)
        check_position(t, c)
        check_manual_position(t, c, mk)
        check_colors(t)
        check_gates(t, c, mk, sent)
        check_seed(t, c, mk, sent)
        check_market_trend_deduction(t, c, mk)
        check_winrate_gate(t, c, mk)
        check_sector_tradeable(t, c, mk)
        check_lowbuy_pool(t, c, mk)
        check_plan_labels(t, c, mk, sent)
        check_plan_clear(t, c)
        check_plan_check_clear_prompt(t, c)
        check_plan_recheck(t, c)
        check_plan_buy_remove(t, c, mk)
        check_leader_relax(t, c)
        check_menu(t, c)
        check_config_migration(t, tmp)
        check_onboarding(t, tmp)
        check_paths(t)
        check_daily_logs(t, c)
        check_launchd_doctor(t, c)
        check_error_log(t, c)
        check_ops_summary(t, c)
        check_packaging(t)
        check_end_to_end(t, c, mk, sent)
        check_followthrough(t, c)
        from tea.tests.checks.followthrough import (
            check_backfill_roll_forward,
            check_backfill_dual_base,
            check_data_quality_exclusion,
            check_gate_blocked_recent,
            check_sector_chg_backfill,
            check_shadow_lab,
            check_mode_channel_stats,
            check_winrate_seed_fields,
            check_winrate_watch_full_persist,
        )
        check_winrate_seed_fields(t, c)
        check_mode_channel_stats(t, c)
        check_gate_blocked_recent(t, c)
        check_winrate_watch_full_persist(t, c, mk)
        check_backfill_roll_forward(t, c)
        check_backfill_dual_base(t, c)
        check_data_quality_exclusion(t, c)
        check_sector_chg_backfill(t, c)
        check_shadow_lab(t, c)
        from tea.tests.checks.timing import check_friday_caution
        check_friday_caution(t, c)
        from tea.tests.checks.screening import (
            check_scan_at_persist,
            check_seed_email,
            check_winrate_email,
            check_winrate_result_display,
            check_winrate_score_v2,
            check_winrate_sidecar_scan_details,
            check_winrate_t3_prob,
            check_scheduled_winrate_scan,
        )
        check_winrate_sidecar_scan_details(t, c, mk)
        check_winrate_result_display(t, c)
        check_winrate_t3_prob(t, c)
        check_winrate_score_v2(t, c)
        check_winrate_email(t, c)
        check_scheduled_winrate_scan(t, c, mk)
        check_seed_email(t, c)
        check_scan_at_persist(t, c)
        from tea.tests.checks.watch_pool import check_watch_track_prune
        check_watch_track_prune(t, c)
        from tea.tests.checks.alert_feed import check_alert_feed
        check_alert_feed(t, c)
        from tea.tests.checks.portfolio import (check_buy_record, check_edit_position,
                                                check_partial_close, check_account_stops,
                                                check_account_realert)
        check_buy_record(t, c)
        check_edit_position(t, c)
        check_partial_close(t, c)
        check_account_stops(t, c)
        check_account_realert(t, c)
        from tea.tests.checks.long_book import check_long_book
        check_long_book(t, c)
        from tea.tests.checks.holdings import check_holdings
        check_holdings(t, c)
        from tea.tests.checks.outcomes import check_calibration, check_signal_outcomes
        check_signal_outcomes(t, c)
        check_calibration(t, c)
        check_pricetrack(t, c, mk)
        check_watch_alert(t, c)
        check_position_alert(t, c, mk)
        check_email_setup(t, tmp)
        check_notify_push(t, c)
        check_notify_setup(t, tmp)
        check_t3_attribution_and_scheduled_review(t, c)
        check_weekly_email(t, c)
        from tea.tests.checks.reporting import (
            check_alert_reports, check_email_digest, check_quality_reports,
        )
        check_email_digest(t, c)
        check_quality_reports(t, c)
        check_alert_reports(t, c)
        return t.report()
    finally:
        sent_mod.clear_cache()
        if old_home is None:
            os.environ.pop(config_store.HOME_ENV, None)
        else:
            os.environ[config_store.HOME_ENV] = old_home
        config_store.load_config(reload=True)


if __name__ == "__main__":
    raise SystemExit(main())
