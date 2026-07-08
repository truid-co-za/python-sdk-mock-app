"""End-to-end sample for the truID Connect Python SDK.

Flows:
- upload: connect -> upload PDF -> poll status -> list/download products
- direct-banking: connect -> start live banking collection -> resolve
  challenges -> list/download products

Credentials are read from the environment (optionally seeded from a local .env
file).
"""

import argparse
import dataclasses
import getpass
import json
import os
import re
import sys
from pathlib import Path
from typing import Iterable, List, Optional

from dotenv import load_dotenv

from truid_sdk import ClientConfig, Consumer, TruIDClient
from truid_sdk.exceptions import TruIDError
from truid_sdk.models import AccountPreset, Credentials, TruIDService


def resolve_env(primary: str, legacy: str) -> Optional[str]:
    """Read an env var, falling back to a legacy name."""
    return os.environ.get(primary) or os.environ.get(legacy)


def sanitize_file_name(name: str) -> str:
    """Strip characters that are invalid in a file name."""
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name)
    return cleaned or "product.bin"


def split_csv(values: Iterable[str]) -> List[str]:
    """Split repeatable comma-separated CLI values."""
    result: List[str] = []
    for value in values:
        result.extend(part.strip() for part in value.split(",") if part.strip())
    return result


def parse_service(token: str) -> TruIDService:
    """Resolve CLI service names to SDK TruIDService enum members."""
    normalized = token.strip().replace("-", "_").upper()
    token_key = token.strip().lower()
    if normalized in TruIDService.__members__:
        return TruIDService[normalized]

    for service in TruIDService:
        source_key = service.source_type
        window_key = (
            f"{service.source_type}-{service.window}"
            if service.window
            else service.source_type
        )
        if token_key == source_key or token_key == window_key:
            return service

    choices = ", ".join(
        f"{service.source_type}-{service.window}"
        if service.window
        else service.source_type
        for service in TruIDService
    )
    raise ValueError(f"unknown service '{token}'. Available: {choices}")


def select_provider(ctx, requested: Optional[str]) -> Optional[str]:
    """Return the provider value to send to start(), matching id/code/name."""
    if not requested:
        return None

    query = requested.strip().lower()
    if not query:
        return None

    if not ctx.providers:
        print("Warning: connect() returned no providers; passing provider as-is.")
        return requested

    for provider in ctx.providers:
        if provider.id.lower() == query:
            return provider.id
        if provider.code.lower() == query:
            return provider.code
        if provider.name.lower() == query:
            return provider.code or provider.id

    available = ", ".join(
        f"{p.name} ({p.code})" for p in ctx.providers[:10]
    )
    raise ValueError(
        f"provider '{requested}' was not returned by connect(). "
        f"Available providers include: {available}"
    )


def build_consumer(options: argparse.Namespace) -> Consumer:
    """Build the SDK consumer model from CLI options."""
    return Consumer(
        name=options.name,
        id_number=options.id_number,
        id_type=options.id_type,
    )


def prompt_value(label: str, secret: bool, no_prompt: bool) -> Optional[str]:
    """Read a missing direct-banking value from stdin."""
    if no_prompt:
        return None
    if secret:
        return getpass.getpass(f"{label}: ").strip() or None
    return input(f"{label}: ").strip() or None


def build_credentials(options: argparse.Namespace) -> Credentials:
    """Build bank credentials from env/CLI, prompting only when needed."""
    if options.consent_id:
        return Credentials(consent_id=options.consent_id)

    username = options.bank_username or prompt_value(
        "Bank username", secret=False, no_prompt=options.no_prompt
    )
    password = options.bank_password or prompt_value(
        "Bank password", secret=True, no_prompt=options.no_prompt
    )

    if not username or not password:
        raise ValueError(
            "direct banking requires TRUID_BANK_USERNAME/TRUID_BANK_PASSWORD "
            "or --bank-username/--bank-password (or --consent-id)."
        )

    return Credentials(
        username=username,
        password=password,
        pin=options.bank_pin,
    )


def write_products(collection, output_dir: Path) -> int:
    """Download products, ZIP bundle, and summary for a completed collection."""
    products = collection.get_products()
    product_list = products.products or []

    saved = 0
    for product in product_list:
        data = collection.get_data(product.id)
        file_name = sanitize_file_name(f"{product.id}_{product.name}")
        (output_dir / file_name).write_bytes(data.content)
        saved += 1

    zip_bytes = collection.get_all_products()
    (output_dir / "products-all.zip").write_bytes(zip_bytes)

    summary = collection.get_products_summary()
    (output_dir / "products-summary.json").write_text(
        json.dumps(dataclasses.asdict(summary), indent=2, default=str)
    )

    print(f"OK - {saved} product file(s), products-all.zip "
          f"({len(zip_bytes):,} bytes), products-summary.json")
    print()
    print("Product catalogue (GET /delivery-api/.../products):")
    for product in product_list:
        print(f"  - {product.id} - {product.name}")

    customer = (
        summary.statement.customer
        if summary.statement and summary.statement.customer
        else None
    )
    if customer and customer.name:
        print(f"Summary customer: {customer.name}")

    return saved


def wait_for_direct_banking(options: argparse.Namespace, collection):
    """Poll status and resolve interactive direct-banking challenges."""
    challenge_count = 0

    while True:
        status = collection.wait_for(
            timeout=options.wait,
            poll_interval=options.interval,
        )
        latest = status.latest
        code = latest.code if latest else 0
        message = latest.message if latest else "n/a"
        print(f"Status: code={code}, message={message}")

        if not status.requires_challenge:
            return status

        challenge_id = latest.challenge_id if latest else None
        if not challenge_id:
            raise ValueError("status requires a challenge but no challenge_id was returned.")

        challenge_count += 1
        if challenge_count > options.max_challenges:
            raise ValueError(f"stopped after {options.max_challenges} challenges.")

        if options.no_prompt:
            raise ValueError(
                f"collection requires challenge {challenge_id}; rerun without "
                "--no-prompt or resolve it manually."
            )

        print(f"Challenge required: {challenge_id}")
        response = input("Challenge response (blank sends null/passive approval): ").strip()
        resolved = collection.resolve(challenge_id, response or None)
        print(f"Challenge accepted: {resolved.accepted}")


def parse_args(argv: List[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="truid-connect-example",
        description="End-to-end truID Connect Python SDK sample "
        "(upload PDF or direct banking -> wait -> products).",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Environment (required):\n"
            "  TRUID_CLIENT_ID or API_KEY   Your truID API key\n"
            "  TRUID_ENVIRONMENT or ENV     tst | prd (default: tst)\n\n"
            "Direct banking environment (optional):\n"
            "  TRUID_PROVIDER               Provider code/id/name (default: livetestapi)\n"
            "  TRUID_BANK_USERNAME          Live-test bank username\n"
            "  TRUID_BANK_PASSWORD          Live-test bank password\n"
            "  TRUID_BANK_PIN               Live-test bank PIN, when required\n"
            "  TRUID_CONSENT_ID             Existing consent ID, instead of username/password\n\n"
            "A .env file in this directory is loaded automatically "
            "(shell exports take precedence). See .env.example.\n\n"
            "Example:\n"
            "  cp .env.example .env   # set TRUID_CLIENT_ID, then:\n"
            "  python main.py --file statement.pdf\n"
            "  python main.py --flow direct-banking"
        ),
    )
    parser.add_argument("--flow", choices=["upload", "direct-banking"], default="upload",
                        help="Flow to run (default: upload)")
    parser.add_argument("--file", dest="files", action="append", default=[],
                        metavar="PATH", help="PDF bank statement to upload (repeatable)")
    parser.add_argument("--output-dir", default="./output",
                        help="Where to save downloaded products (default: ./output)")
    parser.add_argument("--name", default="Jane Doe", help="Consumer name")
    parser.add_argument("--id-number", default="8501015009088", help="Consumer ID number")
    parser.add_argument("--id-type", default="id", help="ID type for upload (default: id)")
    parser.add_argument("--brand-id", default=None,
                        help="Brand ID (defaults to first brand from connect)")
    parser.add_argument("--no-force", dest="force_extraction", action="store_false",
                        help="Skip forceExtraction on upload")
    parser.add_argument("--wait", dest="wait", type=int, default=300,
                        help="Status poll timeout in seconds (default: 300)")
    parser.add_argument("--interval", dest="interval", type=int, default=2,
                        help="Poll interval in seconds (default: 2)")
    parser.add_argument("--provider", default=os.environ.get("TRUID_PROVIDER", "livetestapi"),
                        help="Direct-banking provider id/code/name (default: livetestapi)")
    parser.add_argument("--service", dest="services", action="append", default=[],
                        help="Direct-banking service, repeatable or comma-separated "
                        "(default: transaction-history-90)")
    parser.add_argument("--bank-username", default=os.environ.get("TRUID_BANK_USERNAME"),
                        help="Direct-banking username (or TRUID_BANK_USERNAME)")
    parser.add_argument("--bank-password", default=os.environ.get("TRUID_BANK_PASSWORD"),
                        help="Direct-banking password (or TRUID_BANK_PASSWORD)")
    parser.add_argument("--bank-pin", default=os.environ.get("TRUID_BANK_PIN"),
                        help="Direct-banking PIN, if required (or TRUID_BANK_PIN)")
    parser.add_argument("--consent-id", default=os.environ.get("TRUID_CONSENT_ID"),
                        help="Reuse an existing consent instead of username/password")
    parser.add_argument("--redirect-url", default=os.environ.get("TRUID_REDIRECT_URL"),
                        help="Optional hosted UI redirect URL")
    parser.add_argument("--manual-account-selection", action="store_true",
                        help="Do not ask the API to auto-select available accounts")
    parser.add_argument("--no-prompt", action="store_true",
                        help="Fail instead of prompting for credentials or challenges")
    parser.add_argument("--max-challenges", type=int, default=5,
                        help="Maximum challenge prompts in direct-banking flow (default: 5)")
    return parser.parse_args(argv)


def run_upload_flow(options: argparse.Namespace, ctx, output_dir: Path) -> int:
    """Run the existing PDF upload flow."""
    if not options.files:
        print("Error: provide at least one PDF via --file <path>.", file=sys.stderr)
        return 1

    for file in options.files:
        if not Path(file).is_file():
            print(f"Error: file not found: {file}", file=sys.stderr)
            return 1

    print("[2/6] Upload   ... ", end="", flush=True)
    collection = ctx.upload(
        consumer=build_consumer(options),
        files=options.files,
        brand_id=options.brand_id,
        force_extraction=options.force_extraction,
    )
    print(f"OK - collectionId={collection.collection_id}")

    print("[3/6] Status   ... ", end="", flush=True)
    status = collection.wait_for(
        timeout=options.wait,
        poll_interval=options.interval,
    )
    code = status.latest.code if status.latest else 0
    message = status.latest.message if status.latest else "n/a"
    print(f"OK - code={code}, message={message}")

    if status.requires_challenge:
        print()
        print("Collection requires a challenge (e.g. bank login). "
              "Use --flow direct-banking for live banking flows.")
        return 3

    if not status.is_terminal:
        print()
        print(f"Timed out before terminal status (last code={code}). "
              f"Try --wait {options.wait * 2}.")
        return 4

    print("[4/6] Products ... ", end="", flush=True)
    products = collection.get_products()
    product_list = products.products or []
    print(f"OK - {len(product_list)} product(s)")

    print("[5/6] Download ... ", end="", flush=True)
    saved = 0
    for product in product_list:
        data = collection.get_data(product.id)
        file_name = sanitize_file_name(f"{product.id}_{product.name}")
        (output_dir / file_name).write_bytes(data.content)
        saved += 1
    print(f"OK - {saved} file(s) -> {output_dir}/")

    print("[6/6] Bundle   ... ", end="", flush=True)
    zip_bytes = collection.get_all_products()
    (output_dir / "products-all.zip").write_bytes(zip_bytes)

    summary = collection.get_products_summary()
    (output_dir / "products-summary.json").write_text(
        json.dumps(dataclasses.asdict(summary), indent=2, default=str)
    )
    print(f"OK - products-all.zip ({len(zip_bytes):,} bytes), "
          "products-summary.json")

    print()
    print("Product catalogue (GET /delivery-api/.../products):")
    for product in product_list:
        print(f"  - {product.id} - {product.name}")

    customer = (
        summary.statement.customer
        if summary.statement and summary.statement.customer
        else None
    )
    if customer and customer.name:
        print(f"Summary customer: {customer.name}")

    return 0


def run_direct_banking_flow(options: argparse.Namespace, ctx, output_dir: Path) -> int:
    """Run direct banking against the live-test provider."""
    try:
        service_tokens = split_csv(options.services) or ["transaction-history-90"]
        services = [parse_service(token) for token in service_tokens]
        provider = select_provider(ctx, options.provider)
        credentials = build_credentials(options)
    except ValueError as ex:
        print(f"Error: {ex}", file=sys.stderr)
        return 1

    account_preset = AccountPreset(
        preselected_provider=provider,
        auto=not options.manual_account_selection,
    )

    print("[2/5] Start    ... ", end="", flush=True)
    collection = ctx.start(
        consumer=build_consumer(options),
        credentials=credentials,
        brand_id=options.brand_id,
        services=services,
        redirect_url=options.redirect_url,
        account_preset=account_preset,
    )
    print(f"OK - collectionId={collection.collection_id}")
    if collection.response.ui_url:
        print(f"Consumer UI : {collection.response.ui_url}")

    print("[3/5] Status/challenges")
    try:
        status = wait_for_direct_banking(options, collection)
    except ValueError as ex:
        print(f"Error: {ex}", file=sys.stderr)
        return 3

    if not status.is_terminal:
        code = status.latest.code if status.latest else 0
        print()
        print(f"Timed out before terminal status (last code={code}). "
              f"Try --wait {options.wait * 2}.")
        return 4

    if status.latest and status.latest.code > 2000:
        print(f"Collection finished with non-success status {status.latest.code}.")
        return 5

    print("[4/5] Products ... ", end="", flush=True)
    products = collection.get_products()
    print(f"OK - {len(products.products or [])} product(s)")

    print("[5/5] Download ... ", end="", flush=True)
    write_products(collection, output_dir)
    return 0


def main(argv: List[str]) -> int:
    load_dotenv()  # loads ./.env if present; does not override existing env vars
    options = parse_args(argv)

    api_key = resolve_env("TRUID_CLIENT_ID", "API_KEY")
    if not api_key:
        print("Error: set TRUID_CLIENT_ID or API_KEY in your environment "
              "(see .env.example).", file=sys.stderr)
        return 1

    environment = resolve_env("TRUID_ENVIRONMENT", "ENV") or "tst"
    output_dir = Path(options.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    print("truID Connect Python SDK - example application")
    print("-" * 52)
    print(f"Environment : {environment}")
    print(f"Flow        : {options.flow}")
    print(f"Consumer    : {options.name} ({options.id_number})")
    if options.flow == "upload":
        print(f"PDF file(s) : {', '.join(Path(f).name for f in options.files) or 'n/a'}")
    else:
        print(f"Provider    : {options.provider}")
        print(f"Service(s)  : {', '.join(split_csv(options.services) or ['transaction-history-90'])}")
    print(f"Output dir  : {output_dir.resolve()}")
    print()

    config = ClientConfig(
        client_id=api_key,
        environment=environment,
        version="4.0",
    )

    try:
        with TruIDClient(config) as client:
            print("[1/6] Connect  ... ", end="", flush=True)
            ctx = client.connect()
            brand = ctx.brands[0] if ctx.brands else None
            company_name = ctx.company.name if ctx.company else "n/a"
            print(f"OK - {company_name}, brand={brand.name if brand else 'n/a'}")

            if options.flow == "upload":
                result = run_upload_flow(options, ctx, output_dir)
            else:
                result = run_direct_banking_flow(options, ctx, output_dir)
            if result != 0:
                return result

            print()
            print("Done. Matches Postman delivery-api product endpoints:")
            print("  GET .../products          -> get_products()")
            print("  GET .../products/{id}     -> get_data(product_id)")
            print("  GET .../products/all      -> get_all_products()")
            print("  GET .../products/summary  -> get_products_summary()")
            return 0

    except TruIDError as ex:
        print(file=sys.stderr)
        print(f"SDK error [{ex.code}]: {ex.message}", file=sys.stderr)
        return 2
    except Exception as ex:  # noqa: BLE001
        print(file=sys.stderr)
        print(f"Unexpected error: {ex}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
