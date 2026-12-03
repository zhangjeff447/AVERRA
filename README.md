# Averra

Averra collects the source code and documentation for ETF strategy research, historical backtests, the Anchor portfolio agent and a US stock information agent.

| Project | Summary | Status |
| --- | --- | --- |
| [Anchor v2.0.1](11-29-2026-release/anchor/) | Core ETF dollar-cost averaging (VOO / SMH / QQQ) plus a monthly top-5 momentum sleeve on a Robinhood limited margin account using own funds. Includes verified live code, offline tests and the frozen rules. | **v2.0.1** (2026-12-03) |
| [Averra Scout](11-29-2026-release/scout/) | US stock information, charts and probability analysis (formerly "Stock Agent"). Monitor only. | **Current** (2026-11-29) |
| [Research](11-29-2026-release/research/) | Independent research register (with trial counts for overfitting control), the quant mistakes book, and every research round R01–R36 with pre-registrations and conclusions. | **Current** (2026-11-29) |
| [Strategy B v2.1](achievedrelease/etf-strategy-b/) | Buy-only VOO / SMH core strategy with offline backtest. The latest version of its library lives in `anchor/runtime/strategy_b/`. | Historical |
| [ETF Trend Agent](achievedrelease/etf-trend-agent/) | ETF trend strategy and execution reference (2026-10-24). Superseded by Anchor; its runtime is in `anchor/runtime/`. | Historical |
| [ETF Steady Agent](achievedrelease/etf-steady-agent/) | A more conservative ETF strategy variant. | Unchanged since 2026-10-15 |
| [Stock Agent](achievedrelease/stock-agent/) | US stock screening and monitoring (2026-10-24). Superseded by Averra Scout. | Historical |

Each folder documents its rules, version status and how to run it. See the [repository guide](REPOSITORY_GUIDE.md).

No credentials, account data, personal information or live state are included. Nothing in this repository is investment advice. Backtests are simulations and do not guarantee future results.
