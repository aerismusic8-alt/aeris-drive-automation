# Webull OpenAPI — test environment verified (2026-12-16)

Webull Securities (Thailand) offers a free OpenAPI with a **test environment**
that needs no application or account approval. The test endpoint is now wired
into `ops/trading/webull_client.py`; production is deliberately not connected.

## What was verified

| Check | Result |
|---|---|
| SDK install | `webull-openapi-python-sdk 3.1.3` |
| Endpoint | `th-api.uat.webullbroker.com` (test) |
| Account list | HTTP 200, one `INDIVIDUAL_CASH` account |
| Balance | HTTP 200, THB/USD balances returned |
| Positions | HTTP 200, five equity positions returned |
| Quote | HTTP 200, `AAPL` snapshot at 327.68 |
| Daily bars | HTTP 200, two completed sessions |

The test account is shared and funded with a test balance, so it is a
connectivity check, not a model of the $150 paper account. It must not be used
to judge strategy P&L.

## Configuration

Credentials come from the environment and are never written to the repo:

```bash
export WEBULL_ENV=test
export WEBULL_APP_KEY='...'
export WEBULL_APP_SECRET='...'
# optional: choose one of several accounts
export WEBULL_ACCOUNT_ID='...'
```

The shared test credentials are published on the official SDK page:
<https://developer.webull.co.th/apis/docs/sdk#test-accounts>. They are public
test credentials; production App Keys are private and must go in the vault.

Endpoints:

| Environment | Host |
|---|---|
| Test | `th-api.uat.webullbroker.com` |
| Production | `api.webull.co.th` |

## Run

```bash
python3 ops/trading/webull_client.py --probe
python3 ops/trading/webull_client.py --quote AAPL
python3 ops/trading/webull_client.py --history AAPL --count 5
```

`--probe` prints the account, balance and positions. The module exposes no
order method: the paper trader remains the only order path.

## Production path

Production needs a real Webull TH account and an approved API application:

1. Sign in at <https://passport.webull.co.th/> (QR login is available).
2. Open <https://www.webull.co.th/open-api-management/application>.
3. Create an application and wait for review (typically 1–2 business days).
4. Store the App Key/Secret in the vault, then run the same commands with
   `WEBULL_ENV=prod`.

Until the application is approved, the test environment is the working
integration target. No real order is placed by this setup.

## Known limits

- `get_quotes` (depth list) returned `401 x-signature is invalid` on the test
  endpoint; `get_snapshot` works and is what the client uses.
- `list_open_orders` returned `404 Route Not Found` on the test endpoint; order
  history is not part of this read-only setup.
- The shared test account is rate-limited (`429`); `webull_client.py` retries
  with backoff.
