"""长线只读汇总 selftest。"""
from __future__ import annotations

import os
import tempfile
from typing import TYPE_CHECKING, List, Optional

from tea.analysis import long_book, stats as stats_mod
from tea.portfolio import accounts as accounts_mod
from tea.portfolio import portfolio, trades as trades_mod

if TYPE_CHECKING:
    from tea.config.config_store import Config
    from tea.selftest import Suite


class _PathMarket:
    """合成 K 线：entry=10 → low 最低 8、high 最高 12；close 分列成本上下。"""

    def __init__(self, fail_codes=None):
        self.fail_codes = set(fail_codes or [])

    def get_klines(self, code: str, limit: Optional[int] = None,
                   secid: Optional[str] = None) -> List[dict]:
        if code in self.fail_codes:
            raise RuntimeError("kline down")
        # 5 根：close 9,11,9,10,10 → 水下 2 天；low 含 8；high 含 12
        days = ["2026-01-02", "2026-01-05", "2026-01-06", "2026-01-07", "2026-01-08"]
        closes = [9.0, 11.0, 9.0, 10.0, 10.0]
        lows = [8.5, 10.0, 8.0, 9.5, 9.8]
        highs = [9.5, 12.0, 9.5, 10.5, 10.2]
        return [{"date": d, "open": c, "close": c, "low": lo, "high": hi, "volume": 1}
                for d, c, lo, hi in zip(days, closes, lows, highs)]


def check_long_book(t: Suite, cfg: Config) -> None:
    t.head("长线 · 只读汇总（MAE/水下/触及止损）")
    from tea.config.config_store import Config

    # ---- 纯函数路径指标
    bars = _PathMarket().get_klines("600001")
    m = long_book.path_metrics(10.0, bars, stop=8.0,
                               opened_date="2026-01-02", today="2026-01-08")
    t.eq("MAE%=-20", m.get("mae_pct"), -20.0, tol=1e-6)
    t.eq("MFE%=20", m.get("mfe_pct"), 20.0, tol=1e-6)
    t.eq("水下天数", m.get("underwater_days"), 2)
    t.eq("触及止损边界", m.get("touched_stop"), True)
    t.eq("持有天数", m.get("hold_days"), 6)

    m2 = long_book.path_metrics(10.0, bars, stop=7.0,
                                opened_date="2026-01-02", today="2026-01-08")
    t.eq("未触及更低止损", m2.get("touched_stop"), False)

    m3 = long_book.path_metrics(10.0, bars, stop=None,
                                opened_date="2026-01-02", today="2026-01-08")
    t.eq("无止损则 touched=None", m3.get("touched_stop"), None)

    # ---- 沙箱：开仓 + 流水过滤
    old_home = os.environ.get("TEA_HOME")
    home = tempfile.mkdtemp(prefix="tea_long_book_")
    os.environ["TEA_HOME"] = home
    try:
        c = Config({}, path=os.path.join(home, "tea_config.json"))
        portfolio.set_capital(100000.0, c)
        portfolio.record_buy("600701", "长线测", 100, 10.0, c,
                             account=accounts_mod.ACCOUNT_LONG)
        # 改建仓日对齐合成 K
        st = portfolio.load_state(c)
        for p in st["positions"]:
            if p.get("code") == "600701":
                p["opened_date"] = "2026-01-02"
                p["stop"] = 8.0
                p["sl_pct"] = 20.0
        portfolio.save_state(st, c)

        portfolio.record_buy("600702", "短线对照", 100, 10.0, c,
                             account=accounts_mod.ACCOUNT_SHORT, sl_pct=6, tp_pct=15)

        open_sum = long_book.summarize_open_long(c, _PathMarket())
        t.eq("未平仓只含 long", open_sum.get("n"), 1)
        row = open_sum["rows"][0]
        t.eq("汇总 MAE", row.get("mae_pct"), -20.0, tol=1e-6)
        t.eq("汇总触及止损", row.get("touched_stop"), True)

        # 单票 K 线失败不影响其它（这里只有一只失败）
        bad = long_book.summarize_open_long(c, _PathMarket(fail_codes={"600701"}))
        t.eq("失败仍计 1 行", bad.get("n"), 1)
        t.ok("失败有 quote_error", bool(bad["rows"][0].get("quote_error")))
        t.eq("失败 errors=1", bad.get("errors"), 1)

        # 平仓：一笔 long、一笔 short（无 account 视为 short）
        trades_mod.close_position("600701", 11.0, "测平长", c,
                                  account=accounts_mod.ACCOUNT_LONG)
        # 再开一只 long 保持未平仓段非空
        portfolio.record_buy("600703", "长线二", 100, 10.0, c,
                             account=accounts_mod.ACCOUNT_LONG)
        st = portfolio.load_state(c)
        for p in st["positions"]:
            if p.get("code") == "600703":
                p["opened_date"] = "2026-01-02"
                p["stop"] = 8.0
        portfolio.save_state(st, c)

        closed = long_book.summarize_closed_long(c)
        t.eq("平仓 long 笔数", closed.get("n"), 1)
        t.eq("平仓 perf.n", closed["perf"].get("n"), 1)

        # 流水过滤：无 account → short
        all_ts = [
            {"account": "long", "pnl": 1, "result": "win"},
            {"account": "short", "pnl": 2, "result": "win"},
            {"pnl": 3, "result": "win"},  # 缺省 short
        ]
        t.eq("过滤 long", len(long_book.filter_trades_by_account(all_ts, "long")), 1)
        t.eq("过滤 short 含缺省", len(long_book.filter_trades_by_account(all_ts, "short")), 2)

        # stats.overall account=
        st_all = stats_mod.overall(c)
        st_long = stats_mod.overall(c, account=accounts_mod.ACCOUNT_LONG)
        st_short = stats_mod.overall(c, account=accounts_mod.ACCOUNT_SHORT)
        t.ok("默认 stats 含全部有效流水", st_all["perf"]["n"] >= st_long["perf"]["n"])
        t.eq("stats --account long 仅 long", st_long["perf"]["n"], 1)
        t.ok("stats --account short 不含 long 平仓",
             st_short["perf"]["n"] == st_all["perf"]["n"] - st_long["perf"]["n"])

        txt = long_book.format_long_summary(
            long_book.summarize_open_long(c, _PathMarket()),
            long_book.summarize_closed_long(c),
            c,
        )
        t.ok("文案含只读页脚", long_book.FOOTER in txt)
        t.ok("文案含长线标题", "长线账户" in txt)
    finally:
        if old_home is None:
            os.environ.pop("TEA_HOME", None)
        else:
            os.environ["TEA_HOME"] = old_home
