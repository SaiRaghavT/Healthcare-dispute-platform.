
import argparse
import csv
import hashlib
from pathlib import Path

import psycopg2
from psycopg2.extras import Json, execute_values

from .config import DB_CONFIG, BATCH_SIZE, PUF_DATA_DIR, validate_db_config


# ============================================================
# CONFIGURATION
# ============================================================

REPORTING_YEAR = 2025
REPORTING_QUARTER = 4

DATASET_TYPES = {
    "air-ambulance": "AIR_AMBULANCE",
    "qpa-and-offers": "QPA_OFFERS",
    "oon-emergency": "GENERAL_OON",
}

EXPECTED_COLUMN_COUNTS = {
    "AIR_AMBULANCE": 34,
    "GENERAL_OON": 34,
    "QPA_OFFERS": 18,
}

DATE_FIELDS = {
    "Date of Initiation",
}

METRIC_FIELDS = {
    "Length of Time to Make Determination",
    "IDRE Compensation",
    "Provider/Facility Offer as % of QPA",
    "Health Plan/Issuer Offer as % of QPA",
    "Prevailing Party Offer as % of QPA",
    "QPA as Percent of Median QPA",
    "Provider/Facility Offer as Percent of Median Provider/Facility Offer Amount",
    "Health Plan/Issuer Offer as Percent of Median Health Plan/Issuer Offer Amount",
    "Prevailing Offer as Percent of Median Prevailing Offer Amount",
    "QPA",
    "Provider/Facility Offer",
    "Health Plan/Issuer Offer",
    "Prevailing Offer",
    "Cost-Sharing Amount",
    "Initial Payment Amount",
}

SUPPRESSION_TOKENS = {"^", "REDACTED", "*"}


# ============================================================
# FILE UTILITIES
# ============================================================

def identify_dataset(filename):
    filename = filename.lower()

    for pattern, dataset_type in DATASET_TYPES.items():
        if pattern in filename:
            return dataset_type

    raise ValueError(
        f"Unable to identify CMS dataset from filename: {filename}"
    )


def calculate_sha256(file_path):
    digest = hashlib.sha256()

    with open(file_path, "rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)

    return digest.hexdigest()


def classify_record(record):
    dimensions = {}
    metrics = {}
    dates = {}
    suppression_data = {}

    for field, value in record.items():

        if value is None or value == "":
            continue

        if value in SUPPRESSION_TOKENS:
            suppression_data[field] = value

        if field in DATE_FIELDS:
            dates[field] = value

        elif field in METRIC_FIELDS:
            metrics[field] = value

        else:
            dimensions[field] = value

    return dimensions, metrics, dates, suppression_data


# ============================================================
# SOURCE FILE REGISTRATION
# ============================================================

def register_source_file(conn, file_path, dataset_type, file_hash):

    with conn.cursor() as cur:

        cur.execute(
            """
            SELECT
                puf_source_file_id,
                file_sha256,
                import_status
            FROM puf_source_file
            WHERE dataset_type = %s
              AND reporting_year = %s
              AND reporting_quarter = %s
              AND original_file_name = %s
            """,
            (
                dataset_type,
                REPORTING_YEAR,
                REPORTING_QUARTER,
                file_path.name,
            ),
        )

        existing = cur.fetchone()

        if existing:

            source_id, existing_hash, status = existing

            if existing_hash != file_hash:
                raise RuntimeError(
                    "File hash mismatch. The source file has changed. "
                    "Do not overwrite previously imported data."
                )

            if status == "COMPLETED":
                print("This file is already imported successfully.")
                return source_id, True

            print(
                f"Existing source found with status {status}. "
                "Resuming import."
            )

            cur.execute(
                """
                UPDATE puf_source_file
                SET import_status = 'PROCESSING'
                WHERE puf_source_file_id = %s
                """,
                (source_id,),
            )

            conn.commit()

            return source_id, False

        cur.execute(
            """
            INSERT INTO puf_source_file (
                dataset_type,
                reporting_year,
                reporting_quarter,
                original_file_name,
                file_format,
                file_size_bytes,
                file_sha256,
                import_status,
                import_notes
            )
            VALUES (
                %s, %s, %s, %s, 'CSV', %s, %s,
                'PROCESSING', %s
            )
            RETURNING puf_source_file_id
            """,
            (
                dataset_type,
                REPORTING_YEAR,
                REPORTING_QUARTER,
                file_path.name,
                file_path.stat().st_size,
                file_hash,
                "CMS Federal IDR PUF Q4 2025",
            ),
        )

        source_id = cur.fetchone()[0]

    conn.commit()

    return source_id, False


# ============================================================
# BATCH INSERTION
# ============================================================

def insert_batch(conn, source_id, dataset_type, batch):

    row_numbers = [item[0] for item in batch]

    raw_values = []

    for row_number, record in batch:

        raw_values.append(
            (
                source_id,
                row_number,
                record.get("Dispute Number"),
                record.get("DLI Number"),
                Json(record),
            )
        )

    with conn.cursor() as cur:

        # 1. Insert original CSV records.
        # Existing source rows are not duplicated.

        execute_values(
            cur,
            """
            INSERT INTO puf_raw_record (
                puf_source_file_id,
                source_row_number,
                dispute_identifier,
                line_item_identifier,
                raw_record
            )
            VALUES %s
            ON CONFLICT (
                puf_source_file_id,
                source_row_number
            )
            DO NOTHING
            """,
            raw_values,
            page_size=BATCH_SIZE,
        )

        # 2. Retrieve all raw records for this batch.
        # This also allows missing benchmark records to be rebuilt.

        cur.execute(
            """
            SELECT
                puf_raw_record_id,
                source_row_number,
                raw_record
            FROM puf_raw_record
            WHERE puf_source_file_id = %s
              AND source_row_number = ANY(%s)
            """,
            (source_id, row_numbers),
        )

        existing_rows = cur.fetchall()

        if len(existing_rows) != len(batch):
            raise RuntimeError(
                "Not all raw records could be retrieved for this batch."
            )

        # 3. Prepare structured benchmark records.

        benchmark_values = []

        for raw_id, row_number, raw_record in existing_rows:

            dimensions, metrics, dates, suppression = (
                classify_record(raw_record)
            )

            benchmark_values.append(
                (
                    source_id,
                    raw_id,
                    dataset_type,
                    REPORTING_YEAR,
                    REPORTING_QUARTER,
                    raw_record.get("Dispute Number"),
                    raw_record.get("DLI Number"),
                    Json(dimensions),
                    Json(metrics),
                    Json(dates),
                    Json(suppression),
                    "PENDING",
                    Json([]),
                )
            )

        # 4. Insert benchmark records.

        execute_values(
            cur,
            """
            INSERT INTO puf_benchmark_record (
                puf_source_file_id,
                puf_raw_record_id,
                dataset_type,
                reporting_year,
                reporting_quarter,
                dispute_identifier,
                line_item_identifier,
                dimensions,
                metrics,
                dates,
                suppression_data,
                validation_status,
                validation_errors
            )
            VALUES %s
            ON CONFLICT (puf_raw_record_id)
            DO NOTHING
            """,
            benchmark_values,
            page_size=BATCH_SIZE,
        )

    # Raw and benchmark inserts commit together.
    conn.commit()


# ============================================================
# ERROR LOGGING
# ============================================================

def log_import_failure(conn, source_id, error):

    try:

        with conn.cursor() as cur:

            cur.execute(
                """
                INSERT INTO puf_import_error (
                    puf_source_file_id,
                    severity,
                    error_code,
                    error_message,
                    error_details
                )
                VALUES (
                    %s,
                    'FATAL',
                    'IMPORT_FAILED',
                    %s,
                    %s
                )
                """,
                (
                    source_id,
                    str(error)[:4000],
                    Json({"stage": "CSV_IMPORT"}),
                ),
            )

            cur.execute(
                """
                UPDATE puf_source_file
                SET import_status = 'FAILED'
                WHERE puf_source_file_id = %s
                """,
                (source_id,),
            )

        conn.commit()

    except Exception as logging_error:

        conn.rollback()

        print(
            "Could not log import failure:",
            logging_error,
        )


# ============================================================
# CSV IMPORT
# ============================================================

def import_csv(file_path):

    file_path = Path(file_path).resolve()

    if not file_path.is_file():
        raise FileNotFoundError(file_path)

    dataset_type = identify_dataset(file_path.name)

    print("\n" + "=" * 65)
    print("CMS FEDERAL IDR PUF IMPORT")
    print("=" * 65)

    print("File:", file_path.name)
    print("Dataset:", dataset_type)

    print("\nCalculating SHA-256...")

    file_hash = calculate_sha256(file_path)

    print("SHA-256:", file_hash)

    validate_db_config(DB_CONFIG)
    conn = psycopg2.connect(**DB_CONFIG)

    source_id = None

    try:

        source_id, already_completed = register_source_file(
            conn,
            file_path,
            dataset_type,
            file_hash,
        )

        if already_completed:
            return

        processed = 0
        batch = []

        with open(
            file_path,
            "r",
            encoding="utf-8-sig",
            newline="",
        ) as csv_file:

            reader = csv.DictReader(csv_file)

            if not reader.fieldnames:
                raise ValueError("CSV header is missing.")

            if len(reader.fieldnames) != len(set(reader.fieldnames)):
                raise ValueError("Duplicate CSV column names detected.")

            expected_columns = EXPECTED_COLUMN_COUNTS[dataset_type]

            if len(reader.fieldnames) != expected_columns:
                raise ValueError(
                    f"Unexpected column count: "
                    f"expected {expected_columns}, "
                    f"found {len(reader.fieldnames)}"
                )

            print("Columns validated:", len(reader.fieldnames))
            print("\nStarting batch processing...\n")

            # Enumerate CSV data records.
            # Header is row 1; first data row is row 2.

            for source_row_number, record in enumerate(reader, start=2):

                if None in record:
                    raise ValueError(
                        f"Malformed CSV row: {source_row_number}"
                    )

                if None in record.values():
                    raise ValueError(
                        f"Missing CSV field in row: {source_row_number}"
                    )

                batch.append((source_row_number, record))

                if len(batch) >= BATCH_SIZE:

                    insert_batch(
                        conn,
                        source_id,
                        dataset_type,
                        batch,
                    )

                    processed += len(batch)

                    print(
                        f"Processed: {processed:,} rows"
                    )

                    batch.clear()

            # Insert remaining records.

            if batch:

                insert_batch(
                    conn,
                    source_id,
                    dataset_type,
                    batch,
                )

                processed += len(batch)

                print(
                    f"Processed: {processed:,} rows"
                )

        # ====================================================
        # FINAL DATABASE VALIDATION
        # ====================================================

        with conn.cursor() as cur:

            cur.execute(
                """
                SELECT COUNT(*)
                FROM puf_raw_record
                WHERE puf_source_file_id = %s
                """,
                (source_id,),
            )

            raw_count = cur.fetchone()[0]

            cur.execute(
                """
                SELECT COUNT(*)
                FROM puf_benchmark_record
                WHERE puf_source_file_id = %s
                """,
                (source_id,),
            )

            benchmark_count = cur.fetchone()[0]

            if raw_count != processed:
                raise RuntimeError(
                    f"Raw record count mismatch: "
                    f"expected {processed}, found {raw_count}"
                )

            if raw_count != benchmark_count:
                raise RuntimeError(
                    f"Benchmark count mismatch: "
                    f"raw={raw_count}, "
                    f"benchmark={benchmark_count}"
                )

            cur.execute(
                """
                UPDATE puf_source_file
                SET
                    import_status = 'COMPLETED',
                    row_count = %s,
                    imported_at = NOW()
                WHERE puf_source_file_id = %s
                """,
                (raw_count, source_id),
            )

        conn.commit()

        print("\n" + "=" * 65)
        print("IMPORT COMPLETED SUCCESSFULLY")
        print("=" * 65)

        print(f"CSV rows read:       {processed:,}")
        print(f"Raw records:         {raw_count:,}")
        print(f"Benchmark records:   {benchmark_count:,}")

    except Exception as error:

        conn.rollback()

        if source_id:
            log_import_failure(
                conn,
                source_id,
                error,
            )

        raise

    finally:
        conn.close()


# ============================================================
# COMMAND LINE ENTRY POINT
# ============================================================

def main():

    parser = argparse.ArgumentParser(
        description="CMS Federal IDR PUF ingestion pipeline"
    )

    parser.add_argument(
        "--file",
        help="Import one CSV file by filename or full path.",
    )

    args = parser.parse_args()

    q4_directory = (
        PUF_DATA_DIR
        / str(REPORTING_YEAR)
        / f"Q{REPORTING_QUARTER}"
    )

    if args.file:

        supplied_path = Path(args.file)

        if supplied_path.is_absolute():
            file_path = supplied_path
        else:
            file_path = q4_directory / supplied_path

        import_csv(file_path)

    else:

        files = sorted(q4_directory.glob("*.csv"))

        if not files:
            raise FileNotFoundError(
                f"No CSV files found in {q4_directory}"
            )

        for file_path in files:
            import_csv(file_path)


if __name__ == "__main__":
    main()
