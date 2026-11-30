# 筛选追踪与大涨/止盈复盘

本工具用本地 Python 查看已保存的筛选记录和 Daily K线，不调用模型、不抓行情、不发送 Telegram、不读取或修改券商持仓。复盘不自动改变现有权重、门槛或 FROZEN_V1 Exit 规则。

## 使用

`python3 stock_forensics.py --tickers LITE,MU --asof 2026-10-28`

如需指定某次大涨的观察起点，可单独运行 `--tickers TICKER --event-start YYYY-MM-DD`。默认从过去6个日历月选择已成熟、20交易日收盘涨幅至少20%的最大样本；参数只用于研究样本标签，位于 `forensics_config.json`，不是新增交易策略。

输出 `data/forensics/日期/stock-forensics.html`、完整JSON和逐股涨前CSV。需要使用者自己的现有市场和研究数据库；公开源码不包含个人数据。

## 为什么被筛

- Phase 1：未来每日扫描保存逐股 Universe、200日历史、价格/流动性、指标失败或通过的原因，以及当时分类/阈值/数值。表为 `universe_screen_runs` / `universe_screen_events`，`quant.json`保存关联ID。
- Phase 2：读取真实 `quant_scores` / `quant_failures`、Top100门槛差值、原始指标和配置中的组件贡献；排名靠后不被改写成“MACD金叉不足”等猜测。
- Phase 3：读取真实Candidate Rank、Top30分差、基本面分、覆盖、缺失字段、质量标记与解释。
- Phase 4：读取AI Priority Rank和已保存的最终研究资格/原因，区分Limited、Deep Required、Failed与可用结果。
- Phase 5：读取实际Entry状态、评分与解释。BUY候选不等于用户已买入，也不等于Telegram已发送。

旧Phase 1只有汇总计数，报告标记 `HISTORICAL_PHASE1_NOT_LOGGED`；不会依据今天的证券目录回填当时原因。没找到记录不能断言“从未选中”。mock/historical重跑不冒充真实live历史。起点之前和之后的入选日期分开展示，涨完才入选不被算成提前发现。

即使旧记录标记为live，也按真实 `scanned_at` / `decided_at` 判断何时可知：后来补算旧日期的结果，不会算作提前发现，也不能出现在早于记录时间的复盘中。

## 大涨前两个月

“两个月”指两个日历月，另取至少252根更早K线用于指标预热。逐日重算MACD/斜率、KDJ、RSI、EMA/SMA、ADX、ATR、Bollinger、RVOL、20日突破和相对SPY/QQQ等原始特征。每一天只传入该日及以前的数据。历史不足、异常价格、交易日错位、未确认复权的拆股均明确不可用。当前历史库可能经历修订，所以重算标记 `RECONSTRUCTED_CURRENT_DATA`，与当年真实保存特征不同。

大涨标签需要事后收益，只用于挑选复盘样本；不能输入当天信号。特征首次出现、出现次数、距观察起点天数和起点是否仍成立都会保存，避免把提前数周反复出现的普通信号说成精准预判。

## 止盈/退出重放

以观察起点后的下一交易日开盘作为**假设**参考买价，逐日调用当前冻结Exit Engine，不创建真实或虚拟持仓记录。只重放价格/量价/相对强弱保护，不注入后来获知的Thesis、新闻或财报。保留HOLD、HOLD_TIGHT、TRIM、REDUCE、EXIT、DATA_INSUFFICIENT与价格区间。

收盘信号不能按同一收盘价卖出：报告另列下一交易日开盘参考，缺失/未来开盘保持待定；不含滑点、费用、数量或分批成交。首次退出信号之后的5/10/20交易日表现、MFE和MAE也单独保存，既看卖后下跌，也看卖后继续上涨造成的过早退出风险。未来数据只用于结果评价，不能回流到当天决策。

默认挑上涨样本有选择/幸存者偏差；单次复盘不能证明预测贡献，也不能据此优化规则。需要另选未大涨对照、更多独立日期、冻结假设和样本外验证。
