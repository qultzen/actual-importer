import csv
import logging
import os
import shutil
import time
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

from actual import Actual
from actual.queries import reconcile_transaction

# Configure standard logging for Docker stdout
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger(__name__)

# Connection configuration
SERVER_URL = os.environ["ACTUAL_SERVER_URL"]
PASSWORD = os.environ["ACTUAL_PASSWORD"]
BUDGET_NAME = os.environ["ACTUAL_BUDGET_NAME"]
ACCOUNT_NAME = os.environ["ACTUAL_ACCOUNT_NAME"]
ENCRYPTION_PASSWORD = os.getenv("ACTUAL_ENCRYPTION_PASSWORD") or None

# CSV formatting & column mapping (set via Docker Compose)
CSV_DELIMITER = os.getenv("CSV_DELIMITER", ";")
DATE_FORMAT = os.getenv("CSV_DATE_FORMAT", "%d.%m.%Y")
COL_DATE = os.getenv("COL_DATE", "Date")
COL_PAYEE = os.getenv("COL_PAYEE", "Payee")
COL_NOTES = os.getenv("COL_NOTES", "Notes")
COL_INFLOW = os.getenv("COL_INFLOW", "Inflow")
COL_OUTFLOW = os.getenv("COL_OUTFLOW", "Outflow")
COL_ID = os.getenv("COL_ID", "TransactionID")

# Polling configuration
WATCH_DIR = Path("/imports")
ARCHIVE_DIR = WATCH_DIR / "archive"
ERROR_DIR = WATCH_DIR / "errors"
POLL_INTERVAL = int(os.getenv("POLL_INTERVAL", "30"))


def parse_decimal(raw_value: str | None) -> Decimal:
    """Clean and convert string numbers (supports Norwegian/EU and US formats)."""
    if not raw_value or not raw_value.strip():
        return Decimal("0")

    cleaned = raw_value.strip().replace(" ", "").replace("\xa0", "")
    # Handle European format like "1.250,50" -> "1250.50"
    if "," in cleaned and "." in cleaned:
        cleaned = cleaned.replace(".", "").replace(",", ".")
    elif "," in cleaned:
        cleaned = cleaned.replace(",", ".")

    return Decimal(cleaned)


def calculate_net_amount(row: dict[str, str]) -> Decimal:
    """Compute signed transaction amount from separate inflow and outflow columns."""
    inflow = abs(parse_decimal(row.get(COL_INFLOW)))
    outflow = abs(parse_decimal(row.get(COL_OUTFLOW)))
    return inflow - outflow


def process_csv(file_path: Path) -> None:
    """Read a CSV file and reconcile its transactions with Actual Budget."""
    logger.info("Starting import for: %s", file_path.name)

    with Actual(
        base_url=SERVER_URL,
        password=PASSWORD,
        file=BUDGET_NAME,
        encryption_password=ENCRYPTION_PASSWORD,
        cert=False,
    ) as actual:
        with file_path.open(mode="r", encoding="utf-8-sig") as csv_file:
            reader = csv.DictReader(csv_file, delimiter=CSV_DELIMITER)

            for row_num, row in enumerate(reader, start=2):
                # Skip empty trailing rows
                if not row.get(COL_DATE, "").strip():
                    continue

                try:
                    tx_date = datetime.strptime(
                        row[COL_DATE].strip(), DATE_FORMAT
                    ).date()
                    amount = calculate_net_amount(row)
                    payee = row.get(COL_PAYEE, "").strip()
                    notes = row.get(COL_NOTES, "").strip()
                    imported_id = row.get(COL_ID, "").strip() or None

                    reconcile_transaction(
                        actual.session,
                        date=tx_date,
                        account=ACCOUNT_NAME,
                        payee=payee,
                        notes=notes,
                        amount=amount,
                        imported_id=imported_id,
                        cleared=True,
                    )
                except (KeyError, ValueError, InvalidOperation) as err:
                    raise ValueError(f"Failed parsing row {row_num}: {err}") from err

        actual.commit()

    ARCHIVE_DIR.mkdir(exist_ok=True)
    shutil.move(str(file_path), str(ARCHIVE_DIR / file_path.name))
    logger.info("Successfully imported and archived: %s", file_path.name)


def is_file_ready(file_path: Path, settle_seconds: int = 2) -> bool:
    """Ensure the file is no longer actively being written over SMB/NFS."""
    return (time.time() - file_path.stat().st_mtime) >= settle_seconds


def watch_folder() -> None:
    """Continuously poll the watch directory for new CSV files."""
    WATCH_DIR.mkdir(parents=True, exist_ok=True)
    logger.info("Polling %s every %d seconds...", WATCH_DIR, POLL_INTERVAL)

    while True:
        for file_path in sorted(WATCH_DIR.glob("*.csv")):
            if not is_file_ready(file_path):
                continue

            try:
                process_csv(file_path)
            except Exception as err:
                logger.error("Error processing %s: %s", file_path.name, err)
                ERROR_DIR.mkdir(exist_ok=True)
                if file_path.exists():
                    shutil.move(str(file_path), str(ERROR_DIR / file_path.name))

        time.sleep(POLL_INTERVAL)


if __name__ == "__main__":
    watch_folder()
