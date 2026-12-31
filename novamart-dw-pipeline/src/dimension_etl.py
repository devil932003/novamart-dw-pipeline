"""Concrete Dimension ETL classes for the NovaMart Data Warehouse.

Implements:
  - DateDimensionETL: Populates Dim_Date (YYYYMMDD surrogate keys).
  - StoreETL: Cleans and loads Dim_Store.
  - ProductETL: Denormalizes Products + Categories into Dim_Product.
  - CustomerETL: Cleans, deduplicates, and applies SCD Type 2 into Dim_Customer.
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Any

import pandas as pd

from src.base_etl import BaseETL
from src.db_manager import DataLoadError, DatabaseManager, TransformationError

MISSING_EMAIL_PLACEHOLDER = "unknown@novamart.local"
OPEN_END_DATE = date(9999, 12, 31)
_WHITESPACE_RE = re.compile(r"\s+")


def clean_title_text(value: Any, default: str = "Unknown") -> str:
    """Trim leading/trailing whitespace, collapse inner spaces, and Title Case."""
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return default
    cleaned = _WHITESPACE_RE.sub(" ", str(value).strip())
    return cleaned.title() if cleaned else default


def clean_email(value: Any) -> tuple[str, int]:
    """Normalize email to lowercase; replace missing/blank values with sentinel."""
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return MISSING_EMAIL_PLACEHOLDER, 1
    normalized = str(value).strip().lower()
    if not normalized or "@" not in normalized:
        return MISSING_EMAIL_PLACEHOLDER, 1
    return normalized, 0


class DateDimensionETL(BaseETL):
    """Populates the Dim_Date calendar dimension for a configurable date range."""

    def __init__(
        self,
        db_manager: DatabaseManager,
        start_date: str = "2024-01-01",
        end_date: str = "2026-12-31",
    ) -> None:
        super().__init__(db_manager, job_name="DateDimensionETL")
        self._start_date = start_date
        self._end_date = end_date

    def extract(self) -> pd.DatetimeIndex:
        """Generate daily calendar timestamps covering the configured range."""
        try:
            dates = pd.date_range(start=self._start_date, end=self._end_date, freq="D")
        except Exception as exc:
            raise TransformationError(f"Invalid date range for Dim_Date: {exc}") from exc
        self._metrics.rows_extracted = len(dates)
        return dates

    def transform(self, raw_data: pd.DatetimeIndex) -> list[tuple[Any, ...]]:
        """Compute YYYYMMDD surrogate keys and calendar attributes."""
        rows: list[tuple[Any, ...]] = []
        for ts in raw_data:
            dt = ts.date()
            date_key = int(dt.strftime("%Y%m%d"))
            day_of_week = dt.isoweekday()  # 1 = Monday ... 7 = Sunday
            is_weekend = 1 if day_of_week in (6, 7) else 0
            quarter = ((dt.month - 1) // 3) + 1
            rows.append(
                (
                    date_key,
                    dt,
                    dt.day,
                    dt.month,
                    dt.strftime("%B"),
                    quarter,
                    dt.year,
                    day_of_week,
                    dt.strftime("%A"),
                    is_weekend,
                )
            )
        self._metrics.rows_cleaned = len(rows)
        return rows

    def load(self, transformed_data: list[tuple[Any, ...]]) -> int:
        """Idempotently upsert calendar rows into novamart_dw.Dim_Date."""
        if not transformed_data:
            return 0
        sql = """
            INSERT INTO Dim_Date (
                date_key, full_date, day, month, month_name, quarter,
                year, day_of_week, day_name, is_weekend
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON DUPLICATE KEY UPDATE
                full_date   = VALUES(full_date),
                day         = VALUES(day),
                month       = VALUES(month),
                month_name  = VALUES(month_name),
                quarter     = VALUES(quarter),
                year        = VALUES(year),
                day_of_week = VALUES(day_of_week),
                day_name    = VALUES(day_name),
                is_weekend  = VALUES(is_weekend)
        """
        try:
            with self.db_manager.transaction("olap") as cursor:
                cursor.executemany(sql, transformed_data)
            return len(transformed_data)
        except Exception as exc:
            raise DataLoadError(f"Failed to load Dim_Date: {exc}") from exc


class StoreETL(BaseETL):
    """Extracts Stores from OLTP, standardizes text fields, and loads Dim_Store."""

    def __init__(self, db_manager: DatabaseManager) -> None:
        super().__init__(db_manager, job_name="StoreETL")

    def extract(self) -> list[dict[str, Any]]:
        query = """
            SELECT
                store_id,
                store_name,
                store_location,
                region,
                manager_name,
                store_type,
                opened_date
            FROM Stores
            ORDER BY store_id
        """
        rows = self.db_manager.fetch_all("oltp", query)
        self._metrics.rows_extracted = len(rows)
        return rows

    def transform(self, raw_data: list[dict[str, Any]]) -> list[tuple[Any, ...]]:
        if not raw_data:
            self._metrics.rows_cleaned = 0
            return []

        transformed: list[tuple[Any, ...]] = []
        seen_ids: set[int] = set()

        for row in raw_data:
            store_id = int(row["store_id"])
            if store_id in seen_ids:
                self._metrics.duplicates_removed += 1
                continue
            seen_ids.add(store_id)

            transformed.append(
                (
                    store_id,
                    clean_title_text(row.get("store_name"), default="Unknown Store"),
                    clean_title_text(row.get("store_location"), default="Unknown"),
                    clean_title_text(row.get("region"), default="Unknown"),
                    clean_title_text(row.get("manager_name"), default="Unknown Manager"),
                    clean_title_text(row.get("store_type"), default="Unknown"),
                    row.get("opened_date"),
                )
            )

        self._metrics.rows_cleaned = len(transformed)
        return transformed

    def load(self, transformed_data: list[tuple[Any, ...]]) -> int:
        if not transformed_data:
            return 0
        sql = """
            INSERT INTO Dim_Store (
                store_id, store_name, store_location, region,
                manager_name, store_type, opened_date
            ) VALUES (%s, %s, %s, %s, %s, %s, %s)
            ON DUPLICATE KEY UPDATE
                store_name     = VALUES(store_name),
                store_location = VALUES(store_location),
                region         = VALUES(region),
                manager_name   = VALUES(manager_name),
                store_type     = VALUES(store_type),
                opened_date    = VALUES(opened_date)
        """
        try:
            with self.db_manager.transaction("olap") as cursor:
                cursor.executemany(sql, transformed_data)
            return len(transformed_data)
        except Exception as exc:
            raise DataLoadError(f"Failed to load Dim_Store: {exc}") from exc


class ProductETL(BaseETL):
    """Denormalizes Products and Categories into Dim_Product."""

    def __init__(self, db_manager: DatabaseManager) -> None:
        super().__init__(db_manager, job_name="ProductETL")

    def extract(self) -> list[dict[str, Any]]:
        query = """
            SELECT
                p.product_id,
                p.product_name,
                p.category_id,
                c.category_name,
                c.department,
                p.unit_price,
                p.is_active
            FROM Products AS p
            INNER JOIN Categories AS c
                ON p.category_id = c.category_id
            ORDER BY p.product_id
        """
        rows = self.db_manager.fetch_all("oltp", query)
        self._metrics.rows_extracted = len(rows)
        return rows

    def transform(self, raw_data: list[dict[str, Any]]) -> list[tuple[Any, ...]]:
        if not raw_data:
            self._metrics.rows_cleaned = 0
            return []

        transformed: list[tuple[Any, ...]] = []
        seen_ids: set[int] = set()

        for row in raw_data:
            product_id = int(row["product_id"])
            if product_id in seen_ids:
                self._metrics.duplicates_removed += 1
                continue
            seen_ids.add(product_id)

            unit_price = float(row["unit_price"])
            if unit_price < 0:
                self._metrics.invalid_records += 1
                self._logger.warning(
                    "Negative unit_price (%.2f) for product_id=%d; clamping to 0.00.",
                    unit_price,
                    product_id,
                )
                unit_price = 0.00

            transformed.append(
                (
                    product_id,
                    clean_title_text(row.get("product_name"), default="Unknown Product"),
                    int(row["category_id"]),
                    clean_title_text(row.get("category_name"), default="Unknown"),
                    clean_title_text(row.get("department"), default="Unknown"),
                    round(unit_price, 2),
                    int(row.get("is_active", 1)),
                )
            )

        self._metrics.rows_cleaned = len(transformed)
        return transformed

    def load(self, transformed_data: list[tuple[Any, ...]]) -> int:
        if not transformed_data:
            return 0
        sql = """
            INSERT INTO Dim_Product (
                product_id, product_name, category_id, category_name,
                department, unit_price, is_active
            ) VALUES (%s, %s, %s, %s, %s, %s, %s)
            ON DUPLICATE KEY UPDATE
                product_name  = VALUES(product_name),
                category_id   = VALUES(category_id),
                category_name = VALUES(category_name),
                department    = VALUES(department),
                unit_price    = VALUES(unit_price),
                is_active     = VALUES(is_active)
        """
        try:
            with self.db_manager.transaction("olap") as cursor:
                cursor.executemany(sql, transformed_data)
            return len(transformed_data)
        except Exception as exc:
            raise DataLoadError(f"Failed to load Dim_Product: {exc}") from exc


class CustomerETL(BaseETL):
    """Cleans, deduplicates, and loads Dim_Customer using SCD Type 2.

    SCD Type 2 tracks historical changes to (city, loyalty_tier).
    When duplicate customer rows (same normalized full_name + email, different
    customer_id) are detected in OLTP, the earliest (lowest) customer_id is
    kept as canonical and duplicate_id_map maps duplicate_id -> canonical_id
    so SalesETL preserves accurate customer attribution.
    """

    def __init__(
        self, db_manager: DatabaseManager, effective_date: date | None = None
    ) -> None:
        super().__init__(db_manager, job_name="CustomerETL")
        self._effective_date = effective_date or date.today()
        self.duplicate_id_map: dict[int, int] = {}

    def extract(self) -> list[dict[str, Any]]:
        query = """
            SELECT
                customer_id,
                full_name,
                email,
                city,
                loyalty_tier,
                signup_date
            FROM Customers
            ORDER BY customer_id
        """
        rows = self.db_manager.fetch_all("oltp", query)
        self._metrics.rows_extracted = len(rows)
        return rows

    def transform(self, raw_data: list[dict[str, Any]]) -> list[dict[str, Any]]:
        if not raw_data:
            self._metrics.rows_cleaned = 0
            return []

        self.duplicate_id_map = {}
        canonical_by_identity: dict[tuple[str, str], int] = {}
        cleaned_rows: list[dict[str, Any]] = []

        for row in raw_data:
            customer_id = int(row["customer_id"])
            full_name = clean_title_text(row.get("full_name"), default="Unknown Customer")
            email, is_email_missing = clean_email(row.get("email"))
            city = clean_title_text(row.get("city"), default="Unknown")
            loyalty_tier = clean_title_text(row.get("loyalty_tier"), default="Standard")
            signup_date = row.get("signup_date")

            if is_email_missing:
                self._metrics.invalid_records += 1

            # Deduplicate records sharing both normalized name and a valid email
            if is_email_missing == 0:
                identity_key = (full_name.lower(), email)
                if identity_key in canonical_by_identity:
                    canonical_id = canonical_by_identity[identity_key]
                    self.duplicate_id_map[customer_id] = canonical_id
                    self._metrics.duplicates_removed += 1
                    self._logger.debug(
                        "Deduplicated customer_id=%d -> canonical customer_id=%d (%s)",
                        customer_id,
                        canonical_id,
                        email,
                    )
                    continue
                canonical_by_identity[identity_key] = customer_id

            cleaned_rows.append(
                {
                    "customer_id": customer_id,
                    "full_name": full_name,
                    "email": email,
                    "city": city,
                    "loyalty_tier": loyalty_tier,
                    "signup_date": signup_date,
                    "is_email_missing": is_email_missing,
                }
            )

        self._metrics.rows_cleaned = len(cleaned_rows)
        return cleaned_rows

    def load(self, transformed_data: list[dict[str, Any]]) -> int:
        if not transformed_data:
            return 0

        existing_rows = self.db_manager.fetch_all(
            "olap",
            """
            SELECT
                customer_key,
                customer_id,
                full_name,
                email,
                city,
                loyalty_tier,
                is_email_missing,
                effective_from
            FROM Dim_Customer
            WHERE is_current = 1 AND customer_id <> -1
            """,
        )
        current_by_id = {int(r["customer_id"]): r for r in existing_rows}

        inserts: list[tuple[Any, ...]] = []
        expire_updates: list[tuple[Any, ...]] = []
        inplace_updates: list[tuple[Any, ...]] = []

        for row in transformed_data:
            cid = row["customer_id"]
            if cid not in current_by_id:
                eff_from = row["signup_date"] or self._effective_date
                inserts.append(
                    (
                        cid,
                        row["full_name"],
                        row["email"],
                        row["city"],
                        row["loyalty_tier"],
                        row["signup_date"],
                        row["is_email_missing"],
                        eff_from,
                        OPEN_END_DATE,
                        1,
                    )
                )
                self._metrics.scd_inserted += 1
            else:
                curr = current_by_id[cid]
                tracked_changed = (
                    curr["city"] != row["city"]
                    or curr["loyalty_tier"] != row["loyalty_tier"]
                )
                if tracked_changed:
                    # Expire old SCD2 version and insert a new active version
                    curr_eff_from = curr["effective_from"]
                    expire_date = (
                        self._effective_date - timedelta(days=1)
                        if curr_eff_from is None or self._effective_date > curr_eff_from
                        else self._effective_date
                    )
                    expire_updates.append((expire_date, 0, int(curr["customer_key"])))
                    inserts.append(
                        (
                            cid,
                            row["full_name"],
                            row["email"],
                            row["city"],
                            row["loyalty_tier"],
                            row["signup_date"],
                            row["is_email_missing"],
                            self._effective_date,
                            OPEN_END_DATE,
                            1,
                        )
                    )
                    self._metrics.scd_updated += 1
                else:
                    # No tracked SCD2 attribute changed; refresh non-tracked fields in place
                    if (
                        curr["full_name"] != row["full_name"]
                        or curr["email"] != row["email"]
                        or int(curr["is_email_missing"]) != row["is_email_missing"]
                    ):
                        inplace_updates.append(
                            (
                                row["full_name"],
                                row["email"],
                                row["is_email_missing"],
                                int(curr["customer_key"]),
                            )
                        )

        expire_sql = """
            UPDATE Dim_Customer
            SET effective_to = %s, is_current = %s
            WHERE customer_key = %s
        """
        inplace_sql = """
            UPDATE Dim_Customer
            SET full_name = %s, email = %s, is_email_missing = %s
            WHERE customer_key = %s
        """
        insert_sql = """
            INSERT INTO Dim_Customer (
                customer_id, full_name, email, city, loyalty_tier,
                signup_date, is_email_missing, effective_from, effective_to, is_current
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """

        try:
            with self.db_manager.transaction("olap") as cursor:
                if expire_updates:
                    cursor.executemany(expire_sql, expire_updates)
                if inplace_updates:
                    cursor.executemany(inplace_sql, inplace_updates)
                if inserts:
                    cursor.executemany(insert_sql, inserts)
            total_affected = len(inserts) + len(expire_updates) + len(inplace_updates)
            self._logger.info(
                "[CustomerETL] SCD2 summary: new=%d, versioned_updates=%d, inplace_refreshes=%d, duplicates_mapped=%d",
                self._metrics.scd_inserted,
                self._metrics.scd_updated,
                len(inplace_updates),
                len(self.duplicate_id_map),
            )
            return total_affected
        except Exception as exc:
            raise DataLoadError(f"Failed to load Dim_Customer (SCD Type 2): {exc}") from exc
