# 实施规格｜核心新入金加入 QQQ（R12 结论，2026-11-25 用户确认采用）

交给实盘维护方（Codex）实施。研究依据：Quant Research/anchor-r12-core-stress-20261125/研究报告.md、candidate-judgement.json。

## 1. 规则（与 R12 测试的候选完全一致，不得改动参数）

每次核心有新资金可用时，设本次预算为 B（沿用现有预算计算，包括现金缓冲 $0.25、最低单笔 $1、周一／周五与 10:05／12:30／15:30 时段）：

1. QQQ 部分 = B × 0.50，向下取到分。
2. 余下 B − QQQ 部分，原样交给现有的 core_envelope，按市场状态权重切分 VOO/SMH，并做底仓补足（VOO 15%、SMH 70%，补到 20/80；防御状态不补 SMH）。
3. 底仓比例只按 VOO 与 SMH 两者的持仓市值计算，QQQ 持仓不计入。
4. 0.50 是常数，不随市场状态变化。
5. 与现有核心一样只买不卖，已有持仓不动，不做一次性调仓。

按状态，每 $100 的分配（底仓补足触发前）：

| 状态 | VOO | SMH | QQQ |
|---|---:|---:|---:|
| DEFENSIVE | $40 | $10 | $50 |
| RECOVERY | $25 | $25 | $50 |
| RISK_ON | $15 | $35 | $50 |
| STRONG_BULL | $5 | $45 | $50 |

## 2. 需要改动和核对的地方（根据 ETF-v2.1.1 候选与锚点实盘代码检索）

- strategy_b/policy.json：新增 `"qqq_share_of_new_core_cash": "0.50"`；policy.py 的校验需允许并检查该字段在 [0, 1] 之间。
- strategy_b/planner.py：在 core_envelope 外包一层，先切出 QQQ 部分，再调用原函数处理余额。原函数保持不变，便于复现。
- etf/cycle.py：
  - authorize_order 目前只允许 VOO/SMH 买入，需要加入 QQQ（仍然只允许 BUY）；
  - 核对第 8、87 行和 reference_planner.py 第 26、60 行对 QQQ 的"旧核心腿"处理（:VOO: 与 :QQQ: 去重、legacy 计算），新买入的 QQQ 不能被当作旧持仓，也不能触发去重；
  - account_symbols / trade_symbols 需包含 QQQ 的报价与持仓。
- etf/buy_limits.py 第 42 行：当日核心用量目前只统计 VOO 与 SMH，需要加入 QQQ。
- 锚点 paper_forward.py：CORE = {VOO, SMH} 控制账本归属和卖出禁令，需要加入 QQQ。同时确认 QQQ 不在量化冻结名单（frozen-2026-roster.json）中，避免两个账本争抢同一标的。
- reconciliation.py、service_reports.py、telegram_reports.py：持仓、分红和新增资金分配的显示要加入 QQQ。

## 3. 上线前验证（错题 Q40）

1. 复现：`qqq_share_of_new_core_cash = 0` 时，回放结果须与现行版本逐笔一致（成交、净值、事件）。
2. 单元测试：四种状态 × 底仓是否触发 × 预算边界（$1 以下不下单、取整到分）。QQQ 部分与 VOO/SMH 部分之和不得超过预算。
3. 与研究函数对照：同样的持仓、价格、状态和预算下，分配结果与 R12 的 `envelope(B/2, ...)` 加上 QQQ `B/2` 一致，允许差 1 美分以内。
4. 订单沙盒：QQQ 买单走现有的名义金额市价单格式；QQQ 卖单必须被拒绝。
5. 上线后第一周：每个下单时段核对 Robinhood 实际成交与计划分配，并用 R02 脚本统计 QQQ 成交成本。

## 4. 三件特别提醒（已写进 qqq_core_split.py 开头注释）

1. 旧代码里有"QQQ 旧核心腿"逻辑，新买的 QQQ 不能被当成旧仓位：etf/cycle.py 第 7–8 行（core_symbol）、第 87 行（:VOO: 与 :QQQ: 去重）；etf/reference_planner.py 第 60 行（legacy 市值）；旧 v1 工具 tools/v1_state_store.py、v1_cash.py、v1_observed_snapshot.py、robinhood_runtime.py 按 SMH/QQQ 时代处理 QQQ。
2. QQQ 要加进"核心可买、记账、显示"的名单（authorize_order、account_symbols、buy_limits、paper_forward 的 CORE、reconciliation、报告），但不要加进 strategy_b/policy.py 的 CORE = ('VOO','SMH')，否则底仓补足会把 QQQ 算进分母。
3. 上线前必须按顺序验证：份额为 0 时逐笔复现；test_qqq_core_split.py 全部通过；订单沙盒（QQQ 只买不卖）；上线首周核对成交。

## 5. 文件说明

- qqq_core_split.py：参考实现。split_new_core_cash 在原 core_envelope 外包一层；authorize_core_order 只允许核心买入 VOO/SMH/QQQ。
- test_qqq_core_split.py：10 项测试，在实盘仓库 agent 目录下运行（需能 import strategy_b）。研究方已在 ETF-v2.1.1 候选备份上跑过，全部通过；与 R12 研究函数在 2000 组随机情形下最大差 $0.0092。
- find_qqq_touchpoints.sh：列出实盘仓库中所有涉及 QQQ 和核心名单的代码行。参考-检索结果-候选备份.txt 是在 11-23 候选备份上的输出，实盘仓库以实际运行结果为准。

## 6. 不做的事

- 不因"QQQ 现在价格低"做一次性加仓或调仓。
- 不改量化、不改 TQQQ 相关逻辑、不改下单时段。
