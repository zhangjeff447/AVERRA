# Anchor — December 11, 2026 Release

This release contains the Anchor runtime, the Telegram reporting integration, and Anchor Neural Core, a local read-only dashboard.

## Changes

- The late-session stock-minute collector now prefers moomoo OpenD. Alpaca SIP remains the fallback and supplies historical minutes.
- The options collector tries moomoo OpenD for contract data. Moomoo Web API continues to provide options analytics, and previously captured Robinhood quotes can fill gaps in contract coverage.
- The Telegram reporting and notification code is included. Configure your own bot and destination locally.
- The Anchor Neural Core dashboard includes the local observer and its read-only data adapter.

## Local setup

Use your own market-data and broker configuration. Keep credentials, account identifiers, ledgers, positions, notification destinations, and live state outside the release tree. The dashboard requires local inputs for account and market views.

This is a source snapshot. Live deployment files and private local configuration are excluded. The implementation retains existing runtime language strings. Community capture is excluded from this release.
