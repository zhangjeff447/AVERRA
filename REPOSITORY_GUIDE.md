# Averra Agents

网站 Agent Mode 对应的脱敏源码，ETF与Stock版本独立归档，不混用策略。

- 趋势进攻版：`achievedrelease/etf-trend-agent/`，发布2026.10.24-RF-50200-audit1，正式策略2026.10.23-RF-50200-RESTORED。网站第247版。源码与网站公开源码包逐文件一致；版本与压缩包SHA256见WEBSITE_RELEASE.json。
- 稳健配置版：`achievedrelease/etf-steady-agent/`，SMH70/QQQ20/SGOV10，etf_cycle_v3_sgov及2026-10-15 operations发布。2026-10-24核对未发现后续策略更新，网站已有最新版本；Mac/Windows原下载包哈希见该目录WEBSITE_RELEASE.json。平台差异文件见该目录README。

- Stock Agent：`achievedrelease/stock-agent/`，MONITOR_ONLY。网站桌面payload标识stock_validation_20261016，内部operations版本标识保留原文。2026-10-24核对162个本机源码/模板的脱敏结果与网站一致，无待发布代码更新；Mac/Windows共有165个相同payload文件，另附平台桥接器。原包哈希见该目录WEBSITE_RELEASE.json。

各目录SHA256SUMS.json保留逐文件校验。不含本机凭证、私人账户数据库、日志或验收许可。克隆不启动服务。独立离线指标工具不参与交易，TradingView实际数值一致性尚未验证。

网站桌面App均为只读。趋势版完整源码启用实盘需用户本机另行授权及最新验收；稳健公开入口始终只读。当前收录两个ETF版本与Stock，不是网站全部模式归档；Monitor/Finance未纳入本次归档，运行中的服务均未因此更改或启用。



## 2026-11-29 更新

- **Anchor**：`11-29-2026-release/anchor/`。核心 ETF 定投 + 量化月度动量组合 Agent，取代趋势进攻版。`live/` 为当前实盘代码，`runtime/` 为其依赖的底层运行库（含最新 strategy_b），`pending-updates/` 为按顺序待上线的 6 个更新（各含说明、候选代码、测试、verify/install），`tests/` 为离线测试。
- **Averra Scout**：`11-29-2026-release/scout/`。原 Stock Agent 更名，截至 2026-11-29 的最新代码；只改对外名称和文档，内部模块名不变。`achievedrelease/stock-agent/` 保留为 2026-10-24 历史版本。
- **研究**：`11-29-2026-release/research/`。独立研究台账（新增"试验次数"列，用于 Deflated Sharpe 校正）、量化错题本、R01–R36 各轮预注册/结论/研究代码，以及任何实盘改动必须通过的检验流程。
- 版本核对（2026-11-29）：`achievedrelease/etf-steady-agent/` 与本机一致；`achievedrelease/etf-trend-agent/`（之后本机改动 35 个代码文件）与 `achievedrelease/stock-agent/`（23 个）已过时，最新版本分别在 `anchor/runtime/` 与 `11-29-2026-release/scout/`。
- 同样不含凭证、账户标识、个人信息、运行数据库、日志、本机服务配置或含真实持仓的券商快照；账户尾号统一为 `••••`，本机路径以占位符表示。

## Anchor v2.0.1 · 2026-12-03

当前 Anchor 版本为 **v2.0.1**，源码与版本清单位于 11-29-2026-release/anchor/。包含已上线的交易执行、收盘对账修复及三次只读资金扫描。当前安装实现以 live/ 为准，pending-updates/ 保留历史候选和安装参考。Scout 仍沿用原版本。
