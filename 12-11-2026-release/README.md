# December 11, 2026 Release

## Changes since November 29, 2026

- Updated the recurring ETF purchase schedule and allocation logic. Added checks for market holidays and early closes.
- Improved buying-power monitoring, allocation between the core and quantitative sleeves, and reconciliation of manual and automated fills.
- Updated order validation and recovery, volatility safeguards, and end-of-session reconciliation.
- Expanded research reports with morning review, market risk probabilities, and late-session volatility alerts. Added fallback sources for market data.
- Updated Telegram delivery for research reports, fills, and funding changes.
- Added a read-only local dashboard for strategy status, market context, funding flows, and execution history.

## Set your own monthly core budget

Set these environment variables for both the Anchor runtime and the local dashboard. Values are dollar amounts with up to two decimal places. Each market regime can use a different value, or all four can use the same value.

- `ANCHOR_CORE_MONTHLY_DEFENSIVE`
- `ANCHOR_CORE_MONTHLY_RECOVERY`
- `ANCHOR_CORE_MONTHLY_RISK_ON`
- `ANCHOR_CORE_MONTHLY_STRONG_BULL`

There is no default monthly allocation. Set all four values before processing deposits. If a required value is missing, deposit allocation stops and the dashboard leaves the split unassigned. A value of zero explicitly sets the core priority threshold to zero. The deposit split that applies above the threshold is unchanged.
