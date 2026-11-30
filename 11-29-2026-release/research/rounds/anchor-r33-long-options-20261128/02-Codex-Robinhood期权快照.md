# R33：请用 Robinhood MCP 存一份期权全链快照（只读）

目的：用真实报价校准 R33 模型里最关键、模型自己判断不了的参数——虚值看涨/看跌的隐含波动相对平值高多少（偏斜），以及不同到期日的买卖价差；顺便核实 $185 今天真实能买到哪些合约。

## 要读的内容（只读，不下单，不改实盘）
标的：QQQ（必需），SPY、SMH、IWM、TQQQ、SOXL（能读就读）。

每个标的选这些到期日（取最接近的实际到期日）：今天起 ≈ 1、7、14、30、45、60、90、180 个日历日。

每个到期日：行权价在标的价格 0.80–1.20 倍之间的**全部**看涨和看跌。

每个合约存：
symbol/option_id、type、strike、expiration、bid、ask、bid_size、ask_size、mark、last_trade_price、volume、open_interest、implied_volatility、delta、gamma、theta、vega、报价时间(updated_at)。
另存：标的最新价及其时间、读取时间（美东）。

## 输出
`<EXTERNAL_DRIVE>/Averra Archives/Quant Research/anchor-r33-long-options-20261128/robinhood-snapshots/<YYYY-MM-DD>-<HHMM>/<标的>.json`
JSON 结构：`{"underlying":"QQQ","underlying_price":..,"underlying_time":"..","read_at":"..","contracts":[{...},...]}`

## 时间
- 现在就存一份（周末，报价停在 11/27 半日市，可以先用来校准偏斜形状）。
- 下周一到周五，每天美东 15:45–15:50 各存一份 QQQ（其余标的可只周一存一次）。一共 5 份就够，不需要建调度，手动或一次性脚本即可。
- 读不到的字段写 null，不要估算补值；被权限拒绝请记录错误码。

另：`work/anchor-r33-option-bars-20261128/collect_bars.py`（Alpaca 2024-02 起期权日线）也请运行，二者用途不同：快照校准"现在的价格形状"，日线用于"历史重放"。
