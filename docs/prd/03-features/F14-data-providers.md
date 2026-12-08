# F14 · 行情数据源与降级链

## 1. 背景与目标

零强依赖下稳定取数：多源按序降级，单源能力不足则静默跳过并试下一家。领域翻译在 `market`，原始 HTTP 在 `fetcher`。

## 2. 用户故事 / 场景

- 默认链：腾讯 → 新浪 → 东财 → 网易 → 凤凰（2026-11 起腾讯排头：东财在当前网络出口常被 WAF 掐断 `clist`/`push2his`，排头会让每轮先白撞重试）。  
- 内网只放通东财：缩成单源，避免超时拖垮。  
- 境外：`market.use_env_proxy`。  

## 2.1 采集前探测与跨进程健康表（2026-11）

- 采集启动前并发探活各家源与东财 CDN 节点（`market.probe_enabled` / `probe_timeout_sec`），结论只作用于本次会话：不可达源写入降级链熔断、坏节点写入抓取器死节点集合，后续取数直接跳过、不再等超时。
- 探测失败（DNS 劫持 / 证书 / 超时 / 连接中断）统一熔断；`unsupported`（这家根本没这个接口）不计失败、不熔断。
- 健康结论落盘 `data/market_health.json`，launchd 每分钟新进程也记得冷却（`market.health_cooldown_min`，默认 30 分钟；≤0 关闭）；成功一次即解除冷却。
- 东财 `clist`（板块排名/涨跌家数/资金流唯一入口）单独探测：它和报价不是同一套 WAF 口径；探测不可用时本轮直接用磁盘兜底缓存，短超时（`market.eastmoney_clist_timeout_sec`）不再按全局 8s 白等。clist 失败先换一个 CDN 节点再探一次（最多 2 个节点）——单个节点被 WAF 掐断不等于接口不可用。clist 的跨进程冷却单独缩短为 `market.clist_cooldown_min`（默认 2 分钟），不跟着源级 30 分钟一起封；板块排名重试 `market.sector_retries` 默认 2 次（换节点），避免一次 reset 就整轮零候选。
- 涨停池（`push2ex` 不可用或返回空）回退 10jqka 涨停池备源（`market.ztpool_backup_enabled` / `ztpool_backup_url`），并在结果里标注 `fallback_source`。

## 2.2 板块排名备源与并行对冲（2026-11）

- 板块排名备源：东财 `clist` 失败时，先试同花顺行业一览表（`market.sector_backup_enabled` / `sector_backup_url`，GBK 页面）。备源是实时排名，优先于磁盘缓存；只有约 90 个行业、按涨幅降序只渲染前 50，且行业代码是 `881xxx` 而非东财 `BK`。
- 备源数据**不写东财磁盘缓存**，结果标记 `Market.sector_degraded`；共振分里板块强度按名次给半档（无涨停家数）。
- 降级日的成分股（有限版）：没有东财 `BK` 码时，改取同花顺行业详情页（`market.member_backup_url`，`881xxx`）首屏成分股作为**观察样本**，默认 `member_backup_pages=1`（每行业 20 只）、只扫排名最前的 `member_backup_top_sectors=10` 个行业（防同花顺反爬）。样本只有流通市值（无总市值）、也不是全量成员，因此：降级日**绝不产生可买**，可买候选一律并入观察，`runner.seed_plan` 不会写次日计划；影子胜率通道同样降为观察；降级结果不写影子池。`member_backup_enabled=False` 时恢复旧行为（直接跳过成分股扫描）。
- 板块名归一 + 已确认别名（如 `航空机场` ↔ `机场航运`），避免个股 `industry` 与备源行业对不上而丢板块上下文。
- **industry 空补识别**（2026-12）：腾讯等源报价不带行业时，`sector_context` 先东财单票补 `f127/f100`，仍无则在排名前 `member_backup_top_sectors` 个板块成分里反查代码（`tea/data/sector_resolve.py`）。只补板块上下文，不硬否决、不改报价缓存；结果短缓存 `market.industry_resolve_cache_sec`（默认 600s）。
- 并行对冲（自适应）：健康时只发一份请求；主源在本会话失手过（`_suspect`）后，下一次同方法请求在宽限期（`hedge_grace_sec`，先给主源）后并行问备源，先回有效数据者胜，总预算 `hedge_max_sec`、分支重试 `hedge_retries`。默认只对冲报价（`hedge_methods=["quote"]`，源对 腾讯/东财）。
- 对冲方法失败只标疑犯、不熔断（下轮还能并行试）；成功即清除疑犯。抓取器的超时/重试作用域改为线程本地，两条分支互不踩踏。

## 2.3 代理探活与直连回退（2026-11）

- 启动时对 `market.proxy_pool` 里每个代理做一次 TCP 探活（`market.proxy_probe_enabled` / `proxy_probe_timeout_sec`，默认 0.4s）：全部不可达则本次会话自动改直连并醒目提示；部分不可达只保留可用的。只影响本进程，不改配置。典型场景：Clash 关了但配置还指着 `127.0.0.1:7897`，不探活会让每条请求先喂死代理、五家源全挂。
- 错误分类新增 `proxy`：requests 的 `ProxyError` / urllib 的代理连接失败单独归类，不再混成「网络抖动 / HTTP 失败」。
- 代理级失败不污染源与节点：请求层不把 CDN 节点写进死名单、不写节点冷却；探测报告不把该源列入跳过清单、不写源/节点/clist 冷却，也不熔断降级链。代理恢复后下一轮立即可用，不必等 30 分钟冷却。
- 全部探测源都在冷却时视为一次系统性断网，本轮整轮破例重探（含 clist 与 CDN 节点），不留「源已恢复、板块排名还读旧缓存」的半吊子状态。

## 3. 功能范围

**In**

- `IDataProvider` 接口与 ChainedProvider  
- 五家 provider 实现（只覆盖真实能力）  
- 缓存、重试、超时、防封相关头（如新浪 Referer）  
- 指标纯函数（MA/ATR/斜率等）不联网  

**Out**

- 付费私有行情 SDK 作为硬依赖  
- 在 provider 内做交易决策  

## 4. 主流程与边界

1. Market 按配置顺序问源；采集入口先做一轮健康探测。  
2. 失败/空 → 下一家；全失败 → 上层 data_gap。已熔断的源/节点本会话直接跳过。  
3. `data/` 内部依赖单向：`indicators` → `cache` → `fetcher` → `market`。  

**边界**：涨停幅度按板块正确（主板 10% / 创业科创 20% / 北交所 30% / ST 5%）；错判会污染板块排序。

## 5. 关键配置键

| 键 | 用途 |
|---|---|
| `market.data_sources` | 有序列表 |
| `market.retries` / 超时 | 网络韧性 |
| `market.probe_enabled` / `probe_timeout_sec` | 采集前健康探测 |
| `market.health_cooldown_min` | 故障源/节点跨进程冷却（0 = 关闭） |
| `market.clist_cooldown_min` | clist 端点独立短冷却（默认 2 分钟） |
| `market.eastmoney_clist_timeout_sec` | clist 专用短超时 |
| `market.sector_retries` | 板块排名重试次数（默认 2，换节点） |
| `market.ztpool_backup_enabled` / `ztpool_backup_url` | 涨停池 10jqka 备源 |
| `market.sector_backup_enabled` / `sector_backup_url` / `sector_backup_retries` | 板块排名同花顺备源 |
| `market.member_backup_enabled` / `member_backup_url` / `member_backup_page_url` | 降级日成分股备源（同花顺行业详情页） |
| `market.member_backup_pages` / `member_backup_top_sectors` / `member_backup_retries` | 降级样本翻页数、行业上限、重试 |
| `market.industry_resolve_cache_sec` | industry 空时东财补名/成分反查内存缓存秒数 |
| `market.hedge_enabled` / `hedge_methods` / `hedge_sources` | 并行对冲开关、方法与源对 |
| `market.hedge_grace_sec` / `hedge_max_sec` / `hedge_retries` | 对冲宽限期、总预算、分支重试 |
| `market.use_env_proxy` | 代理 |
| `market.proxy_probe_enabled` / `proxy_probe_timeout_sec` | 启动时代理端口探活，全不可达自动直连 |

## 6. 代码锚点

- `tea/data/market.py` / `fetcher.py` / `cache.py` / `indicators.py`  
- `tea/data/sector_resolve.py`（industry 空：东财补名 + 前列成分反查）  
- `tea/data/probe.py` · `tea/data/health.py`（采集前探测 / 跨进程冷却）  
- `tea/data/providers/*.py` / `base.py`  
- `tea/core/utils.py` · `limit_up_pct` 等  

## 7. 验收标准

- [ ] 单测/自测不联网路径不依赖真实源  
- [ ] 新源：继承接口 + 挂链 + 文档域名表  
- [ ] 北交所涨停判定正确  
- [ ] 可选 `requests` 必须可回退 urllib  
- [ ] 健康时对冲不增加请求数；主源失手后下一次才并行  
- [ ] 代理端口不可达时自动直连；代理级失败不写源/节点冷却
- [ ] clist 首节点被掐时换节点探通；失败只写短冷却（2 分钟）
- [ ] 降级日仅用同花顺首屏成分股做观察，`buyable` 必须为空、不写次日计划

## 8. 已知缺口 / 待迭代

- 东财字段变更/限流需运维级关注  
- 板块 stale 时整维归零的体验问题（与 F01/F04）  
