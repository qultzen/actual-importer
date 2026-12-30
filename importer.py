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

# Configuration loaded from environment variables
SERVER_URL = os.environ["ACTUAL_SERVER_URL"]
PASSWORD = os.environ["ACTUAL_PASSWORD"]
BUDGET_NAME = os.environ["ACTUAL_BUDGET_NAME"]
ACCOUNT_NAME = os.environ["ACTUAL_ACCOUNT_NAME"]
ENCRYPTION_PASSWORD = os.getenv("ACTUAL_ENCRYPTION_PASSWORD") or None

# CSV parsing settings (adjust defaults or override via Docker Compose)
CSV_DELIMITER = os.getenv("CSV_DELIMITER", ",")
DATE_FORMAT = os.getenv("CSV_DATE_FORMAT", "%Y-%m-%d")

WATCH_DIR = Path("/imports")
ARCHIVE_DIR = WATCH_DIR / "archive"
ERROR_DIR = WATCH_DIR / "errors"
POLL_INTERVAL = int(os.getenv("POLL_INTERVAL", "30"))


def parse_amount(raw_value: str) -> Decimal:
    """Clean and convert string amounts (supports US and European formats)."""
    cleaned = raw_value.strip().replace(" ", "")
    # Handle European format like "1.250,50" -> "1250.50"
    if "," in cleaned and "." in cleaned:
        cleaned = cleaned.replace(".", "").replace(",", ".")
    elif "," in cleaned:
        cleaned = cleaned.replace(",", ".")
    return Decimal(cleaned)


def process_csv(file_path: Path) -> None:
    """Read a CSV file and reconcile its transactions with Actual Budget."""
    logger.info("Starting import for: %s", file_path.name)

    with Actual(
        base_url=SERVER_URL,
        password=PASSWORD,
        file=BUDGET_NAME,
        encryption_password=ENCRYPTION_PASSWORD,
    ) as actual:
        with file_path.open(mode="r", encoding="utf-8-sig") as csv_file:
            reader = csv.DictReader(csv_file, delimiter=CSV_DELIMITER)

            for row_num, row in enumerate(reader, start=2):
                try:
                    tx_date = datetime.strptime(
                        row["Date"].strip(), DATE_FORMAT
                    ).date()
                    amount = parse_amount(row["Amount"])
                    payee = row.get("Payee", "").strip()
                    notes = row.get("Notes", "").strip()
                    imported_id = row.get("TransactionID", "").strip() or None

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
    logger.info("Watching %s every %d seconds...", WATCH_DIR, POLL_INTERVAL)

    while True:
        for file_path in sorted(WATCH_DIR.glob("*.csv")):
            if not is_file_ready(file_path):
                continue

            try:
                process_csv(file_path)
            except Exception as err:
                logger.error("Error processing %s: %s", file_path.name, err)
                ERROR_DIR.mkdir(exist_ok=True)
                shutil.move(str(file_path), str(ERROR_DIR / file_path.name))

        time.sleep(POLL_INTERVAL)


if __name__ == "__main__":
    watch_folder()
