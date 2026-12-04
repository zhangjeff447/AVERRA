# Anchor v2.0.1

Anchor is a portfolio agent with two separately accounted sleeves. The core sleeve buys ETFs on a regular schedule. The quantitative sleeve trades a rules-based equity momentum strategy. The Robinhood integration uses verified unleveraged buying power and tracks each sleeve's funding independently.

## Configure your allocation

Choose a monthly core ETF funding limit for each market regime. New deposits fund the core sleeve up to that month's limit, and any excess funds the quantitative sleeve. The regime is set using the information available at the first deposit of the month.

Set the following environment variables for the Anchor service in your own deployment. On macOS, add them under `EnvironmentVariables` in the service's LaunchAgent. Each takes a nonnegative USD amount, with up to two decimal places. There are no preset dollar amounts in the public deployment.

| Regime | Environment variable |
|---|---|
| Defensive | `ANCHOR_CORE_LIMIT_DEFENSIVE` |
| Recovery | `ANCHOR_CORE_LIMIT_RECOVERY` |
| Risk-on | `ANCHOR_CORE_LIMIT_RISK_ON` |
| Strong bull | `ANCHOR_CORE_LIMIT_STRONG_BULL` |

For example, if you want **85% of your planned monthly contribution** to go to core ETFs in a strong bull market, set the strong-bull limit to 85% of your own planned amount. The setting is a dollar limit, so the realized split can differ if your deposits vary. Choose these limits before funding a new deployment. Keep your limits consistent when replaying an existing ledger.

## Strategy

### Core ETFs

- Buy QQQ, VOO, and SMH using R41 continuous allocation. Relative strength, trend and semiconductor volatility from the previous completed session adjust each new purchase. In a strong bull regime with neutral adjustment signals, the starting split within the ETF sleeve is approximately 10% QQQ, 4.5% VOO, and 85.5% SMH. Holding floors can change the final plan outside the defensive regime.
- Invest the weekly core budget in two installments tied to the first and last sessions of the week. Each order window opens five minutes before the preceding exchange session's close, including 12:55 p.m. ET on a 1:00 p.m. early close.
- Buy only within the core sleeve. Reinvest eligible dividends and apply the existing rules for transfers of unused quantitative cash. If the R41 input data is incomplete, core orders wait for verified completed-session data.

### Quantitative equities

- Freeze an annual universe of 100 liquid stocks based on trailing 20-session dollar volume. Rank eligible stocks monthly by momentum and select up to five. The base weight is capped at 20% per stock, with exposure scaled against a 25% annualized volatility target using 64 sessions of covariance data.
- Require the close to be above the 50-day average, the 50-day average to be above the 200-day average, and the momentum score to be positive. VIX of at least 30 or VXN of at least 35 at the prior close blocks new purchases. A downside opening gap of at least 7% blocks entry. A downside gap of 3% to less than 7% requires confirmation.
- Exit below the 200-day average and prevent re-entry in the same month. The quantitative sleeve's 10% drawdown rule pauses the strategy and calls for liquidation. Recovery is staged at 50%, 75%, and 100% after the cooldown and recovery conditions are met.
- Quantitative order execution is limited to 10:00 a.m. ET through the regular session close. Eligible same-day sale proceeds can be reused under the selective T+0 rules.

## Historical backtest example

The example uses **$400 per month**, with **$300 for core ETFs in defensive or recovery regimes and $350 in risk-on or strong bull regimes**. The remaining $100 or $50 funds the quantitative sleeve. These are example inputs.

**Period:** January 2, 2018 to October 30, 2026. Each benchmark invests 100% in its named ETF on the same cash-flow dates and for the same dollar amounts as the Anchor row in its comparison. The simulations use dividend-adjusted daily closes as execution proxies and a 0.50% modeled purchase cost. Maximum drawdown is measured on a daily return series adjusted for contributions. The combined example uses a fixed quantitative simulation and excludes cross-sleeve sweeps and taxes.

| Comparison | Strategy | Total contributed | Final value (FV) | Maximum drawdown |
|---|---|---:|---:|---:|
| ETF sleeve only | Anchor R41 | $34,650 | $134,831.68 | 40.39% |
| ETF sleeve only | QQQ DCA | $34,650 | $82,279.57 | 35.16% |
| ETF sleeve only | SPY DCA | $34,650 | $69,708.45 | 33.73% |
| Full portfolio | Anchor R41 + quantitative sleeve | $42,400 | $159,529.17 | 34.68% |
| Full portfolio | QQQ DCA | $42,400 | $101,224.06 | 35.17% |
| Full portfolio | SPY DCA | $42,400 | $85,635.53 | 33.73% |

The R41 allocation was selected after comparing many candidates on historical data, which creates a risk of overfitting. Returns and drawdowns may vary materially across periods and with actual execution prices, costs, cash flows, and market conditions. These results are simulated and should not be read as a forecast of live performance.

## Research reports and options

The end-of-session reporter runs a bounded evidence review for QQQ, VOO, and SMH. Agent A reviews technicals, Agent B reviews valuation and fundamentals, Agent C reviews qualified prediction-market data, and Agent D reviews KiT volatility and drawdown signals. A judge cites evidence and marks unsupported conclusions as inconclusive. The report runs separately from order execution.

**Options research is ongoing**, including 0DTE signals, historical bid/ask data, execution costs, and small-account constraints. The live strategy covers equity and ETF orders.

## Project layout and operation

| Path | Purpose |
|---|---|
| `live/` | Anchor execution, data inputs, cash accounting, and risk checks |
| `runtime/` | Shared broker adapter, market-regime logic, and supporting runtime |
| `cash-check/` | Read-only reconciliation of purchasing power and internal cash ledgers |
| `tests/` | Offline tests |
| `pending-updates/` | Archived candidates and installation references |
| `reporter/` | Report-only research workflow |
| [Research archive](../research/) | Historical experiments and research notes |

Before sending orders, Anchor verifies release integrity, account identity, input freshness, broker data completeness, and unresolved orders or approvals. Core and quantitative cash are accounted for separately, and the order path retains a $0.25 buffer. The closing risk checkpoint requests completed bars through the exchange's actual close. Live credentials and account state stay local.

R41 and the closing-data fix passed 283 offline tests in the live release. The public package also includes six tests for user-selected core funding limits.
