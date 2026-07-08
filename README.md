# truID Connect Python — Example Application

End-to-end sample that exercises the truID Connect Python SDK against a live
environment.

## Flows

### Upload PDF

1. **Connect** — fetch company, brands, and providers
2. **Upload** — `POST /extracter-api/uploads` with a PDF bank statement
3. **Wait** — poll `GET /consultant-api/.../statuses/0` until terminal
4. **Products** — list, download each product, ZIP bundle, and typed summary

### Direct Banking

1. **Connect** — fetch company, brands, services, and providers
2. **Start** — create a live banking collection with `livetestapi`
3. **Challenges** — poll status and resolve OTP/CAPTCHA/app-approval challenges
4. **Products** — list, download each product, ZIP bundle, and typed summary

This maps to the Postman **delivery-api** product endpoints:

| Postman | SDK method |
|---------|------------|
| `GET .../products` | `get_products()` |
| `GET .../products/{productId}` | `get_data(product_id)` |
| `GET .../products/all` | `get_all_products()` |
| `GET .../products/summary` | `get_products_summary()` |

Product types in Postman (`$product-address`, `$product-bank-statement`, etc.)
are **dynamic product IDs** returned by the list call — not separate API routes.

## How the SDK is referenced

This example consumes the SDK as a normal package — you do **not** need the SDK
source. `truid-sdk` is installed from PyPI (or truID's package index), pinned in
[`requirements.txt`](./requirements.txt). The public classes (`TruIDClient`,
`ConnectContext`, `CollectionContext`, models, exceptions) all come from that
package.

## Prerequisites

- Python 3.8+
- truID API key with access to the test (`tst`) environment
- A PDF bank statement file for the upload flow
- Live-test banking credentials for the direct-banking flow

## Setup

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
```

## Configuration

Copy `.env.example` to `.env` and set your API key, or export variables:

```bash
export TRUID_CLIENT_ID=your_api_key_here
export TRUID_ENVIRONMENT=tst
```

For direct banking, also set the live-test provider and credentials:

```bash
export TRUID_PROVIDER=livetestapi
export TRUID_BANK_USERNAME=your_livetestapi_username
export TRUID_BANK_PASSWORD=your_livetestapi_password
# export TRUID_BANK_PIN=optional_pin_if_required
```

No credentials are stored in source code.

## Run

Upload PDF:

```bash
python main.py --file /path/to/statement.pdf
```

Direct banking with `livetestapi`:

```bash
python main.py --flow direct-banking
```

The direct-banking flow prompts for missing bank credentials and challenge
responses. Use `--no-prompt` for CI/non-interactive runs, in which case all
required values must come from environment variables or CLI flags.

Outputs are written to `./output/` by default:

- One file per product (`get_data`)
- `products-all.zip` (`get_all_products`)
- `products-summary.json` (`get_products_summary`)

### Options

```
--flow upload|direct-banking
--file PATH          PDF to upload (required, repeatable)
--output-dir DIR     Output directory (default: ./output)
--name NAME          Consumer name
--id-number ID       Consumer ID number
--id-type TYPE       ID type for upload (default: id)
--brand-id ID        Brand ID (defaults to first brand from connect)
--no-force           Skip forceExtraction on upload
--wait SECONDS       Status timeout (default: 300)
--interval SECONDS   Poll interval (default: 2)
--provider VALUE     Direct-banking provider id/code/name (default: livetestapi)
--service VALUE      Direct-banking service, repeatable or comma-separated
--bank-username USER Direct-banking username
--bank-password PASS Direct-banking password
--bank-pin PIN       Direct-banking PIN, if required
--consent-id ID      Reuse an existing consent instead of username/password
--redirect-url URL   Optional hosted UI redirect URL
--manual-account-selection
--no-prompt          Fail instead of prompting for credentials/challenges
-h, --help           Show help
```
